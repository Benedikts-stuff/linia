"""Stand-in for the Qwen4 server (llama-server or Strata) for CPU smoke tests of the Liniennetz pipeline.

Serves the endpoints the pipeline uses: ``GET /health``, ``GET /props``, ``GET /v1/models``,
``POST /tokenize`` and ``POST /v1/chat/completions`` (OpenAI format, native tool
calls or the JSON text protocol). ``--flavor strata`` behaves like the Strata engine where the
pipeline can notice a difference: no ``/tokenize`` (404) but ``POST /v1/messages/count_tokens``;
``GET /v1/status`` (``started``) and ``GET /metrics`` (``engine.gen``); ``POST /load`` and
``POST /unload`` (a stopped engine answers chat requests with 503 and ``/health`` says
``"loaded": false``; every load counts up ``engine.gen``); ``build_info`` "Strata mock"; and Qwen4's
default thinking: a request that does not switch reasoning off gets a reply that ends inside the
thinking block (no content, no tool call, ``finish_reason`` "length"). The "model" is a fixed script: it opens a
station or searches, jumps to a symbol from the issue, searches again and then
answers with the function IDs it has seen in tool results. Its answers are
meaningless; it only exercises the plumbing (requests, tool calls, token usage,
logs, resume, report) without a GPU.

Run: ``uv run python -m liniennetz.devtools.mock_server --port 8080``
"""

from __future__ import annotations

import argparse
import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

TOKEN_RE = re.compile(r"\w+|[^\w\s]")
ID_RE = re.compile(r"[\w./-]+\.py::[A-Za-z_][\w.]*")
HERE_RE = re.compile(r"Du bist hier: S\d+ ([\w.]+) \[([^\]]+)\]")
TICK_RE = re.compile(r"`([A-Za-z_][\w.]*)")
IDENT_RE = re.compile(r"\b[A-Za-z_][A-Za-z0-9_]{3,}\b")
TOOL_NAMES = ("oeffne", "suche", "springe", "station", "antworte")


def count_tokens(text: str) -> int:
    return len(TOKEN_RE.findall(text or ""))


def message_text(message: dict[str, Any]) -> str:
    content = message.get("content")
    if isinstance(content, list):
        return " ".join(p.get("text", "") for p in content if isinstance(p, dict))
    return content or ""


def seen_ids(messages: list[dict[str, Any]]) -> list[str]:
    """Function IDs mentioned in tool results (native or text protocol), in order."""
    found: list[str] = []
    for m in messages:
        if m.get("role") == "system":
            continue
        text = message_text(m)
        found += ID_RE.findall(text)
        found += [f"{path}::{name}" for name, path in HERE_RE.findall(text)]
    return list(dict.fromkeys(found))


def issue_symbol(messages: list[dict[str, Any]]) -> str:
    user = next((message_text(m) for m in messages if m.get("role") == "user"), "")
    tick = TICK_RE.search(user)
    if tick:
        return tick.group(1).split(".")[-1]
    words = IDENT_RE.findall(user)
    return max(words, key=len) if words else "def"


def next_tool_call(messages: list[dict[str, Any]], tools: list[str]) -> tuple[str, dict[str, Any]]:
    """The scripted navigator: decide the next tool call from the number of earlier turns."""
    step = sum(1 for m in messages if m.get("role") == "assistant")
    symbol = issue_symbol(messages)
    if step == 0:
        if "station" in tools:
            return "station", {"id": "S1"}
        return "suche", {"text": symbol}
    if "antworte" not in tools:
        return "suche", {"text": symbol}
    if step == 1 and "springe" in tools:
        return "springe", {"symbol": symbol}
    if step == 2 and "suche" in tools:
        return "suche", {"text": symbol}
    answer = seen_ids(messages)[:5] or [symbol]
    return "antworte", {"funktionen": answer, "begruendung": ["Mock-Antwort"] * len(answer)}


def plain_reply(messages: list[dict[str, Any]]) -> str:
    """Replies without tools: station selection (JSON list) or a file summary (K3)."""
    last = message_text(messages[-1]) if messages else ""
    ids = list(dict.fromkeys(ID_RE.findall(last)))
    if ids:
        return json.dumps(ids[:60])
    return "Diese Datei enthält Hilfsfunktionen (Mock-Zusammenfassung)."


def thinking_requested(body: dict[str, Any]) -> bool:
    """Qwen4's template thinks unless the request switches it off (Strata's rule, serve/qwen4_dialect.py)."""
    kwargs = body.get("chat_template_kwargs") or {}
    return kwargs.get("enable_thinking") is not False and str(body.get("reasoning_effort")).lower() != "off"


def completion(body: dict[str, Any], flavor: str = "llama") -> dict[str, Any]:
    messages = body.get("messages") or []
    if flavor == "strata" and thinking_requested(body):
        prompt = sum(count_tokens(message_text(m)) for m in messages)
        budget = int(body.get("max_tokens") or 1024)
        return {
            "id": "mock-completion", "object": "chat.completion", "created": 0, "model": body.get("model", "mock"),
            "choices": [{"index": 0, "finish_reason": "length",
                         "message": {"role": "assistant", "content": None,
                                     "reasoning_content": "Ich denke nach … (Mock: Denkphase ohne Ende)"}}],
            "usage": {"prompt_tokens": prompt, "completion_tokens": budget, "total_tokens": prompt + budget},
        }
    tools = [t["function"]["name"] for t in body.get("tools") or [] if "function" in t]
    system = next((message_text(m) for m in messages if m.get("role") == "system"), "")
    text_protocol = not tools and '"tool"' in system and '"arguments"' in system
    if text_protocol:
        tools = [name for name in TOOL_NAMES if name in system]

    message: dict[str, Any] = {"role": "assistant", "content": None}
    if tools:
        name, arguments = next_tool_call(messages, tools)
        payload = json.dumps(arguments, ensure_ascii=False)
        if text_protocol:
            message["content"] = json.dumps({"tool": name, "arguments": arguments}, ensure_ascii=False)
            finish = "stop"
        else:
            message["tool_calls"] = [
                {"id": "call_1", "type": "function", "function": {"name": name, "arguments": payload}}
            ]
            finish = "tool_calls"
        produced = name + " " + payload
    else:
        message["content"] = plain_reply(messages)
        produced = message["content"]
        finish = "stop"

    prompt = sum(count_tokens(message_text(m)) for m in messages) + count_tokens(json.dumps(body.get("tools") or []))
    completion_tokens = max(1, count_tokens(produced))
    # as both servers report it: the prompt prefix reused from the cache (here: all but the last message)
    cached = prompt - count_tokens(message_text(messages[-1])) if len(messages) > 2 else 0
    return {
        "id": "mock-completion",
        "object": "chat.completion",
        "created": 0,
        "model": body.get("model", "mock"),
        "choices": [{"index": 0, "finish_reason": finish, "message": message}],
        "usage": {"prompt_tokens": prompt, "completion_tokens": completion_tokens,
                  "total_tokens": prompt + completion_tokens,
                  "prompt_tokens_details": {"cached_tokens": cached}},
        "timings": {"cache_n": cached, "prompt_n": prompt - cached, "prompt_ms": 1.0,
                    "predicted_n": completion_tokens, "predicted_ms": 1.0},
    }


COUNT_TOKENS_BASE = 12  # the rendered template around one user message, as Strata's count_tokens includes it


def anthropic_input_tokens(body: dict[str, Any]) -> int:
    """Strata's POST /v1/messages/count_tokens: the whole rendered prompt, template included."""
    messages = body.get("messages") or []
    return COUNT_TOKENS_BASE + sum(count_tokens(message_text(m)) for m in messages)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 - silence request logs
        pass

    def _send(self, status: int, payload: dict[str, Any]) -> None:
        data = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    @property
    def flavor(self) -> str:
        return getattr(self.server, "flavor", "llama")

    def do_GET(self) -> None:  # noqa: N802 - http.server API
        strata = self.flavor == "strata"
        loaded = bool(getattr(self.server, "loaded", True))
        if self.path == "/health":
            if strata:
                self._send(200, {"status": "ok", "loaded": loaded, "service": "strata",
                                 "family": getattr(self.server, "family", "qwen4"),
                                 "model": "qwen4", "max_context": 262144})
            else:
                self._send(200, {"status": "ok"})
        elif self.path == "/props":
            template = ("mock Qwen4 template: Reasoning effort is set to {effort}. <function={function-name}>"
                        if strata else "mock template with tool calls")
            self._send(200, {"build_info": "Strata mock" if strata else "b0-mock", "model_path": "mock.gguf",
                             "total_slots": 1, "chat_template": template,
                             "default_generation_settings": {"n_ctx": 65536}})
        elif self.path in ("/v1/models", "/models"):
            self._send(200, {"object": "list", "data": [{"id": "qwen4", "object": "model", "owned_by": self.flavor}]})
        elif strata and self.path == "/v1/status":
            self._send(200, {"service": "strata", "model": "qwen4", "loaded": loaded,
                             "started": getattr(self.server, "started", 0), "uptime_s": 0})
        elif strata and self.path.split("?")[0] == "/metrics":
            # the engine's INFO facts as the frozen liniennetz config leaves them (rig/strata-qwen4-liniennetz.json)
            engine = {"model": "qwen4", "max_context": 262144, "gen": getattr(self.server, "gen", 1),
                      "drafting": "dflash2", "lookup": 0, "spec": 8, "mtp_max": 0, "conversation_cache_mib": 0,
                      "cvec": 0, "expert_slots": 10240, "experts": 10240, "kv_resident": 0, "vram_free_mib": 900}
            engine.update(getattr(self.server, "engine_overrides", {}))
            self._send(200, {"engine": engine})
        else:
            self._send(404, {"error": "not found"})

    def do_POST(self) -> None:  # noqa: N802 - http.server API
        length = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(length) or b"{}")
        requests = getattr(self.server, "requests", None)
        if requests is not None:
            requests.append({"path": self.path, "body": body})
        strata = self.flavor == "strata"
        if self.path == "/tokenize" and not strata:
            self._send(200, {"tokens": list(range(count_tokens(body.get("content", ""))))})
        elif strata and self.path == "/v1/messages/count_tokens":
            self._send(200, {"input_tokens": anthropic_input_tokens(body)})
        elif strata and self.path == "/load":
            with self.server.lock:  # type: ignore[attr-defined]
                if not self.server.loaded:  # type: ignore[attr-defined]
                    self.server.gen += 1  # type: ignore[attr-defined]  # a new engine process
                    self.server.loaded = True  # type: ignore[attr-defined]
            self._send(200, {"loaded": True})
        elif strata and self.path == "/unload":
            self.server.loaded = False  # type: ignore[attr-defined]
            self._send(200, {"loaded": False})
        elif self.path in ("/v1/chat/completions", "/chat/completions"):
            if strata and not getattr(self.server, "loaded", True):
                self._send(503, {"error": {"message": "the engine is not running (POST /load starts it)",
                                           "type": "service_unavailable"}})
            else:
                self._send(200, completion(body, self.flavor))
        else:
            self._send(404, {"error": "not found"})


def make_server(host: str, port: int, flavor: str = "llama") -> ThreadingHTTPServer:
    if flavor not in ("llama", "strata"):
        raise ValueError(f"unknown flavor {flavor!r}: llama or strata")
    server = ThreadingHTTPServer((host, port), Handler)
    server.flavor = flavor  # type: ignore[attr-defined]
    server.requests = []  # type: ignore[attr-defined]  # every POST body, for tests
    server.loaded = True  # type: ignore[attr-defined]  # Strata: is the engine running?
    server.gen = 1  # type: ignore[attr-defined]  # Strata: which engine process this is
    server.started = 1_700_000_000  # type: ignore[attr-defined]  # Strata: when the server started (fixed)
    server.lock = threading.Lock()  # type: ignore[attr-defined]
    server.family = "qwen4"  # type: ignore[attr-defined]  # Strata: what /health reports (tests change it)
    server.engine_overrides = {}  # type: ignore[attr-defined]  # Strata: /metrics engine fields to change in tests
    return server


def start(host: str = "127.0.0.1", port: int = 0, flavor: str = "llama") -> ThreadingHTTPServer:
    """Start the mock in a daemon thread; port 0 picks a free port (see ``server.server_port``); stop ends it."""
    server = make_server(host, port, flavor)
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
    return server


def stop(server: ThreadingHTTPServer) -> None:
    """End a mock from start and free its port."""
    server.shutdown()
    server.server_close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Mock-Server (llama-server oder Strata) für Rauchtests ohne GPU")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--flavor", choices=("llama", "strata"), default="llama")
    args = parser.parse_args(argv)
    server = make_server(args.host, args.port, args.flavor)
    server.requests = None  # type: ignore[attr-defined]  # a long-running mock keeps no request log
    print(f"Mock-Server ({args.flavor}) läuft auf http://{args.host}:{args.port} (Strg+C beendet)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
