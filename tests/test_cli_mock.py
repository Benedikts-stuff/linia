"""The CLI end to end against the mock server (devtools.mock_server) in both flavors, on the fixture repo.

The commands that talk to the server: probe-tools, run (with its token counting), and the outages that night.sh
must recognise by exit code 2 and the line cli.SERVER_DOWN.
"""

import json
import urllib.request

import pytest

from liniennetz import cli
from liniennetz.cli import main
from liniennetz.config import CONDITIONS
from liniennetz.devtools import mock_server
from liniennetz.harness.llm import llama_token_counter
from liniennetz.harness.log import RunLogger
from liniennetz.maps.model import build_map
from liniennetz.pipeline import write_json
from tests.helpers import SCORES, words
from tests.test_pipeline import runnable


def start(flavor):
    server = mock_server.start(flavor=flavor)
    server.url = f"http://127.0.0.1:{server.server_port}"
    return server


@pytest.fixture(params=["llama", "strata"])
def mock(request):
    server = start(request.param)
    yield server
    mock_server.stop(server)


@pytest.fixture
def strata():
    server = start("strata")
    yield server
    mock_server.stop(server)


def post(server, path):
    request = urllib.request.Request(f"{server.url}{path}", data=b"{}", headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=5) as response:
        return json.load(response)


def with_maps(tmp_path, iid="dev-1"):
    """runnable's work dir and cache, plus a map of each kind for iid."""
    wd, cache = runnable(tmp_path, iid)
    g = wd.graph(iid)
    for kind in ("K1", "K3", "K4", "K4s"):
        m = build_map(kind, SCORES, g, words, budget=10_000)
        write_json(wd.map_file(kind, iid), {**m.to_json(), "tokens": 0})
    return wd, cache


def run(capsys, wd, cache, server, *args):
    code = main(["--work", str(wd.root), "--cache", str(cache), "--server", server.url, *args])
    out, err = capsys.readouterr()
    return code, out, err


def tool_calls(log):
    events = [json.loads(line) for line in log.read_text().splitlines()]
    return [call["name"] for event in events if event["kind"] == "call" for call in event["tool_calls"]]


def chats(server):
    return sum(request["path"] == "/v1/chat/completions" for request in server.requests)


@pytest.mark.parametrize("protocol", ["native", "text"])
def test_probe_tools_against_the_mock(mock, capsys, protocol):
    assert main(["--server", mock.url, "--tool-protocol", protocol, "probe-tools"]) == 0
    assert f"Gültige Werkzeugaufrufe ({protocol}): 20 von 20" in capsys.readouterr().out
    assert {request["path"] for request in mock.requests} == {"/v1/chat/completions"}


def test_the_token_counter_uses_tokenize_or_count_tokens(mock):
    count = llama_token_counter(mock.url)
    assert count("def f(x): return x") == 8 and count("") == 0  # the mock's tokens: words and punctuation
    expected = {"llama": "/tokenize", "strata": "/v1/messages/count_tokens"}[mock.flavor]
    assert count.endpoint == f"{mock.url}{expected}"


def test_run_and_report_on_a_dev_split_from_the_fixtures(mock, tmp_path, capsys):
    wd, cache = with_maps(tmp_path)
    code, out, _ = run(capsys, wd, cache, mock, "run", "--split", "dev", "--condition", "all")
    assert code == 0 and all(f"{condition}: 1 Läufe (ok 1)" in out for condition in CONDITIONS)
    logs = wd.runs("dev")
    assert tool_calls(logs / "K0" / "dev-1.jsonl") == ["suche", "springe", "suche", "antworte"]
    assert tool_calls(logs / "K4" / "dev-1.jsonl") == ["station", "springe", "suche", "antworte"]
    paths = [request["path"] for request in mock.requests]
    if mock.flavor == "strata":  # no /tokenize: the counter switches to count_tokens once and stays there
        assert paths.count("/tokenize") == 1 and "/v1/messages/count_tokens" in paths
    else:
        assert "/tokenize" in paths and "/v1/messages/count_tokens" not in paths
    code, out, _ = run(capsys, wd, cache, mock, "report", "--split", "dev")
    assert code == 0 and all(f"| {condition} | 1 |" in out for condition in CONDITIONS)


def during_a_task(monkeypatch, action):
    """Lets the mock run action(n) before it answers the n-th chat request (from 1); returns a function that ends
    this again."""
    answer, calls = mock_server.completion, []

    def completion(body, flavor="llama"):
        calls.append(body)
        action(len(calls))
        return answer(body, flavor)

    monkeypatch.setattr(mock_server, "completion", completion)
    return lambda: monkeypatch.setattr(mock_server, "completion", answer)


def test_an_engine_unloaded_during_a_task_ends_the_run_with_the_marker_line(strata, tmp_path, capsys, monkeypatch):
    wd, cache = runnable(tmp_path, "dev-1")
    log = wd.runs("dev") / "K0" / "dev-1.jsonl"
    done = during_a_task(monkeypatch, lambda n: n == 2 and post(strata, "/unload"))
    code, _, err = run(capsys, wd, cache, strata, "run", "--split", "dev", "--condition", "K0")
    marker, cause = err.splitlines()
    assert code == 2 and marker == cli.SERVER_DOWN and "HTTP 503" in cause
    assert not log.exists()  # the unfinished log is deleted, so the task starts afresh
    done()
    post(strata, "/load")
    code, out, _ = run(capsys, wd, cache, strata, "run", "--split", "dev", "--condition", "K0")
    assert code == 0 and "K0: 1 Läufe (ok 1)" in out and RunLogger.finished(log)


def test_a_task_during_which_the_engine_restarted_runs_again(strata, tmp_path, capsys, monkeypatch):
    # Strata restarts a dead engine inside the next request, which then succeeds; only engine.gen tells.
    wd, cache = runnable(tmp_path, "dev-1")
    log = wd.runs("dev") / "K0" / "dev-1.jsonl"

    def restart(n):
        if n == 2:
            strata.gen += 1

    done = during_a_task(monkeypatch, restart)
    code, _, err = run(capsys, wd, cache, strata, "run", "--split", "dev", "--condition", "K0")
    assert code == 2 and err.splitlines() == [cli.SERVER_DOWN, "Engine während der Aufgabe neu gestartet"]
    assert chats(strata) == 4 and not log.exists()  # the task ran to its end, but its log is gone
    done()
    code, out, _ = run(capsys, wd, cache, strata, "run", "--split", "dev", "--condition", "K0")
    assert code == 0 and "K0: 1 Läufe (ok 1)" in out and chats(strata) == 8 and RunLogger.finished(log)
