import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from liniennetz import cli
from liniennetz.config import REASONING_EFFORTS
from liniennetz.devtools import mock_server
from liniennetz.rig import ready
from tests.helpers import Server

ENGINE_LINES = """\
[strata] 2026-12-14 01:00:00 engine started: build/strata --serve --pack /p --suffix-draft 0
strata: deterministic mode ON (--deterministic / STRATA_DETERMINISTIC=1): every missed expert ...
strata verify: 10240 expert slots (100% VRAM resident: zero-doorbell graph)
strata serve: window warm-up: ms per width 1:3 2:3 4:4 8:5, total 40 ms
strata serve: 900 MiB of VRAM free with everything loaded
"""
SERVER_LINES = "[strata] drafting: DFlash2 alone (--draft dflash2, --draft-conf 0.35)\n"


@pytest.fixture
def strata():
    server = mock_server.start(flavor="strata")
    yield server
    mock_server.stop(server)


def url(server) -> str:
    return f"http://127.0.0.1:{server.server_port}"


def logs(tmp_path: Path, engine_before: str = "", engine_after: str = ENGINE_LINES,
         server_after: str = SERVER_LINES) -> dict:
    engine, srv = tmp_path / "engine.log", tmp_path / "server.log"
    engine.write_text(engine_before + engine_after, encoding="utf-8")
    srv.write_text(server_after, encoding="utf-8")
    return {"engine_log": engine, "engine_offset": len(engine_before.encode()), "server_log": srv, "server_offset": 0}


def failed(checks) -> list[str]:
    return [c.name for c in checks if c.level == ready.FAIL]


def test_ready_against_strata_mock_passes_and_records(strata, tmp_path):
    record = tmp_path / "record"
    code, checks = ready.run_checks(url(strata), timeout=0, record=record, **logs(tmp_path))
    assert code == 0, [(c.name, c.detail) for c in checks if c.level != ready.OK]
    assert all(c.level == ready.OK for c in checks)
    assert {p.name for p in record.iterdir()} == {"health.json", "props.json", "metrics-engine.json", "engine-argv.txt"}
    assert "--suffix-draft 0" in (record / "engine-argv.txt").read_text()


def test_wrong_family_fails(strata, tmp_path):
    strata.family = None
    code, checks = ready.run_checks(url(strata), timeout=0, **logs(tmp_path))
    assert code == 1 and failed(checks) == ["family"]


@pytest.mark.parametrize("field,value", [("lookup", 3), ("drafting", "mtp"), ("conversation_cache_mib", 8192),
                                         ("expert_slots", 9000)])
def test_engine_drift_fails(strata, tmp_path, field, value):
    strata.engine_overrides = {field: value}
    code, checks = ready.run_checks(url(strata), timeout=0, **logs(tmp_path))
    assert code == 1 and failed(checks) == [f"engine.{field}"]


def test_bad_line_counts_only_after_the_offset(strata, tmp_path):
    old = "strata generate: STRATA_GDN_SPLIT=1 holds 16 rows per window: --lookup-max-t 64 is clamped to 16\n"
    code, _ = ready.run_checks(url(strata), timeout=0, **logs(tmp_path, engine_before=old))
    assert code == 0
    code, checks = ready.run_checks(url(strata), timeout=0, **logs(tmp_path, engine_after=ENGINE_LINES + old))
    assert code == 1 and failed(checks) == ["engine-log: kein 'is clamped to'"]


def test_missing_start_line_is_a_warning(strata, tmp_path):
    code, checks = ready.run_checks(url(strata), timeout=0, **logs(tmp_path, server_after=""))
    assert code == 0
    assert [c.name for c in checks if c.level == ready.WARN] == ["server-log: [strata] drafting: DFlash2 alone"]


@pytest.mark.parametrize("line,level", [
    ("strata serve: 900 MiB of VRAM free with everything loaded", ready.OK),
    ("strata serve: 120 MiB of VRAM free with everything loaded", ready.FAIL),
    ("strata serve: WARNING: 300 MiB of VRAM free with everything loaded - this card", ready.FAIL),
    ("strata serve: 300 MiB of VRAM free with everything loaded - LOW: requests may stall", ready.FAIL),
    ("no such line", ready.WARN),
])
def test_vram_line(line, level):
    assert ready.check_vram_line(line + "\n").level == level


def test_unloaded_engine_exits_2(strata, tmp_path):
    strata.loaded = False
    code, checks = ready.run_checks(url(strata), timeout=0, **logs(tmp_path))
    assert code == 2 and checks[0].detail.endswith(  # rig-6: Strata answers 415 to a /load without a JSON body
        f"Strata: curl -s -X POST -H 'Content-Type: application/json' -d '{{}}' {url(strata)}/load")


class FixedClient:
    def __init__(self, content: str):
        self.content = content

    def chat(self, messages, tools=None, max_tokens=1024):
        assert tools is None and max_tokens == ready.CANARY_MAX_TOKENS
        return SimpleNamespace(content=self.content, finish_reason="length", completion_tokens=max_tokens)


def test_canary_reference_is_written_then_matched_then_mismatched(strata, tmp_path):
    ref = tmp_path / "canary.json"
    same = lambda server, effort: FixedClient("Python sucht zuerst den Namen.")  # noqa: E731
    code, checks = ready.run_checks(url(strata), timeout=0, canary=ref, write_canary=True,
                                    client_factory=same, **logs(tmp_path))
    assert code == 0 and ref.is_file()
    code, _ = ready.run_checks(url(strata), timeout=0, canary=ref, client_factory=same, **logs(tmp_path))
    assert code == 0
    other = lambda server, effort: FixedClient("Python sucht zuerst die Funktion.")  # noqa: E731
    code, checks = ready.run_checks(url(strata), timeout=0, canary=ref, client_factory=other, **logs(tmp_path))
    assert code == 1 and "weicht ab ab Zeichen 21" in checks[-1].detail


@pytest.mark.parametrize("status, code, detail", [
    (503, 2, "Server nicht bereit (HTTP 503)"),  # the client's ServerDown, as for an unreachable server
    (400, 1, "BadRequestError"),
    (500, 1, "InternalServerError"),
])
def test_a_canary_request_that_fails_is_a_failed_check(strata, tmp_path, status, code, detail):
    # No traceback: the canary request goes through the client of the runs to a server that answers with an error.
    failing = Server()
    failing._post = lambda path, body: (status, {"error": {"message": "kaputt", "type": "server_error"}})
    ref = tmp_path / "canary.json"
    try:
        got, checks = ready.run_checks(url(strata), timeout=0, canary=ref, write_canary=True,
                                       client_factory=lambda server, effort: ready.make_client(failing.url, effort),
                                       **logs(tmp_path))
    finally:
        failing.close()
    assert got == code and failed(checks) == ["kanarienvogel"] and detail in checks[-1].detail
    assert not ref.exists()


def test_main_names_a_missing_env_file_without_a_traceback(tmp_path, capsys):
    with pytest.raises(SystemExit) as exc:
        ready.main(["--env", str(tmp_path / "current-start.env"), "--timeout", "0"])
    err = capsys.readouterr().err
    assert exc.value.code == 2 and "--env" in err and "current-start.env" in err and "Traceback" not in err


def test_ready_offers_the_reasoning_efforts_of_the_cli():
    # One list for both: an effort the CLI offers must reach the canary too.
    def efforts(parser):
        [action] = [a for a in parser._actions if "--reasoning-effort" in a.option_strings]
        return tuple(action.choices)

    assert efforts(ready._parser()) == efforts(cli._parser()) == REASONING_EFFORTS


def test_the_canary_goes_through_the_client_of_the_runs(strata, tmp_path):
    # pipeline.make_client, as in `liniennetz run`: /v1, temperature 0, thinking off. The Strata mock answers a request
    # that leaves thinking on with an empty "length" reply, as Qwen4's template would.
    ref = tmp_path / "canary.json"
    code, _ = ready.run_checks(url(strata), timeout=0, canary=ref, write_canary=True, **logs(tmp_path))
    saved = json.loads(ref.read_text(encoding="utf-8"))
    assert code == 0 and saved["finish_reason"] == "stop" and saved["content"]
    [request] = [r for r in strata.requests if "chat/completions" in r["path"]]
    body = request["body"]
    assert request["path"] == "/v1/chat/completions" and "tools" not in body
    assert (body["temperature"], body["reasoning_effort"], body["max_tokens"]) == (0, "off", ready.CANARY_MAX_TOKENS)


def test_start_lines_count_from_the_last_engine_start(strata, tmp_path):
    # Strata restarts its engine inside a request or on POST /load, and the engine log keeps growing; the offset stays
    # at the start of server.py. Start lines must come from the last start, bad lines count from the offset on.
    restart = ENGINE_LINES.replace("window warm-up: ms per width", "window warm-up skipped")
    code, checks = ready.run_checks(url(strata), timeout=0, **logs(tmp_path, engine_after=ENGINE_LINES + restart))
    assert code == 0 and [c.name for c in checks if c.level == ready.WARN] == [
        "engine-log: window warm-up: ms per width"]
    without_vram = "".join(line + "\n" for line in ENGINE_LINES.splitlines() if "VRAM free" not in line)
    code, checks = ready.run_checks(url(strata), timeout=0, **logs(tmp_path, engine_after=ENGINE_LINES + without_vram))
    assert [c.name for c in checks if c.level == ready.WARN] == ["engine-log: freies VRAM"]
    clamped = "strata generate: --lookup-max-t 64 is clamped to 16\n"
    code, checks = ready.run_checks(url(strata), timeout=0,
                                    **logs(tmp_path, engine_after=ENGINE_LINES + clamped + ENGINE_LINES))
    assert code == 1 and failed(checks) == ["engine-log: kein 'is clamped to'"]
    # the bit-plane head is opt-in; switched on, the decoding would differ from the measured setup
    bitplane = "strata: exact bit-plane LM head enabled (Q6_K, +60.0 MiB VRAM; STRATA_VHEAD_BITPLANE=0 disables)\n"
    code, checks = ready.run_checks(url(strata), timeout=0, **logs(tmp_path, engine_after=ENGINE_LINES + bitplane))
    assert code == 1 and failed(checks) == ["engine-log: kein 'exact bit-plane LM head enabled'"]


def test_llama_server_gets_only_the_generic_checks(tmp_path):
    server = mock_server.start(flavor="llama")
    try:
        code, checks = ready.run_checks(url(server), timeout=0, record=tmp_path / "r")
    finally:
        mock_server.stop(server)
    assert code == 0 and [c.name for c in checks] == ["health"]
    assert (tmp_path / "r" / "metrics-engine.json").read_text().strip() == "{}"


def test_main_reads_the_env_file(strata, tmp_path, capsys):
    paths = logs(tmp_path)
    env = tmp_path / "current-start.env"
    env.write_text(f"ENGINE_LOG={paths['engine_log']}\nENGINE_OFFSET=0\nSERVER_LOG={paths['server_log']}\n"
                   f"SERVER_OFFSET=0\nPORT={strata.server_port}\n", encoding="utf-8")
    assert ready.main(["--env", str(env), "--timeout", "0", "--strict"]) == 0
    assert capsys.readouterr().out.strip().endswith("BEREIT")


def test_the_canary_reference_goes_into_the_record_so_that_the_freeze_hashes_it(strata, tmp_path):
    # Ruling 70: the record directory is what freeze --attach hashes.
    ref, record = tmp_path / "canary.json", tmp_path / "record"
    same = lambda server, effort: FixedClient("Python sucht zuerst den Namen.")  # noqa: E731
    code, _ = ready.run_checks(url(strata), timeout=0, canary=ref, write_canary=True, client_factory=same,
                               **logs(tmp_path))
    assert code == 0
    code, _ = ready.run_checks(url(strata), timeout=0, record=record, canary=ref, client_factory=same,
                               **logs(tmp_path))
    assert code == 0 and (record / "canary.json").read_text() == ref.read_text()
    code, _ = ready.run_checks(url(strata), timeout=0, record=tmp_path / "ohne", canary=tmp_path / "fehlt.json",
                               client_factory=same, **logs(tmp_path))
    assert code == 1 and not (tmp_path / "ohne" / "canary.json").exists()
