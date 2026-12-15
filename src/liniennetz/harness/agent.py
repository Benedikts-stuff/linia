"""Agent loop of the navigator: system prompt, steps, context budget and the result of a run."""

from __future__ import annotations

import hashlib
import time
from dataclasses import asdict, dataclass, fields
from pathlib import Path
from typing import Any

from liniennetz.config import LLM_ERROR_LIMIT, MAPLESS, MAX_ANSWER_FUNCTIONS, MAX_CONTEXT_TOKENS, MAX_STEPS
from liniennetz.data.tasks import Task
from liniennetz.harness.llm import LLMClient, LLMReply, ServerDown, tool_choice_kwargs
from liniennetz.harness.log import RunLogger
from liniennetz.harness.tools import Toolbox
from liniennetz.tokens import TokenCounter

_PROMPT_FILE = Path(__file__).parent / "prompts" / "system.md"
_MAP_SEPARATOR = "\n---KARTE---\n"  # a line of its own between the general part and the map part
_MAP_PLACEHOLDER = "{karte}"
_HINT = "Bitte nutze ein Werkzeug oder `antworte`."
# After a reply whose calls equal those of the reply before: at temperature 0 the same context draws the same calls
# again, up to the step limit (dev pilot 2026-12-15: most runs without an answer ended in such a loop).
_REPEAT = ("Diesen Aufruf hast du eben schon genauso gemacht; sein Ergebnis steht unverändert oben. Du hast noch {left} "
           "Schritte. Kennst du die Stellen schon, rufe `antworte` auf; sonst lies eine Fundstelle mit `oeffne` oder "
           "`springe` oder suche nach etwas anderem.")
_LAST_STEP = (f"Das ist dein letzter Schritt. Rufe jetzt `antworte` auf, auch wenn du noch unsicher bist: höchstens "
              f"{MAX_ANSWER_FUNCTIONS} Funktionen, die wahrscheinlichste zuerst, jede mit ihrem Pfad im Repository.")


@dataclass(frozen=True)
class RunConfig:
    """Condition and limits of one run."""

    condition: str
    max_steps: int = MAX_STEPS
    max_context: int = MAX_CONTEXT_TOKENS


@dataclass(frozen=True)
class RunResult:
    """Outcome of one run.

    status is ok (antworte succeeded), no_answer (step limit), budget (context full), error (LLM_ERROR_LIMIT
    failed calls in a row) or engine_error (the task took the engine down too often to run, Ruling 68). answer
    holds the functions of antworte as given, empty unless ok. Tokens are summed over all calls, map_calls counts
    the successful station calls.
    """

    instance_id: str
    condition: str
    answer: tuple[str, ...]
    status: str
    steps: int
    prompt_tokens: int
    completion_tokens: int
    map_calls: int
    seconds: float

    def to_json(self) -> dict[str, Any]:
        return {**asdict(self), "answer": list(self.answer)}

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> RunResult:
        """Reads the keys of to_json; others, such as the kind of a result event, are ignored."""
        values = {f.name: data[f.name] for f in fields(cls)}
        return cls(**{**values, "answer": tuple(values["answer"])})


def system_prompt(condition: str, map_text: str | None) -> str:
    """The template's general part; with map_text, a blank line and its map part with map_text for {karte}.

    K0 is the only condition without a map, so a map_text that does not fit the condition raises ValueError, and
    so does a broken template (see _template_parts), whatever the condition.
    """
    if (map_text is None) != (condition == MAPLESS):
        raise ValueError(f"Bedingung {condition} passt nicht zum Kartentext: nur {MAPLESS} "
                         f"läuft ohne Karte, jede andere Bedingung mit.")
    general, map_part = _template_parts()
    if map_text is None:
        return general.strip()
    return f"{general.strip()}\n\n{map_part.strip().replace(_MAP_PLACEHOLDER, map_text)}"


def _template_parts() -> tuple[str, str]:
    """General part and map part of the template file.

    The file is edited by hand in the dev pilot, and the edits are not tested before the freeze. A separator line
    or {karte} lost in an edit would silently give every map condition a prompt without its map, or K0 the map
    part. So the separator line must occur exactly once and on a line of its own, and {karte} exactly once, below
    it; otherwise ValueError, also for K0.
    """
    text = _PROMPT_FILE.read_text(encoding="utf-8")
    general, separator, map_part = text.partition(_MAP_SEPARATOR)
    line = _MAP_SEPARATOR.strip()
    if not separator or text.count(line) != 1:
        raise ValueError(f"Prompt-Vorlage {_PROMPT_FILE}: Die Zeile {line} muss genau einmal vorkommen, als eigene "
                         f"Zeile ohne Leerzeichen.")
    if map_part.count(_MAP_PLACEHOLDER) != 1 or _MAP_PLACEHOLDER in general:
        raise ValueError(f"Prompt-Vorlage {_PROMPT_FILE}: Der Platzhalter {_MAP_PLACEHOLDER} muss genau einmal "
                         f"vorkommen, im Kartenteil nach der Zeile {line}.")
    return general, map_part


def prompt_hash() -> str:
    """SHA-256 of the template file."""
    return hashlib.sha256(_PROMPT_FILE.read_bytes()).hexdigest()


def run_task(task: Task, box: Toolbox, map_text: str | None, llm: LLMClient, logger: RunLogger, cfg: RunConfig,
             count: TokenCounter, meta: dict[str, Any] | None = None) -> RunResult:
    """Lets the model look for the functions to change for task, with the tools of box, until a limit or antworte.

    box serves this run only: its answer and map calls become the result. A step is one successful call of llm.
    Before it, the next prompt is estimated as prompt_tokens + completion_tokens of the last call, which hold the
    reply, plus count of the texts appended after the reply; above cfg.max_context the run ends with budget. A
    failed call is no step, and LLM_ERROR_LIMIT of them in a row end the run with error; ServerDown passes
    through at once, so the log has no result. A reply without a tool call gets a hint; the tool calls of a reply
    run in order up to the first final one. Before the last step a user message asks for antworte, and that call
    names antworte as its tool_choice; after a reply whose tool calls equal those of the reply before (same names and
    argument texts, in any order and number), a user message says so and how many steps are left. Both are hinweis
    events in the log; the call event of the forced step has tool_choice. The log gets start, call, llm_error, tool
    and hinweis events, then result.
    The start event holds instance_id, condition, prompt_sha256, map_sha256 (SHA-256 of map_text, None without a
    map) and the entries of meta, such as git_commit and git_dirty from run_condition (Ruling 35).
    """
    started = time.perf_counter()
    system = system_prompt(cfg.condition, map_text)
    map_sha256 = None if map_text is None else hashlib.sha256(map_text.encode("utf-8")).hexdigest()
    logger.event("start", instance_id=task.instance_id, condition=cfg.condition, prompt_sha256=prompt_hash(),
                 map_sha256=map_sha256, **(meta or {}))
    messages: list[dict[str, Any]] = [{"role": "system", "content": system},
                                      {"role": "user", "content": task.problem_statement}]
    tools = box.schemas()
    last_call, pending = 0, [system, task.problem_statement]  # pending: texts not in the token counts of a call
    steps = errors = prompt_tokens = completion_tokens = 0
    status = "no_answer"
    last_calls: frozenset[tuple[str, str]] = frozenset()
    while steps < cfg.max_steps:
        if last_call + sum(map(count, pending)) > cfg.max_context:
            status = "budget"
            break
        try:
            forced = "antworte" if steps + 1 == cfg.max_steps else None  # the last step must give the answer list
            reply = llm.chat(messages, tools=tools, **tool_choice_kwargs(forced))
        except ServerDown:
            raise
        except Exception as error:  # e.g. an HTTP 400 or 500 of the server: no step, but it counts
            errors += 1
            logger.event("llm_error", error=f"{type(error).__name__}: {error}", in_a_row=errors)
            if errors < LLM_ERROR_LIMIT:
                continue
            status = "error"
            break
        errors, steps = 0, steps + 1
        prompt_tokens += reply.prompt_tokens
        completion_tokens += reply.completion_tokens
        logger.event("call", **_call_event(steps, reply, forced))
        added, final = _act(box, reply, steps, logger)
        if final:
            status = "ok"
            break
        calls = frozenset((call.name, call.arguments) for call in reply.tool_calls)
        if note := _note(bool(calls) and calls == last_calls, cfg.max_steps - steps):
            logger.event("hinweis", step=steps, text=note)
            added.append({"role": "user", "content": note})
        last_calls = calls
        messages += added
        last_call, pending = reply.prompt_tokens + reply.completion_tokens, [m["content"] for m in added[1:]]
    answer = tuple(box.final_answer or ())  # set only by the final antworte
    result = RunResult(task.instance_id, cfg.condition, answer, status, steps, prompt_tokens, completion_tokens,
                       box.map_calls, time.perf_counter() - started)
    logger.event("result", **result.to_json())
    return result


def _act(box: Toolbox, reply: LLMReply, step: int, logger: RunLogger) -> tuple[list[dict[str, Any]], bool]:
    """Messages after a reply, the reply first, and whether antworte ended the run.

    Without tool calls the hint follows; else the result of each call in order, up to the first final one.
    """
    if not reply.tool_calls:
        return [{"role": "assistant", "content": reply.content or ""}, {"role": "user", "content": _HINT}], False
    calls = [{"id": c.id, "type": "function", "function": {"name": c.name, "arguments": c.arguments}}
             for c in reply.tool_calls]
    added: list[dict[str, Any]] = [{"role": "assistant", "content": reply.content, "tool_calls": calls}]
    for call in reply.tool_calls:
        text, final = box.call(call.name, call.arguments)
        logger.event("tool", step=step, id=call.id, name=call.name, result=text, final=final)
        added.append({"role": "tool", "tool_call_id": call.id, "content": text})
        if final:
            return added, True
    return added, False


def _note(repeated: bool, left: int) -> str | None:
    """User message after a step with left steps to go: _LAST_STEP before the last one, else _REPEAT after a repeat."""
    if left == 1:
        return _LAST_STEP
    return _REPEAT.format(left=left) if repeated and left > 1 else None


def _call_event(step: int, reply: LLMReply, tool_choice: str | None = None) -> dict[str, Any]:
    """Data of the call event: the reply as the client gave it, reasoning only if there is any, and the tool_choice
    of a forced call."""
    event = {"step": step, "content": reply.content,
             "tool_calls": [{"id": c.id, "name": c.name, "arguments": c.arguments} for c in reply.tool_calls],
             "finish_reason": reply.finish_reason, "prompt_tokens": reply.prompt_tokens,
             "completion_tokens": reply.completion_tokens, "meta": reply.meta}
    if reply.reasoning is not None:
        event["reasoning"] = reply.reasoning
    if tool_choice is not None:
        event["tool_choice"] = tool_choice
    return event
