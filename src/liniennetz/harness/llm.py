"""LLM clients: the OpenAI-compatible server, a test double, the text tool protocol, and token counting."""

from __future__ import annotations

import functools
import http.client
import json
import urllib.error
import urllib.request
from collections import deque
from dataclasses import dataclass, field, replace
from typing import Any, Protocol

import openai
from openai.types.chat import ChatCompletion

from liniennetz.config import REASONING_EFFORTS, SEED

_REASONING_EFFORTS = tuple(None if name == "none" else name for name in REASONING_EFFORTS)  # none: send none
_SERVER_DOWN_STATUS = frozenset({502, 503, 504})  # e.g. Strata while its engine is dead or restarts
_META_FIELDS = ("timings", "strata_rejected_tool_calls", "strata_unread_tool_markup")  # top level of a reply
_STRATA_COUNT_PATH = "/v1/messages/count_tokens"
_COUNT_TIMEOUT = 60.0  # seconds per token count request
_MARKER_TIMEOUT = 10.0  # seconds per request of engine_marker
_COUNT_CACHE_SIZE = 1024  # texts per counter; bounded, because summaries count whole files


class ServerDown(Exception):
    """The inference server is unreachable or not ready: never the model's fault, never a miss."""


@dataclass(frozen=True)
class ToolCall:
    """Tool call of the model; arguments is JSON text."""

    id: str
    name: str
    arguments: str


@dataclass(frozen=True)
class LLMReply:
    """One answer of the model.

    reasoning is the server's reasoning_content, if any. meta is what the server reports about the call
    (from OpenAIClient: cached_tokens, and Strata's timings and strata_* fields); == ignores it.
    """

    content: str | None
    tool_calls: tuple[ToolCall, ...]
    prompt_tokens: int
    completion_tokens: int
    finish_reason: str | None = None
    reasoning: str | None = None
    meta: dict[str, Any] = field(default_factory=dict, compare=False)


class LLMClient(Protocol):
    def chat(self, messages: list[dict], tools: list[dict] | None = None,
             max_tokens: int = 1024, tool_choice: str | None = None) -> LLMReply: ...


def tool_choice_kwargs(tool_choice: str | None) -> dict[str, str]:
    """{"tool_choice": name} for a forced call, else nothing: a client that has no such parameter still works."""
    return {"tool_choice": tool_choice} if tool_choice else {}


class OpenAIClient:
    """LLMClient for an OpenAI-compatible server such as llama-server or Strata; base_url ends in /v1.

    Each request sends temperature and seed (without temperature, Strata samples at its model card's 0.7),
    presence and frequency penalty 0 (llama-server applies a server-side presence penalty even at
    temperature 0) and, unless reasoning_effort is None, the effort and the matching enable_thinking switch
    of the chat template. Without tools (None or empty) the request has no tools key. The SDK never
    retries, so an engine restart cannot hide in a retry: connection errors, timeouts and HTTP 502, 503 and
    504 raise ServerDown; other errors pass on unchanged.
    """

    def __init__(self, base_url: str, model: str = "qwen4", temperature: float = 0.0, seed: int = SEED,
                 timeout: float = 300.0, reasoning_effort: str | None = "off") -> None:
        if reasoning_effort not in _REASONING_EFFORTS:
            raise ValueError(f"Unbekannter reasoning_effort {reasoning_effort!r}; erlaubt sind "
                             "'off', 'low', 'high', 'xhigh' und None.")
        self._client = openai.OpenAI(base_url=base_url, api_key="local", max_retries=0, timeout=timeout)
        self._fixed: dict[str, Any] = {"model": model, "temperature": temperature, "seed": seed,
                                       "presence_penalty": 0.0, "frequency_penalty": 0.0}
        if reasoning_effort is not None:
            thinking = reasoning_effort != "off"
            self._fixed["extra_body"] = {"reasoning_effort": reasoning_effort,
                                         "chat_template_kwargs": {"enable_thinking": thinking}}

    def chat(self, messages: list[dict], tools: list[dict] | None = None,
             max_tokens: int = 1024, tool_choice: str | None = None) -> LLMReply:
        request = {**self._fixed, "messages": messages, "max_tokens": max_tokens}
        if tools:
            request["tools"] = tools
            if tool_choice:  # the name of the one tool the reply must call
                request["tool_choice"] = {"type": "function", "function": {"name": tool_choice}}
        try:
            response = self._client.chat.completions.create(**request)
        except openai.APIConnectionError as error:  # the timeout included
            raise ServerDown(f"Server nicht erreichbar: {error}") from error
        except openai.APIStatusError as error:
            if error.status_code in _SERVER_DOWN_STATUS:
                message = f"Server nicht bereit (HTTP {error.status_code}): {error.message}"
                raise ServerDown(message) from error
            raise
        return _reply_of(response)


def _reply_of(response: ChatCompletion) -> LLMReply:
    choice, usage = response.choices[0], response.usage
    details = usage.prompt_tokens_details
    extra = response.model_extra or {}  # fields the SDK does not know, such as Strata's
    meta = {"cached_tokens": details.cached_tokens if details is not None else None,
            **{key: extra[key] for key in _META_FIELDS if key in extra}}
    calls = tuple(ToolCall(call.id, call.function.name, call.function.arguments)
                  for call in choice.message.tool_calls or ())
    return LLMReply(choice.message.content, calls, usage.prompt_tokens, usage.completion_tokens,
                    choice.finish_reason, getattr(choice.message, "reasoning_content", None), meta)


class FakeLLM:
    """LLMClient for tests: answers with the replies in order; an exception among them is raised in its turn.

    Each call first records {"messages": copy of the list, "tools": tools} in calls.
    """

    def __init__(self, replies: list[LLMReply | Exception]) -> None:
        self._replies = deque(replies)
        self.calls: list[dict] = []

    def chat(self, messages: list[dict], tools: list[dict] | None = None,
             max_tokens: int = 1024, tool_choice: str | None = None) -> LLMReply:
        self.calls.append({"messages": list(messages), "tools": tools}
                          | ({"tool_choice": tool_choice} if tool_choice else {}))
        if not self._replies:
            raise IndexError("FakeLLM hat keine Antworten mehr.")
        reply = self._replies.popleft()
        if isinstance(reply, Exception):
            raise reply
        return reply


class TextToolAdapter:
    """LLMClient that offers tools as text, for when the server's native tool format fails the probe.

    The inner client never gets tools. Tool results go to it as user messages "Ergebnis von <name>:", and
    the calls of earlier assistant messages as JSON {"tool": ..., "arguments": {...}} in their text. With
    tools, the first system message (a new one if there is none) lists them and asks for exactly one such
    object; the first JSON object with a key "tool" in the answer, or in Qwen's own shape {"name": ...,
    "arguments": {...}}, becomes the call "t1" and leaves the content, as a native call would. All other
    fields of the inner reply pass through unchanged.
    """

    def __init__(self, inner: LLMClient) -> None:
        self._inner = inner

    def chat(self, messages: list[dict], tools: list[dict] | None = None,
             max_tokens: int = 1024, tool_choice: str | None = None) -> LLMReply:
        # tool_choice has no effect here: the inner client gets no tools, only the messages ask for the tool
        messages = _as_text(messages)
        if not tools:
            return self._inner.chat(messages, tools=None, max_tokens=max_tokens)
        reply = self._inner.chat(_with_tool_list(messages, tools), tools=None, max_tokens=max_tokens)
        found = _find_tool_call(reply.content or "")
        if found is None:
            return reply
        call, rest = found
        return replace(reply, content=rest or None, tool_calls=(call,))


def _as_text(messages: list[dict]) -> list[dict]:
    names: dict[str | None, str] = {}  # tool call id -> name of the latest call with that id
    converted = []
    for message in messages:
        if message.get("role") == "tool":
            name = message.get("name") or names.get(message.get("tool_call_id"), "Werkzeug")
            result = message.get("content") or ""
            converted.append({"role": "user", "content": f"Ergebnis von {name}:\n{result}"})
        elif message.get("role") == "assistant" and message.get("tool_calls"):
            names.update((call.get("id"), call["function"]["name"]) for call in message["tool_calls"])
            lines = [message["content"]] if message.get("content") else []
            lines += [_call_as_text(call) for call in message["tool_calls"]]
            converted.append({"role": "assistant", "content": "\n".join(lines)})
        else:
            converted.append(message)
    return converted


def _call_as_text(call: dict) -> str:
    function = call["function"]
    try:
        arguments = json.loads(function["arguments"])
    except (TypeError, json.JSONDecodeError):
        arguments = function["arguments"]  # not JSON: shown as it came
    return json.dumps({"tool": function["name"], "arguments": arguments}, ensure_ascii=False)


def _with_tool_list(messages: list[dict], tools: list[dict]) -> list[dict]:
    text = _tool_list(tools)
    for i, message in enumerate(messages):
        if message.get("role") == "system":
            system = {**message, "content": f"{message.get('content') or ''}\n\n{text}"}
            return [*messages[:i], system, *messages[i + 1:]]
    return [{"role": "system", "content": text}, *messages]


def _tool_list(tools: list[dict]) -> str:
    lines = ["Werkzeuge:"]
    for tool in tools:
        function = tool["function"]
        lines.append(f"- {function['name']}: {function.get('description', '')}".rstrip())
        lines.append(f"  Parameter: {json.dumps(function.get('parameters', {}), ensure_ascii=False)}")
    lines.append('Für einen Werkzeugaufruf gib genau ein JSON-Objekt der Form {"tool": "<Name>", '
                 '"arguments": {...}} aus. Das Ergebnis bekommst du in der nächsten Nachricht.')
    return "\n".join(lines)


def _find_tool_call(text: str) -> tuple[ToolCall, str] | None:
    """The call of the first JSON object in text with a key "tool", or with the keys "name" and "arguments" as Qwen
    writes calls, and text without that object."""
    decoder = json.JSONDecoder()
    start = text.find("{")
    while start >= 0:
        try:
            value, end = decoder.raw_decode(text, start)
        except json.JSONDecodeError:
            pass
        else:
            if isinstance(value, dict) and ("tool" in value or {"name", "arguments"} <= value.keys()):
                name = value["tool"] if "tool" in value else value["name"]
                call = ToolCall("t1", str(name), json.dumps(value.get("arguments", {})))
                return call, (text[:start] + text[end:]).strip()
        start = text.find("{", start + 1)
    return None


class ServerTokenCounter:
    """TokenCounter that counts with the server's tokenizer; see llama_token_counter.

    endpoint is the full URL it counts with, None before the first request.
    """

    def __init__(self, server_url: str) -> None:
        server = server_url.rstrip("/")
        self._tokenize_url, self._strata_url = f"{server}/tokenize", f"{server}{_STRATA_COUNT_PATH}"
        self.endpoint: str | None = None
        self._baseline: int | None = None
        self._cached = functools.lru_cache(maxsize=_COUNT_CACHE_SIZE)(self._request)

    def __call__(self, text: str) -> int:
        return self._cached(text) if text else 0

    def _request(self, text: str) -> int:
        if self.endpoint != self._strata_url:
            try:
                tokens = _count_post(self._tokenize_url, {"content": text})["tokens"]
            except urllib.error.HTTPError as error:
                if error.code != 404:
                    raise
                error.close()
                self.endpoint = self._strata_url
            else:
                self.endpoint = self._tokenize_url
                return len(tokens)
        if self._baseline is None:
            self._baseline = self._strata_tokens("")
        return self._strata_tokens(text) - self._baseline

    def _strata_tokens(self, text: str) -> int:
        """Tokens of a request with text as its only message, thinking off, as Strata renders it."""
        request = {"model": "qwen4", "messages": [{"role": "user", "content": text}],
                   "thinking": {"type": "disabled"}}
        return _count_post(self._strata_url, request)["input_tokens"]


def llama_token_counter(server_url: str) -> ServerTokenCounter:
    """TokenCounter of the server at server_url (without /v1).

    It counts with llama-server's POST /tokenize. If that answers 404, it counts with Strata for the rest
    of its life: POST /v1/messages/count_tokens counts a whole request, so a text costs the tokens of a
    request with it minus those of the same request with "" (asked once). "" counts 0 without a request,
    and counts are cached per text. As in OpenAIClient, an unreachable server (refused, timed out) and HTTP
    502, 503 and 504 raise ServerDown, and so does a broken answer; other HTTP errors pass on as
    urllib.error.HTTPError.
    """
    return ServerTokenCounter(server_url)


def _count_post(url: str, payload: dict) -> dict:
    """_post_json, but an unreachable server, HTTP 502, 503 and 504 (Ruling 27) and a broken answer, such as a
    cut-off or non-JSON body, raise ServerDown.

    Other HTTP errors pass on, so that a 404 of /tokenize can switch the counter to Strata.
    """
    try:
        return _post_json(url, payload)
    except urllib.error.HTTPError as error:  # before URLError: an HTTPError is a URLError with a status
        if error.code not in _SERVER_DOWN_STATUS:
            raise
        error.close()
        raise ServerDown(f"Server nicht bereit (HTTP {error.code}) beim Zählen der Tokens über {url}: "
                         f"{error.reason}") from error
    except (urllib.error.URLError, TimeoutError, ConnectionError) as error:
        cause = error.reason if isinstance(error, urllib.error.URLError) else error
        raise ServerDown(f"Server nicht erreichbar beim Zählen der Tokens über {url}: {cause}") from error
    except (http.client.HTTPException, json.JSONDecodeError, UnicodeDecodeError) as error:  # e.g. a cut-off body
        raise ServerDown(f"Server antwortete fehlerhaft beim Zählen der Tokens über {url}: "
                         f"{str(error) or type(error).__name__}") from error


def engine_marker(server_url: str) -> str | None:
    """Marker "<started>:<gen>" from Strata's GET /v1/status and GET /metrics, or None; never raises.

    The marker changes when Strata restarts its engine, which it may do inside a request. It is None for
    a server without both values, such as llama-server, and on any error. Each request may take 10 s.
    """
    server = server_url.rstrip("/")
    try:
        started = _get_json(f"{server}/v1/status")["started"]
        generation = _get_json(f"{server}/metrics")["engine"]["gen"]
    except Exception:  # unreachable, no JSON, other fields: no marker
        return None
    return f"{started}:{generation}"


def _post_json(url: str, payload: dict) -> dict:
    """JSON answer to payload POSTed as JSON; an HTTP error status raises urllib.error.HTTPError."""
    request = urllib.request.Request(url, data=json.dumps(payload).encode(),
                                     headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=_COUNT_TIMEOUT) as response:
        return json.load(response)


def _get_json(url: str) -> Any:
    request = urllib.request.Request(url, headers={"Accept": "application/json"})
    with urllib.request.urlopen(request, timeout=_MARKER_TIMEOUT) as response:
        return json.load(response)
