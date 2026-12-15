import json
import pytest
from liniennetz.harness import llm as llm_mod
from liniennetz.harness.llm import FakeLLM, LLMReply, TextToolAdapter

def test_fake_llm_replays_and_records():
    fake = FakeLLM([LLMReply("hi", (), 5, 1), RuntimeError("down")])
    assert fake.chat([{"role": "user", "content": "x"}]).content == "hi"
    with pytest.raises(RuntimeError):
        fake.chat([])
    assert len(fake.calls) == 2

def test_token_counter_uses_tokenize_endpoint_and_caches(monkeypatch):
    calls = []
    def fake_post(url, payload):
        calls.append((url, payload))
        return {"tokens": [1, 2, 3]}
    monkeypatch.setattr(llm_mod, "_post_json", fake_post)
    count = llm_mod.llama_token_counter("http://localhost:8080")
    assert count("abc") == 3 and count("abc") == 3
    assert calls == [("http://localhost:8080/tokenize", {"content": "abc"})]

def test_text_tool_adapter_parses_a_json_tool_call():
    inner = FakeLLM([LLMReply('Ich suche jetzt.\n{"tool": "suche", "arguments": {"text": "x"}}\nFertig.', (), 5, 3)])
    tools = [{"type": "function", "function": {"name": "suche", "parameters": {}}}]
    reply = TextToolAdapter(inner).chat([{"role": "system", "content": "S"}, {"role": "user", "content": "U"}], tools=tools)
    assert [(c.name, json.loads(c.arguments)) for c in reply.tool_calls] == [("suche", {"text": "x"})]
    assert inner.calls[0]["tools"] is None
    assert "suche" in inner.calls[0]["messages"][0]["content"]

# Beyond the plan's tests: OpenAIClient, the token counter and engine_marker against a stub HTTP
# server (controller rulings 7, 12 and 15), the reply fields, and the text protocol in both
# directions.

import http.client
import socket
import threading
import urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import openai
from liniennetz.harness.llm import OpenAIClient, ServerDown, ToolCall, engine_marker, llama_token_counter

class _QuietServer(ThreadingHTTPServer):
    def handle_error(self, request, client_address):
        pass  # e.g. a client that timed out and hung up before the answer

class Stub:
    """HTTP server on a free port of 127.0.0.1 that records each request and answers with answer().

    answer(method, path, body) gives (status, value); a str value goes out as text, anything else as
    JSON. requests holds (method, path, headers, body), the header names in lower case.
    """

    def __init__(self, answer):
        self.answer, self.requests = answer, []
        self.release = threading.Event()  # ends answers that wait for it, at teardown at the latest
        stub = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                stub._handle(self, "GET")

            def do_POST(self):
                stub._handle(self, "POST")

            def log_message(self, *args):
                pass

        self.server = _QuietServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()

    def _handle(self, handler, method):
        length = int(handler.headers.get("Content-Length") or 0)
        body = json.loads(handler.rfile.read(length)) if length else None
        headers = {key.lower(): value for key, value in handler.headers.items()}
        self.requests.append((method, handler.path, headers, body))
        status, value = self.answer(method, handler.path, body)
        data = (value if isinstance(value, str) else json.dumps(value)).encode()
        handler.send_response(status)
        handler.send_header("Content-Type", "text/plain" if isinstance(value, str) else "application/json")
        handler.send_header("Content-Length", str(len(data)))
        handler.end_headers()
        handler.wfile.write(data)

    def close(self):
        self.release.set()
        self.server.shutdown()
        self.server.server_close()

@pytest.fixture
def serve():
    stubs = []
    def start(answer):
        stubs.append(Stub(answer))
        return stubs[-1]
    yield start
    for stub in stubs:
        stub.close()

def closed_port_url():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    return f"http://127.0.0.1:{port}"

TOOLS = [{"type": "function", "function": {
    "name": "suche", "description": "Sucht Text im Repo.",
    "parameters": {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}}}]
MESSAGES = [{"role": "system", "content": "S"}, {"role": "user", "content": "U"}]
USAGE = {"prompt_tokens": 50, "completion_tokens": 7, "total_tokens": 57, "prompt_tokens_details": {"cached_tokens": 32}}

def completion(message, finish_reason="stop", usage=USAGE, **extra):
    return {"id": "c1", "object": "chat.completion", "created": 0, "model": "qwen4",
            "choices": [{"index": 0, "message": {"role": "assistant", **message}, "finish_reason": finish_reason}],
            "usage": usage, **extra}

def test_openai_client_sends_a_greedy_request_and_reads_the_reply(serve):
    call = {"id": "call_1", "type": "function", "function": {"name": "suche", "arguments": '{"text": "x"}'}}
    strata = {"timings": {"prompt_n": 18, "predicted_n": 7}, "strata_rejected_tool_calls": [{"name": "x"}],
              "strata_unread_tool_markup": None}
    body = completion({"content": None, "reasoning_content": "Erst suchen.", "tool_calls": [call]}, "tool_calls",
                      **strata, system_fingerprint="b1", other=1)
    stub = serve(lambda method, path, request: (200, body))
    reply = OpenAIClient(stub.url + "/v1").chat(MESSAGES, tools=TOOLS, max_tokens=256)
    [(method, path, _, sent)] = stub.requests
    assert (method, path) == ("POST", "/v1/chat/completions")
    assert sent == {"model": "qwen4", "messages": MESSAGES, "tools": TOOLS, "temperature": 0, "seed": 0,
                    "max_tokens": 256, "presence_penalty": 0, "frequency_penalty": 0,
                    "reasoning_effort": "off", "chat_template_kwargs": {"enable_thinking": False}}
    assert reply == LLMReply(None, (ToolCall("call_1", "suche", '{"text": "x"}'),), 50, 7, "tool_calls", "Erst suchen.")
    assert reply.meta == {"cached_tokens": 32, **strata}

@pytest.mark.parametrize("effort", [None, "low", "high", "xhigh"])
def test_openai_client_without_tools_and_with_other_efforts(serve, effort):
    usage = {"prompt_tokens": 3, "completion_tokens": 1, "total_tokens": 4}
    stub = serve(lambda method, path, request: (200, completion({"content": "Text"}, usage=usage)))
    reply = OpenAIClient(stub.url + "/v1", reasoning_effort=effort).chat(MESSAGES)
    sent = stub.requests[0][3]
    assert "tools" not in sent and (sent["temperature"], sent["max_tokens"]) == (0, 1024)
    if effort is None:
        assert "reasoning_effort" not in sent and "chat_template_kwargs" not in sent
    else:
        assert (sent["reasoning_effort"], sent["chat_template_kwargs"]) == (effort, {"enable_thinking": True})
    assert reply == LLMReply("Text", (), 3, 1, "stop", None) and reply.meta == {"cached_tokens": None}

def test_openai_client_rejects_an_unknown_effort():
    with pytest.raises(ValueError, match="medium"):
        OpenAIClient("http://127.0.0.1:8080/v1", reasoning_effort="medium")

@pytest.mark.parametrize("status", [502, 503, 504])
def test_unavailable_server_is_server_down_without_retry(serve, status):
    stub = serve(lambda method, path, request: (status, {"error": {"message": "Engine startet neu"}}))
    with pytest.raises(ServerDown):
        OpenAIClient(stub.url + "/v1").chat(MESSAGES)
    assert len(stub.requests) == 1

@pytest.mark.parametrize("status", [400, 404, 500])
def test_other_status_errors_pass_on_unchanged(serve, status):
    stub = serve(lambda method, path, request: (status, {"error": {"message": "kaputt"}}))
    with pytest.raises(openai.APIStatusError) as caught:
        OpenAIClient(stub.url + "/v1").chat(MESSAGES)
    assert caught.value.status_code == status and len(stub.requests) == 1

def test_timeout_and_refused_connection_are_server_down(serve):
    def late(method, path, request):
        stub.release.wait(5)
        return 200, completion({"content": "zu spät"})
    stub = serve(late)
    with pytest.raises(ServerDown):
        OpenAIClient(stub.url + "/v1", timeout=0.2).chat(MESSAGES)
    with pytest.raises(ServerDown):
        OpenAIClient(closed_port_url() + "/v1").chat(MESSAGES)

def strata_count_request(text):
    return {"model": "qwen4", "messages": [{"role": "user", "content": text}], "thinking": {"type": "disabled"}}

def test_token_counter_counts_with_strata_when_tokenize_is_missing(serve):
    def strata(method, path, body):
        if path == "/tokenize":
            return 404, {"error": "Not Found"}
        return 200, {"input_tokens": 12 + len(body["messages"][0]["content"].split())}
    stub = serve(strata)
    count = llama_token_counter(stub.url)
    assert count.endpoint is None
    assert count("a b c d e") == 17 - 12 and count("a b c d e") == 5 and count("") == 0
    assert count("x y") == 2
    assert [(method, path, body) for method, path, _, body in stub.requests] == [
        ("POST", "/tokenize", {"content": "a b c d e"}),
        ("POST", "/v1/messages/count_tokens", strata_count_request("")),
        ("POST", "/v1/messages/count_tokens", strata_count_request("a b c d e")),
        ("POST", "/v1/messages/count_tokens", strata_count_request("x y"))]
    assert count.endpoint == stub.url + "/v1/messages/count_tokens"

def test_token_counter_names_tokenize_and_passes_other_http_errors_on(serve):
    llama = serve(lambda method, path, body: (200, {"tokens": list(range(len(body["content"].split())))}))
    count = llama_token_counter(llama.url)
    assert count("") == 0 and count.endpoint is None
    assert count("a b") == 2 and count.endpoint == llama.url + "/tokenize"
    broken = llama_token_counter(serve(lambda method, path, body: (500, {"error": "kaputt"})).url)
    with pytest.raises(urllib.error.HTTPError) as caught:
        broken("a b")
    caught.value.close()
    assert caught.value.code == 500 and broken.endpoint is None

# Ruling 27: the budget check counts before each chat, so an engine restart hits the token counter first. Like the
# client it raises ServerDown, opening with the client's words, so that the run ends with exit code 2.

def test_token_counter_reports_an_unreachable_server_as_server_down():
    url = closed_port_url()
    with pytest.raises(ServerDown, match="^Server nicht erreichbar") as caught:
        llama_token_counter(url)("a b")
    assert f"{url}/tokenize" in str(caught.value)

def test_token_counter_reports_a_timeout_as_server_down(serve, monkeypatch):
    def late(method, path, body):
        stub.release.wait(5)
        return 200, {"tokens": [1, 2]}
    stub = serve(late)
    monkeypatch.setattr(llm_mod, "_COUNT_TIMEOUT", 0.2)
    with pytest.raises(ServerDown, match="^Server nicht erreichbar"):
        llama_token_counter(stub.url)("a b")

@pytest.mark.parametrize("status", [502, 503, 504])
def test_token_counter_reports_an_unready_server_as_server_down(serve, status):
    stub = serve(lambda method, path, body: (status, {"error": "Engine startet neu"}))
    with pytest.raises(ServerDown, match=rf"^Server nicht bereit \(HTTP {status}\)") as caught:
        llama_token_counter(stub.url)("a b")
    assert f"{stub.url}/tokenize" in str(caught.value) and len(stub.requests) == 1

def test_token_counter_with_strata_reports_an_unready_server_as_server_down(serve):
    def strata(method, path, body):
        return (404, {"error": "Not Found"}) if path == "/tokenize" else (503, {"error": "Engine startet neu"})
    stub = serve(strata)
    count = llama_token_counter(stub.url)
    with pytest.raises(ServerDown, match=r"^Server nicht bereit \(HTTP 503\)"):
        count("a b")
    assert count.endpoint == stub.url + "/v1/messages/count_tokens"  # the 404 still switches

@pytest.mark.parametrize("status", [400, 500])
def test_token_counter_passes_other_http_errors_on(serve, status):
    stub = serve(lambda method, path, body: (status, {"error": "kaputt"}))
    with pytest.raises(urllib.error.HTTPError) as caught:
        llama_token_counter(stub.url)("a b")
    caught.value.close()
    assert caught.value.code == status

def test_engine_marker_joins_start_and_engine_generation(serve):
    answers = {"/v1/status": {"started": "2026-12-13T04:00:00", "uptime_s": 7}, "/metrics": {"engine": {"gen": 3}}}
    stub = serve(lambda method, path, body: (200, answers[path]))
    assert engine_marker(stub.url) == "2026-12-13T04:00:00:3"
    assert [(method, path, headers["accept"]) for method, path, headers, _ in stub.requests] == [
        ("GET", "/v1/status", "application/json"), ("GET", "/metrics", "application/json")]

@pytest.mark.parametrize("answers", [
    {"/v1/status": (404, {"error": "Not Found"})},  # llama-server
    {"/v1/status": (200, {"started": 1.5}), "/metrics": (200, "# HELP llamacpp:prompt_tokens_total\n")},
    {"/v1/status": (200, {"started": 1.5}), "/metrics": (200, {"engine": {}})},
    {"/v1/status": (200, [1]), "/metrics": (200, {"engine": {"gen": 1}})}])
def test_engine_marker_is_none_without_both_values(serve, answers):
    assert engine_marker(serve(lambda method, path, body: answers[path]).url) is None

def test_engine_marker_is_none_for_a_closed_port():
    assert engine_marker(closed_port_url()) is None

def test_llm_reply_optional_fields_and_equality_without_meta():
    reply = LLMReply("a", (), 1, 2)
    assert (reply.finish_reason, reply.reasoning, reply.meta) == (None, None, {})
    with_meta = LLMReply("a", (), 1, 2, meta={"cached_tokens": 5})
    assert with_meta == reply and hash(with_meta) == hash(reply)

def test_fake_llm_records_a_copy_and_raises_when_out_of_replies():
    fake = FakeLLM([LLMReply("hi", (), 5, 1)])
    messages = [{"role": "user", "content": "x"}]
    fake.chat(messages, tools=TOOLS)
    messages.append({"role": "assistant", "content": "hi"})
    assert fake.calls == [{"messages": [{"role": "user", "content": "x"}], "tools": TOOLS}]
    with pytest.raises(IndexError):
        fake.chat(messages)

class MaxTokens(FakeLLM):
    """FakeLLM that also records max_tokens."""

    def __init__(self, replies):
        super().__init__(replies)
        self.max_tokens = []

    def chat(self, messages, tools=None, max_tokens=1024):
        self.max_tokens.append(max_tokens)
        return super().chat(messages, tools, max_tokens)

def test_text_tool_adapter_writes_calls_and_results_as_text():
    inner = MaxTokens([LLMReply("Fertig.", (), 7, 2, "stop", "kurz", {"cached_tokens": 4})])
    history = [*MESSAGES,
               {"role": "assistant", "content": "Ich suche.", "tool_calls": [
                   {"id": "t1", "type": "function", "function": {"name": "suche", "arguments": '{"text": "x"}'}}]},
               {"role": "tool", "tool_call_id": "t1", "name": "suche", "content": "shop/a.py:1: x"},
               {"role": "assistant", "content": None, "tool_calls": [
                   {"id": "t1", "type": "function", "function": {"name": "station", "arguments": '{"id": "S1"}'}}]},
               {"role": "tool", "tool_call_id": "t1", "content": "S1 …"}]  # name of the latest call t1
    reply = TextToolAdapter(inner).chat(history, tools=TOOLS, max_tokens=64)
    system, *rest = inner.calls[0]["messages"]
    assert system["role"] == "system" and system["content"].startswith("S\n")
    assert "suche: Sucht Text im Repo." in system["content"] and '"required": ["text"]' in system["content"]
    assert "genau ein JSON-Objekt" in system["content"] and '{"tool":' in system["content"]
    assert rest == [{"role": "user", "content": "U"},
                    {"role": "assistant", "content": 'Ich suche.\n{"tool": "suche", "arguments": {"text": "x"}}'},
                    {"role": "user", "content": "Ergebnis von suche:\nshop/a.py:1: x"},
                    {"role": "assistant", "content": '{"tool": "station", "arguments": {"id": "S1"}}'},
                    {"role": "user", "content": "Ergebnis von station:\nS1 …"}]
    assert history[0] == {"role": "system", "content": "S"} and inner.max_tokens == [64]
    assert reply == LLMReply("Fertig.", (), 7, 2, "stop", "kurz") and reply.meta == {"cached_tokens": 4}

def test_text_tool_adapter_reads_the_first_object_with_a_tool_key():
    text = 'Schema {"a": 1}, kaputt {"tool": , also {"tool": "station", "arguments": {"id": "S2"}} statt {"tool": "suche"}'
    inner = FakeLLM([LLMReply(text, (), 9, 4, "stop", None, {"timings": {"predicted_n": 4}})])
    reply = TextToolAdapter(inner).chat(MESSAGES, tools=TOOLS)
    assert reply.tool_calls == (ToolCall("t1", "station", '{"id": "S2"}'),)
    assert reply.content == 'Schema {"a": 1}, kaputt {"tool": , also  statt {"tool": "suche"}'
    assert (reply.prompt_tokens, reply.completion_tokens, reply.finish_reason) == (9, 4, "stop")
    assert reply.meta == {"timings": {"predicted_n": 4}}

def test_text_tool_adapter_without_a_call_or_without_tools():
    plain = LLMReply("Ich weiß es nicht.", (), 3, 1)
    only_call = LLMReply('{"tool": "suche", "arguments": {"text": "x"}}', (), 3, 1)
    inner = FakeLLM([plain, only_call, only_call])
    adapter = TextToolAdapter(inner)
    assert adapter.chat([{"role": "user", "content": "U"}], tools=TOOLS) == plain
    first = inner.calls[0]["messages"]
    assert [m["role"] for m in first] == ["system", "user"] and "suche" in first[0]["content"]
    assert adapter.chat(MESSAGES, tools=TOOLS) == LLMReply(None, (ToolCall("t1", "suche", '{"text": "x"}'),), 3, 1)
    assert adapter.chat(MESSAGES) == only_call and inner.calls[2] == {"messages": MESSAGES, "tools": None}

# harness-6: Qwen's own call shape {"name": …, "arguments": …} reads as a call too; "name" alone does not.

@pytest.mark.parametrize("text, call", [
    ('{"name": "suche", "arguments": {"text": "x"}}', ToolCall("t1", "suche", '{"text": "x"}')),
    ('<tool_call>\n{"name": "station", "arguments": {"id": "S2"}}\n</tool_call>',
     ToolCall("t1", "station", '{"id": "S2"}')),
    ('{"name": "Bob"} dann {"name": "suche", "arguments": {}}', ToolCall("t1", "suche", "{}")),
])
def test_text_tool_adapter_reads_the_name_and_arguments_shape_of_qwen(text, call):
    reply = TextToolAdapter(FakeLLM([LLMReply(text, (), 3, 1)])).chat(MESSAGES, tools=TOOLS)
    assert reply.tool_calls == (call,)

def test_text_tool_adapter_needs_arguments_next_to_a_name():
    plain = LLMReply('Mein Name: {"name": "suche"}', (), 3, 1)
    assert TextToolAdapter(FakeLLM([plain])).chat(MESSAGES, tools=TOOLS) == plain

# harness-10: every transport failure of the counter is an outage, so night.sh reloads instead of stopping.

@pytest.mark.parametrize("answer", ["kein JSON", None])
def test_token_counter_reports_a_broken_answer_as_server_down(serve, monkeypatch, answer):
    stub = serve(lambda method, path, body: (200, answer or ""))
    if answer is None:  # the connection breaks off inside the body
        def incomplete(*args, **kwargs):
            raise http.client.IncompleteRead(b"{", 10)
        monkeypatch.setattr(llm_mod, "_post_json", incomplete)
    with pytest.raises(ServerDown, match="^Server antwortete fehlerhaft beim Zählen der Tokens") as caught:
        llama_token_counter(stub.url)("a b")
    assert f"{stub.url}/tokenize" in str(caught.value)


def test_a_forced_call_names_its_tool_and_only_with_tools(serve):
    # The last step of a run names antworte (dev pilot 2026-12-15); Strata honours a named tool_choice.
    stub = serve(lambda method, path, request: (200, completion({"content": "x"})))
    client = OpenAIClient(stub.url + "/v1")
    client.chat(MESSAGES, tools=TOOLS, tool_choice="antworte")
    client.chat(MESSAGES, tools=TOOLS)
    client.chat(MESSAGES, tool_choice="antworte")
    sent = [request for _, _, _, request in stub.requests]
    assert sent[0]["tool_choice"] == {"type": "function", "function": {"name": "antworte"}}
    assert "tool_choice" not in sent[1] and "tool_choice" not in sent[2]
