import pytest
from liniennetz.harness.agent import RunConfig, prompt_hash, run_task, system_prompt
from liniennetz.harness.llm import FakeLLM, ServerDown
from liniennetz.harness.log import RunLogger
from tests.helpers import TASK, make_box, reply_tool, words

ANSWER = {"funktionen": ["shop/pricing.py::apply_discount"], "begruendung": ["Rabatt"]}

def test_run_task_ok(tmp_path):
    llm = FakeLLM([reply_tool("station", {"id": "S1"}), reply_tool("antworte", ANSWER)])
    log = tmp_path / "r.jsonl"
    res = run_task(TASK, make_box(), "KARTE", llm, RunLogger(log), RunConfig("K4"), words)
    assert (res.status, res.steps, res.prompt_tokens, res.completion_tokens, res.map_calls) == ("ok", 2, 200, 20, 1)
    assert res.answer == ("shop/pricing.py::apply_discount",)
    assert RunLogger.finished(log)

def test_three_llm_errors_end_with_error(tmp_path):
    llm = FakeLLM([RuntimeError("down")] * 3)
    res = run_task(TASK, make_box(), "KARTE", llm, RunLogger(tmp_path / "r.jsonl"), RunConfig("K4"), words)
    assert (res.status, res.answer) == ("error", ())

def test_step_limit_gives_no_answer(tmp_path):
    llm = FakeLLM([reply_tool("suche", {"text": "total"})] * 3)
    res = run_task(TASK, make_box(False), None, llm, RunLogger(tmp_path / "r.jsonl"), RunConfig("K0", max_steps=3), words)
    assert (res.status, res.steps) == ("no_answer", 3)

def test_context_budget_stops_run(tmp_path):
    llm = FakeLLM([reply_tool("suche", {"text": "total"}, p=70_000)] * 2)
    res = run_task(TASK, make_box(False), None, llm, RunLogger(tmp_path / "r.jsonl"), RunConfig("K0"), words)
    assert (res.status, res.steps) == ("budget", 1)

def test_map_text_only_in_map_conditions():
    assert "KARTE-XYZ" in system_prompt("K4", "KARTE-XYZ")
    assert "KARTE-XYZ" not in system_prompt("K0", None)

def test_prompt_hash_is_a_stable_sha256():
    assert len(prompt_hash()) == 64 and prompt_hash() == prompt_hash()

def test_server_down_is_raised_not_counted(tmp_path):
    with pytest.raises(ServerDown):
        run_task(TASK, make_box(), "KARTE", FakeLLM([ServerDown("weg")]),
                 RunLogger(tmp_path / "r.jsonl"), RunConfig("K4"), words)

# Beyond the plan's tests: the controller rulings (start event; finish_reason, reasoning and meta in the
# call event), the messages the model sees, the budget estimate, error counting, the log and the template.

import hashlib
import json
import re
from dataclasses import replace
from pathlib import Path
from liniennetz.config import LLM_ERROR_LIMIT, MAX_ANSWER_FUNCTIONS, MAX_STEPS
from liniennetz.harness import agent
from liniennetz.harness.agent import RunResult
from liniennetz.harness.llm import LLMReply, TextToolAdapter, ToolCall

HINT = "Bitte nutze ein Werkzeug oder `antworte`."
OPEN = {"datei": "shop/pricing.py", "von": 1, "bis": 3}

def events(path):
    return [json.loads(line) for line in path.read_text().splitlines()]

def run_k4(tmp_path, replies, **cfg):
    """Runs TASK in K4 on the fixture map; returns the result, the fake LLM and the log's events."""
    llm, log = FakeLLM(replies), tmp_path / "r.jsonl"
    res = run_task(TASK, make_box(), "KARTE", llm, RunLogger(log), RunConfig("K4", **cfg), words)
    return res, llm, events(log)

def test_log_starts_with_instance_condition_prompt_hash_and_map_hash(tmp_path):
    _, _, log = run_k4(tmp_path, [reply_tool("antworte", ANSWER)])
    assert log[0] == {"kind": "start", "instance_id": "t1", "condition": "K4", "prompt_sha256": prompt_hash(),
                      "map_sha256": hashlib.sha256("KARTE".encode()).hexdigest()}

def test_start_event_takes_the_run_meta_and_has_no_map_hash_without_a_map(tmp_path):
    # Ruling 35: the log names the code it was made with (run_condition passes it) and the map text the run saw.
    log = tmp_path / "r.jsonl"
    run_task(TASK, make_box(False), None, FakeLLM([reply_tool("antworte", ANSWER)]), RunLogger(log),
             RunConfig("K0"), words, {"git_commit": "c0ffee", "git_dirty": True})
    assert events(log)[0] == {"kind": "start", "instance_id": "t1", "condition": "K0", "prompt_sha256": prompt_hash(),
                              "map_sha256": None, "git_commit": "c0ffee", "git_dirty": True}

def test_call_event_logs_meta_unchanged(tmp_path):
    _, _, log = run_k4(tmp_path, [replace(reply_tool("antworte", ANSWER), meta={"cached_tokens": 7})])
    assert log[1]["kind"] == "call" and log[1]["meta"] == {"cached_tokens": 7}

def test_call_event_holds_the_whole_reply(tmp_path):
    reply = replace(reply_tool("antworte", ANSWER), content="Gefunden.", finish_reason="tool_calls",
                    reasoning="Der Rabatt steht in pricing.", meta={"cached_tokens": 0, "timings": {"prompt_n": 12}})
    _, _, log = run_k4(tmp_path, [reply])
    assert log[1] == {"kind": "call", "step": 1, "content": "Gefunden.",
                      "tool_calls": [{"id": "c1", "name": "antworte", "arguments": json.dumps(ANSWER)}],
                      "finish_reason": "tool_calls", "reasoning": "Der Rabatt steht in pricing.",
                      "prompt_tokens": 100, "completion_tokens": 10,
                      "meta": {"cached_tokens": 0, "timings": {"prompt_n": 12}}}

def test_call_event_has_reasoning_only_if_the_reply_has_some(tmp_path):
    _, _, log = run_k4(tmp_path, [reply_tool("antworte", ANSWER)])
    assert "reasoning" not in log[1] and (log[1]["finish_reason"], log[1]["meta"]) == (None, {})

@pytest.mark.parametrize("condition, map_text", [("K0", "KARTE"), ("K4", None), ("K4s", None)])
def test_system_prompt_refuses_a_map_that_does_not_fit_the_condition(condition, map_text):
    with pytest.raises(ValueError, match=f"Bedingung {condition} "):
        system_prompt(condition, map_text)

def test_messages_follow_the_tool_protocol(tmp_path):
    replies = [reply_tool("station", {"id": "S1"}), LLMReply("Ich lese weiter.", (), 100, 10),
               reply_tool("antworte", ANSWER)]
    res, llm, _ = run_k4(tmp_path, replies)
    first, second, third = (request["messages"] for request in llm.calls)
    assert first == [{"role": "system", "content": system_prompt("K4", "KARTE")},
                     {"role": "user", "content": TASK.problem_statement}]
    call = {"id": "c1", "type": "function", "function": {"name": "station", "arguments": '{"id": "S1"}'}}
    result = make_box().call("station", '{"id": "S1"}')[0]
    assert second[2:] == [{"role": "assistant", "content": None, "tool_calls": [call]},
                          {"role": "tool", "tool_call_id": "c1", "content": result}]
    assert third[4:] == [{"role": "assistant", "content": "Ich lese weiter."}, {"role": "user", "content": HINT}]
    assert all(request["tools"] == make_box().schemas() for request in llm.calls)
    assert (res.status, res.steps) == ("ok", 3)

def test_tool_calls_of_a_reply_run_in_order_up_to_the_final_one(tmp_path):
    station, answer = ToolCall("c1", "station", '{"id": "S1"}'), ToolCall("c2", "antworte", json.dumps(ANSWER))
    res, _, log = run_k4(tmp_path / "answer_first", [LLMReply(None, (answer, station), 100, 10)])
    assert (res.status, res.steps, res.map_calls) == ("ok", 1, 0)
    assert [e["kind"] for e in log] == ["start", "call", "tool", "result"]
    res, _, _ = run_k4(tmp_path / "station_first", [LLMReply(None, (station, answer), 100, 10)])
    assert (res.status, res.steps, res.map_calls, res.answer) == ("ok", 1, 1, tuple(ANSWER["funktionen"]))

def test_broken_tool_calls_reach_the_model_as_errors_and_the_run_goes_on(tmp_path):
    broken = LLMReply(None, (ToolCall("c1", "oeffne", "{kaputt"), ToolCall("c2", "fliegen", "{}")), 100, 10)
    res, llm, _ = run_k4(tmp_path, [broken, reply_tool("antworte", ANSWER)])
    assert (res.status, res.steps) == ("ok", 2)
    results = [(m["tool_call_id"], m["content"].splitlines()[0]) for m in llm.calls[1]["messages"][3:]]
    assert results == [("c1", "Fehler: Argumente sind kein gültiges JSON"),
                       ("c2", "Fehler: unbekanntes Werkzeug fliegen")]

def test_the_text_protocol_carries_a_whole_run(tmp_path):
    inner = FakeLLM([LLMReply('{"tool": "station", "arguments": {"id": "S1"}}', (), 100, 10),
                     LLMReply(f'Fertig. {{"tool": "antworte", "arguments": {json.dumps(ANSWER)}}}', (), 100, 10)])
    res = run_task(TASK, make_box(), "KARTE", TextToolAdapter(inner), RunLogger(tmp_path / "r.jsonl"),
                   RunConfig("K4"), words)
    assert (res.status, res.steps, res.map_calls, res.answer) == ("ok", 2, 1, tuple(ANSWER["funktionen"]))
    history = inner.calls[1]["messages"][2:]
    assert history[0] == {"role": "assistant", "content": '{"tool": "station", "arguments": {"id": "S1"}}'}
    assert history[1]["content"].startswith("Ergebnis von station:\nS1 shop/pricing.py::compute_total")
    assert [request["tools"] for request in inner.calls] == [None, None]

def test_an_empty_answer_is_a_final_answer(tmp_path):
    res, _, _ = run_k4(tmp_path, [reply_tool("antworte", {"funktionen": []})])
    assert (res.status, res.answer, res.steps) == ("ok", (), 1)

def test_llm_errors_end_the_run_only_in_a_row(tmp_path):
    errors = [RuntimeError("HTTP 500")] * (LLM_ERROR_LIMIT - 1)
    res, _, log = run_k4(tmp_path, [*errors, reply_tool("oeffne", OPEN), *errors, reply_tool("antworte", ANSWER)])
    assert (res.status, res.steps) == ("ok", 2)
    assert [e["in_a_row"] for e in log if e["kind"] == "llm_error"] == [*range(1, LLM_ERROR_LIMIT)] * 2
    assert log[1] == {"kind": "llm_error", "error": "RuntimeError: HTTP 500", "in_a_row": 1}

@pytest.mark.parametrize("replies, cfg, status", [
    ([reply_tool("antworte", ANSWER)], {}, "ok"),
    ([RuntimeError("down")] * LLM_ERROR_LIMIT, {}, "error"),
    ([reply_tool("oeffne", OPEN)], {"max_steps": 1}, "no_answer"),
    ([reply_tool("oeffne", OPEN, p=70_000)] * 2, {}, "budget"),
])
def test_every_end_of_a_run_logs_the_result_last(tmp_path, replies, cfg, status):
    res, _, log = run_k4(tmp_path, replies, **cfg)
    assert res.status == status and RunLogger.finished(tmp_path / "r.jsonl")
    assert log[-1] == {"kind": "result", **res.to_json()} and RunResult.from_json(log[-1]) == res

def test_server_down_after_a_step_leaves_the_log_without_result(tmp_path):
    log = tmp_path / "r.jsonl"
    with pytest.raises(ServerDown):
        run_task(TASK, make_box(), "KARTE", FakeLLM([reply_tool("station", {"id": "S1"}), ServerDown("weg")]),
                 RunLogger(log), RunConfig("K4"), words)
    assert not RunLogger.finished(log) and [e["kind"] for e in events(log)] == ["start", "call", "tool"]

def test_budget_stops_before_a_first_prompt_that_is_too_long(tmp_path):
    res, llm, _ = run_k4(tmp_path, [reply_tool("antworte", ANSWER)], max_context=10)
    assert (res.status, res.steps, llm.calls) == ("budget", 0, [])

def test_budget_adds_the_texts_after_the_last_reply_to_the_tokens_of_its_call(tmp_path):
    limit = 1000 + 10 + words(make_box().call("oeffne", json.dumps(OPEN))[0])  # the reply is in the 1010
    for max_context, status, steps in [(limit - 1, "budget", 1), (limit, "ok", 2)]:
        replies = [reply_tool("oeffne", OPEN, p=1000), reply_tool("antworte", ANSWER)]
        res, _, _ = run_k4(tmp_path / str(max_context), replies, max_context=max_context)
        assert (res.status, res.steps) == (status, steps)

def test_a_failing_token_counter_is_no_llm_error(tmp_path):
    def count(text):
        if text not in (system_prompt("K4", "KARTE"), TASK.problem_statement):
            raise ConnectionError("Zähler nicht erreichbar")
        return words(text)
    llm = FakeLLM([reply_tool("oeffne", OPEN)] * 5)
    with pytest.raises(ConnectionError):
        run_task(TASK, make_box(), "KARTE", llm, RunLogger(tmp_path / "r.jsonl"), RunConfig("K4"), count)
    assert len(llm.calls) == 1

def test_run_logger_appends_one_json_line_per_event(tmp_path):
    path = tmp_path / "runs" / "K4" / "t1.jsonl"
    RunLogger(path).event("start", instance_id="t1")
    RunLogger(path).event("tool", result="Rabatt für „TEN“\nzweite Zeile\ud800")  # a lone surrogate, too
    assert events(path) == [{"kind": "start", "instance_id": "t1"},
                            {"kind": "tool", "result": "Rabatt für „TEN“\nzweite Zeile\ud800"}]

def test_finished_needs_a_whole_result_event(tmp_path):
    path, cut = tmp_path / "r.jsonl", tmp_path / "cut.jsonl"
    assert not RunLogger.finished(path)
    RunLogger(path).event("tool", result='{"kind": "result"}')
    assert not RunLogger.finished(path)
    cut.write_text(path.read_text() + '{"kind": "result", "sta')
    assert not RunLogger.finished(cut)
    RunLogger(path).event("result", status="ok")
    assert RunLogger.finished(path)

def test_template_parts_are_trimmed_joined_and_keep_their_braces(tmp_path, monkeypatch):
    template = tmp_path / "system.md"
    template.write_text('Rufe so auf: {"tool": "antworte"}\n\n---KARTE---\n\nKarte:\n{karte}\nZum Beispiel '
                        '{"id": "S1"}.\n\n', encoding="utf-8")
    monkeypatch.setattr(agent, "_PROMPT_FILE", template)
    assert system_prompt("K0", None) == 'Rufe so auf: {"tool": "antworte"}'
    assert system_prompt("K1", "S1 f {x}") == ('Rufe so auf: {"tool": "antworte"}\n\n'
                                               'Karte:\nS1 f {x}\nZum Beispiel {"id": "S1"}.')
    assert prompt_hash() == hashlib.sha256(template.read_bytes()).hexdigest()

# Hand edits of the shipped template (dev pilot) that would drop the map from K1 to K4s or leak it into K0.
LINE_ERROR, PLACEHOLDER_ERROR = "Die Zeile ---KARTE---", "Der Platzhalter {karte}"

@pytest.mark.parametrize("edit, error", [
    pytest.param(lambda t: t.replace("---KARTE---", "--- KARTE ---"), LINE_ERROR, id="separator-spaced"),
    pytest.param(lambda t: t.replace("---KARTE---\n", "---KARTE--- \n"), LINE_ERROR, id="separator-trailing-space"),
    pytest.param(lambda t: t.replace("---KARTE---\n", "---KARTE---\n---KARTE---\n"), LINE_ERROR, id="separator-twice"),
    pytest.param(lambda t: t.replace("{karte}", "{Karte}"), PLACEHOLDER_ERROR, id="placeholder-misspelled"),
    pytest.param(lambda t: t.replace("{karte}", "{karte}\n{karte}"), PLACEHOLDER_ERROR, id="placeholder-twice"),
    pytest.param(lambda t: "{karte}\n" + t, PLACEHOLDER_ERROR, id="placeholder-in-general-part"),
])
@pytest.mark.parametrize("condition, map_text", [("K0", None), ("K4", "KARTE-XYZ")])
def test_a_broken_template_raises_before_the_run_starts(tmp_path, monkeypatch, edit, error, condition, map_text):
    shipped = (Path(agent.__file__).parent / "prompts" / "system.md").read_text(encoding="utf-8")
    broken, log = tmp_path / "system.md", tmp_path / "r.jsonl"
    broken.write_text(edit(shipped), encoding="utf-8")
    monkeypatch.setattr(agent, "_PROMPT_FILE", broken)
    with pytest.raises(ValueError, match=re.escape(error)):
        system_prompt(condition, map_text)
    with pytest.raises(ValueError, match=re.escape(error)):
        run_task(TASK, make_box(map_text is not None), map_text, FakeLLM([]), RunLogger(log), RunConfig(condition),
                 words)
    assert not log.exists()

def test_shipped_prompt_names_format_limits_and_the_map_steps():
    general, with_map = system_prompt("K0", None), system_prompt("K4", "KARTE-XYZ")
    for text in ("paket/modul.py::Klasse.methode", "paket/modul.py::funktion", "`antworte`", "`begruendung`",
                 f"höchstens {MAX_ANSWER_FUNCTIONS} Funktionen", f"höchstens {MAX_STEPS} Schritte"):
        assert text in general
    assert with_map.startswith(general + "\n\n") and "`station`" in with_map and "Du bist hier" in with_map
    assert "`station`" not in general and "{karte}" not in with_map and "---KARTE---" not in general + with_map
    template = Path(agent.__file__).parent / "prompts" / "system.md"
    assert prompt_hash() == hashlib.sha256(template.read_bytes()).hexdigest()


# After the dev pilot of 2026-12-15: at temperature 0 most runs without an answer repeated one call up to the limit.

from liniennetz.harness.agent import _LAST_STEP, _REPEAT


def _events(log, kind):
    return [e for e in (json.loads(line) for line in log.read_text().splitlines()) if e["kind"] == kind]


def test_the_last_step_asks_for_antworte_and_forces_it(tmp_path):
    llm = FakeLLM([reply_tool("suche", {"text": "a"}), reply_tool("suche", {"text": "b"}), reply_tool("antworte", ANSWER)])
    log = tmp_path / "r.jsonl"
    res = run_task(TASK, make_box(False), None, llm, RunLogger(log), RunConfig("K0", max_steps=3), words)
    assert (res.status, res.steps) == ("ok", 3)
    assert [call.get("tool_choice") for call in llm.calls] == [None, None, "antworte"]
    assert llm.calls[2]["messages"][-1] == {"role": "user", "content": _LAST_STEP}
    assert "höchstens 10 Funktionen" in _LAST_STEP and "Karte" not in _LAST_STEP and "Station" not in _LAST_STEP
    assert [e.get("tool_choice") for e in _events(log, "call")] == [None, None, "antworte"]
    assert [(e["step"], e["text"]) for e in _events(log, "hinweis")] == [(2, _LAST_STEP)]


def test_a_reply_that_repeats_the_calls_before_gets_a_note_with_the_steps_left(tmp_path):
    y = ToolCall("c2", "suche", '{"text": "y"}')
    replies = [reply_tool("suche", {"text": "x"}), reply_tool("suche", {"text": "x"}),   # 2 repeats 1
               reply_tool("suche", {"text": "y"}), LLMReply(None, (y, y), 100, 10),     # 4 repeats 3 (copies count once)
               LLMReply("Ich lese weiter.", (), 100, 10), LLMReply("Ich lese weiter.", (), 100, 10),  # text: no repeat
               reply_tool("antworte", ANSWER)]
    log = tmp_path / "r.jsonl"
    res = run_task(TASK, make_box(False), None, llm := FakeLLM(replies), RunLogger(log), RunConfig("K0", max_steps=8),
                   words)
    assert (res.status, res.steps) == ("ok", 7)
    notes = [(e["step"], e["text"]) for e in _events(log, "hinweis")]
    assert notes == [(2, _REPEAT.format(left=6)), (4, _REPEAT.format(left=4))]
    assert "noch 6 Schritte" in notes[0][1] and not notes[0][1].startswith("Fehler:")
    # the note follows the tool results of its step, the tool results stay as they are
    third = llm.calls[2]["messages"]
    assert third[-2]["role"] == "tool" and third[-1] == {"role": "user", "content": _REPEAT.format(left=6)}
    assert all("tool_choice" not in call for call in llm.calls)


def test_the_same_notes_in_every_condition(tmp_path):
    for condition, map_text in (("K0", None), ("K4", "KARTE")):
        llm = FakeLLM([reply_tool("suche", {"text": "x"})] * 4)
        log = tmp_path / f"{condition}.jsonl"
        res = run_task(TASK, make_box(map_text is not None), map_text, llm, RunLogger(log), RunConfig(condition, max_steps=4),
                       words)
        assert (res.status, res.steps) == ("no_answer", 4)  # a forced call that is no antworte changes nothing else
        assert [e["text"] for e in _events(log, "hinweis")] == [_REPEAT.format(left=2), _LAST_STEP]
