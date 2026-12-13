import json
import urllib.error
import urllib.request

import pytest

from liniennetz.devtools import mock_server

OFF = {"reasoning_effort": "off", "chat_template_kwargs": {"enable_thinking": False}}
TOOLS = [{"type": "function", "function": {"name": "suche", "parameters": {"type": "object"}}}]


def call(server, path: str, body: dict | None = None) -> tuple[int, dict]:
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(f"http://127.0.0.1:{server.server_port}{path}", data=data,
                                     headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read() or b"{}")


def chat(**extra) -> dict:
    return {"model": "qwen4", "temperature": 0, "tools": TOOLS,
            "messages": [{"role": "system", "content": "S"}, {"role": "user", "content": "Fehler in `compute_total`"}],
            **extra}


@pytest.fixture(params=["llama", "strata"])
def server(request):
    server = mock_server.start(flavor=request.param)
    yield server
    mock_server.stop(server)


def test_tool_call_with_usage_and_timings(server):
    status, reply = call(server, "/v1/chat/completions", chat(**OFF))
    choice = reply["choices"][0]
    assert status == 200 and choice["finish_reason"] == "tool_calls"
    call_ = choice["message"]["tool_calls"][0]["function"]
    assert call_["name"] == "suche" and json.loads(call_["arguments"]) == {"text": "compute_total"}
    assert reply["usage"]["prompt_tokens_details"] == {"cached_tokens": 0} and "timings" in reply
    assert server.requests[-1]["body"]["temperature"] == 0


def test_llama_tokenizes():
    server = mock_server.start(flavor="llama")
    try:
        assert call(server, "/tokenize", {"content": "a b c"}) == (200, {"tokens": [0, 1, 2]})
        assert call(server, "/v1/status")[0] == 404
    finally:
        mock_server.stop(server)


def test_strata_counts_tokens_without_tokenize():
    server = mock_server.start(flavor="strata")
    try:
        assert call(server, "/tokenize", {"content": "a b c"})[0] == 404
        body = {"model": "qwen4", "messages": [{"role": "user", "content": "a b c"}], "thinking": {"type": "disabled"}}
        status, counted = call(server, "/v1/messages/count_tokens", body)
        assert status == 200 and counted["input_tokens"] == mock_server.COUNT_TOKENS_BASE + 3
    finally:
        mock_server.stop(server)


def test_strata_thinks_unless_switched_off():
    server = mock_server.start(flavor="strata")
    try:
        _, reply = call(server, "/v1/chat/completions", chat(max_tokens=1024))
        choice = reply["choices"][0]
        assert choice["finish_reason"] == "length" and choice["message"]["content"] is None
        assert "tool_calls" not in choice["message"] and reply["usage"]["completion_tokens"] == 1024
    finally:
        mock_server.stop(server)


def test_strata_engine_restart_counts_up_and_503_while_stopped():
    server = mock_server.start(flavor="strata")
    try:
        assert call(server, "/metrics")[1]["engine"]["gen"] == 1
        started = call(server, "/v1/status")[1]["started"]
        assert call(server, "/unload", {}) == (200, {"loaded": False})
        assert call(server, "/health")[1]["loaded"] is False
        assert call(server, "/v1/chat/completions", chat(**OFF))[0] == 503
        assert call(server, "/load", {}) == (200, {"loaded": True})
        assert call(server, "/metrics")[1]["engine"]["gen"] == 2
        assert call(server, "/v1/status")[1]["started"] == started
        assert call(server, "/v1/chat/completions", chat(**OFF))[0] == 200
    finally:
        mock_server.stop(server)


def test_text_protocol_and_plain_replies():
    server = mock_server.start(flavor="llama")
    try:
        system = 'Werkzeuge: suche. Gib genau ein JSON-Objekt {"tool": ..., "arguments": {...}} aus.'
        _, reply = call(server, "/v1/chat/completions",
                        {"messages": [{"role": "system", "content": system}, {"role": "user", "content": "`x`"}]})
        assert json.loads(reply["choices"][0]["message"]["content"]) == {"tool": "suche", "arguments": {"text": "x"}}
        _, reply = call(server, "/v1/chat/completions",
                        {"messages": [{"role": "user", "content": "Wähle aus: a.py::f, b.py::g"}]})
        assert json.loads(reply["choices"][0]["message"]["content"]) == ["a.py::f", "b.py::g"]
    finally:
        mock_server.stop(server)
