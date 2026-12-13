import pytest
from liniennetz.cli import main
from liniennetz.data.tasks import Task
from liniennetz.graph.build import build_graph
from liniennetz.harness.llm import FakeLLM, LLMReply, ServerDown
from liniennetz.labels.routes import label_task
from liniennetz.maps.model import build_map
from liniennetz.pipeline import TaskContext, agreement, preregistration_text, probe_tools, run_condition
from tests.helpers import FIX, FIXDIR, SCORES, reply_tool, words

ISSUE = (FIXDIR / "issues" / "discount.md").read_text()
FIXES = {"shop/pricing.py::apply_discount"}
FIXES_LIST = sorted(FIXES)

def context():
    g = build_graph(FIX)
    labels = label_task("t1", "o/shop", ISSUE, FIXES, g)
    return {"t1": TaskContext(root=FIX, graph=g, labels=labels,
                              maps={"K4": build_map("K4", SCORES, g, words, budget=10_000)})}

def test_run_condition_evaluates_and_resumes(tmp_path):
    task = Task("t1", "o/shop", "c", ISSUE, "")
    llm = FakeLLM([reply_tool("antworte", {"funktionen": ["apply_discount"], "begruendung": ["x"]})])
    recs = run_condition("K4", [task], context(), llm, tmp_path, words)
    assert (recs[0]["acc5"], recs[0]["status"], recs[0]["condition"]) == (True, "ok", "K4")
    assert recs[0]["answer"] == ["shop/pricing.py::apply_discount"]
    assert (tmp_path / "K4" / "t1.jsonl").exists()
    assert run_condition("K4", [task], context(), FakeLLM([]), tmp_path, words) == recs

def test_run_condition_aborts_on_server_down(tmp_path):
    task = Task("t1", "o/shop", "c", ISSUE, "")
    with pytest.raises(ServerDown):
        run_condition("K4", [task], context(), FakeLLM([ServerDown("weg")]), tmp_path, words)
    assert not (tmp_path / "K4" / "t1.jsonl").exists()

def test_probe_tools_counts_valid_calls():
    llm = FakeLLM([reply_tool("suche", {"text": "compute_total"}), LLMReply("kein Werkzeug", (), 1, 1)])
    assert probe_tools(llm, n=2) == (1, 2)

def test_agreement_compares_hits_and_top5():
    a = [{"instance_id": "1", "acc5": True, "answer": ["x"]}, {"instance_id": "2", "acc5": False, "answer": ["y"]}]
    b = [{"instance_id": "1", "acc5": True, "answer": ["x"]}, {"instance_id": "2", "acc5": True, "answer": ["z"]}]
    assert agreement(a, b) == 0.5

def test_preregistration_lists_keys_sorted_and_names_the_rule():
    text = preregistration_text({"test_sha256": "a" * 64, "git_commit": "abc", "prompt_sha256": "b" * 64})
    assert text.index("git_commit") < text.index("prompt_sha256") < text.index("test_sha256")
    assert "G0" in text and "7.5" in text

def test_cli_help_exits_cleanly():
    with pytest.raises(SystemExit) as exc:
        main(["--help"])
    assert exc.value.code == 0

# Beyond the plan's tests: the controller rulings for Task 14 (engine marker, round-robin order, /health, freeze
# hashes and entries, K3 time buckets, the run guard with frozen settings, report on a work directory), K1 from aider's
# own ranking (Rulings 23 and 32), check-edges and Jedi's cache directory (Rulings 25 and 35), and a smoke test of the
# runbook commands on a mirror of the fixture repo, with a stand-in for the server.

import hashlib
import json
import os
import shutil
import subprocess
import threading
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import jedi
from liniennetz import cli, pipeline
from liniennetz.data.tasks import save_tasks_jsonl
from liniennetz.graph.resolve import EdgeCheck
from liniennetz.harness import agent
from liniennetz.harness.agent import RunResult, prompt_hash
from liniennetz.harness.log import RunLogger
from liniennetz.maps import aider_map, oracle
from liniennetz.maps.aider_map import AiderRanking, RankedTag, pagerank_scores
from liniennetz.pipeline import (Workdir, build_k3_maps, check_health, evaluate_run, k1_scores, named_sha256,
                                 read_preregistration, round_robin, sha256_file, sha256_path, write_json)

PATCH = {name: (FIXDIR / "patches" / f"{name}.diff").read_text()
         for name in ("discount", "inside_body", "module_only", "new_function")}

def git(repo, *args, env=None):
    result = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=True,
                            env={**os.environ, **(env or {})})
    return result.stdout.strip()

def commit_all(repo, message, day=1):
    date = {"GIT_AUTHOR_DATE": f"2020-01-{day:02d}T00:00:00", "GIT_COMMITTER_DATE": f"2020-01-{day:02d}T00:00:00"}
    git(repo, "add", "-A")
    git(repo, "-c", "user.email=t@t", "-c", "user.name=t", "-c", "commit.gpgsign=false", "commit", "-qm", message,
        "--allow-empty", env=date)
    return git(repo, "rev-parse", "HEAD")

def make_mirror(tmp_path, *changes):
    """Cache with a bare mirror of o/shop: the minirepo, then one commit per dict {path: text or None to delete}.

    Returns the cache and the commits, oldest first, a day apart.
    """
    src = tmp_path / "src"
    shutil.copytree(FIX, src, ignore=shutil.ignore_patterns("__pycache__"))
    git(src, "init", "-q")
    commits = []
    for day, change in enumerate([{}, *changes], start=1):
        for path, text in change.items():
            (src / path).unlink() if text is None else (src / path).write_text(text)
        commits.append(commit_all(src, f"v{day}", day))
    cache = tmp_path / "cache"
    subprocess.run(["git", "clone", "-q", "--bare", str(src), str(cache / "mirrors" / "o__shop.git")],
                   capture_output=True, check=True)
    return cache, commits

def completion(name, arguments=None, content=None):
    calls = [] if name is None else [{"id": "call_1", "type": "function",
                                      "function": {"name": name, "arguments": json.dumps(arguments)}}]
    message = {"role": "assistant", "content": content, **({"tool_calls": calls} if calls else {})}
    return {"id": "c1", "object": "chat.completion", "created": 0, "model": "qwen4",
            "choices": [{"index": 0, "message": message, "finish_reason": "tool_calls" if calls else "stop"}],
            "usage": {"prompt_tokens": 50, "completion_tokens": 7, "total_tokens": 57}}

def offered_ids(prompt):
    """Function ids listed in a K3 selection prompt, in their order."""
    return [line.strip() for line in prompt.splitlines() if line.startswith("  ") and "::" in line]

class Server:
    """Stand-in for llama-server on a free port of 127.0.0.1.

    GET /health answers health and GET /props props; POST /tokenize counts one token per word. A chat request with
    only the tool suche gets a call of suche (or probe, a status and body), one with other tools a call of antworte
    with answer; without tools a K3 selection prompt gets the offered ids as JSON list, any other prompt one
    sentence. Other paths answer 404.
    """

    def __init__(self, health=(200, {"status": "ok"}), answer=("apply_discount",), probe=None):
        self.health, self.answer, self.probe, self.chats, self.bodies = health, list(answer), probe, 0, []
        self.props = {"build_info": "b5000-abc123", "model_path": "/m/qwen4.gguf"}
        stub = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                stub._send(self, *{"/health": stub.health, "/props": (200, stub.props)}.get(self.path, (404, {})))

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"null")
                stub._send(self, *stub._post(self.path, body))

            def log_message(self, *args):
                pass

        self._http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self._http.server_address[1]}"
        threading.Thread(target=self._http.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()

    def _post(self, path, body):
        if path == "/tokenize":
            return 200, {"tokens": body["content"].split()}
        if path != "/v1/chat/completions":
            return 404, {}
        self.chats += 1
        self.bodies.append(body)
        tools = [tool["function"]["name"] for tool in body.get("tools", [])]
        prompt = body["messages"][-1]["content"]
        if tools == ["suche"]:
            return self.probe or (200, completion("suche", {"text": "compute_total"}))
        if tools:
            return 200, completion("antworte", {"funktionen": self.answer, "begruendung": ["weil"] * len(self.answer)})
        if "JSON-Liste" in prompt:
            return 200, completion(None, content=json.dumps(offered_ids(prompt)))
        return 200, completion(None, content="Eine Datei des Shops.")

    @staticmethod
    def _send(handler, status, value):
        data = json.dumps(value).encode()
        handler.send_response(status)
        handler.send_header("Content-Type", "application/json")
        handler.send_header("Content-Length", str(len(data)))
        handler.end_headers()
        handler.wfile.write(data)

    def close(self):
        self._http.shutdown()
        self._http.server_close()

@pytest.fixture
def server():
    servers = []
    def start(**kwargs):
        servers.append(Server(**kwargs))
        return servers[-1]
    yield start
    for stub in servers:
        stub.close()

def closed_port_url():
    import socket
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return f"http://127.0.0.1:{s.getsockname()[1]}"

# --- pipeline ---

@pytest.mark.parametrize("markers, restarted", [(["a:1", "a:2"], True), (["a:1", "a:1"], False),
                                                ([None, "a:2"], False)])
def test_engine_restart_during_a_task_counts_as_server_down(tmp_path, markers, restarted):
    task = Task("t1", "o/shop", "c", ISSUE, "")
    values = iter(markers)
    llm = FakeLLM([reply_tool("antworte", {"funktionen": ["apply_discount"]})])
    log = tmp_path / "K4" / "t1.jsonl"
    if restarted:
        with pytest.raises(ServerDown, match="Engine während der Aufgabe neu gestartet"):
            run_condition("K4", [task], context(), llm, tmp_path, words, marker=lambda: next(values))
        assert not log.exists()
    else:
        recs = run_condition("K4", [task], context(), llm, tmp_path, words, marker=lambda: next(values))
        assert recs[0]["status"] == "ok" and RunLogger.finished(log)

def test_run_condition_restarts_unfinished_logs_and_keeps_the_order_with_workers(tmp_path):
    tasks = [Task(i, "o/shop", "c", ISSUE, "") for i in ("t1", "t2", "t3")]
    ctx = {task.instance_id: context()["t1"] for task in tasks}
    RunLogger(tmp_path / "K0" / "t2.jsonl").event("start", instance_id="t2", condition="K0")  # left by an abort
    llm = FakeLLM([reply_tool("antworte", {"funktionen": ["apply_discount"]})] * 3)
    recs = run_condition("K0", tasks, ctx, llm, tmp_path, words, workers=2)
    assert [r["instance_id"] for r in recs] == ["t1", "t2", "t3"] and {r["status"] for r in recs} == {"ok"}
    kinds = [json.loads(line)["kind"] for line in (tmp_path / "K0" / "t2.jsonl").read_text().splitlines()]
    assert kinds.count("start") == 1 and kinds[-1] == "result"
    assert run_condition("K0", tasks, ctx, FakeLLM([]), tmp_path, words, limit=2) == recs[:2]

def edit_prompt(tmp_path, monkeypatch):
    """Dev pilot: the system prompt changes (one more sentence in its general part)."""
    edited = tmp_path / "system.md"
    edited.write_text("Lies das Issue genau.\n" + agent._PROMPT_FILE.read_text(encoding="utf-8"), encoding="utf-8")
    monkeypatch.setattr(agent, "_PROMPT_FILE", edited)

def test_run_condition_runs_a_log_of_another_prompt_again(tmp_path, monkeypatch):
    task = Task("t1", "o/shop", "c", ISSUE, "")
    answer = reply_tool("antworte", {"funktionen": ["apply_discount"]})
    log = tmp_path / "K4" / "t1.jsonl"
    run_condition("K4", [task], context(), FakeLLM([answer]), tmp_path, words)
    old = pipeline.logged_prompt(log)
    edit_prompt(tmp_path, monkeypatch)
    llm = FakeLLM([answer])
    assert run_condition("K4", [task], context(), llm, tmp_path, words)[0]["status"] == "ok" and len(llm.calls) == 1
    assert pipeline.logged_prompt(log) == prompt_hash() != old
    assert run_condition("K4", [task], context(), FakeLLM([]), tmp_path, words)[0]["status"] == "ok"  # kept now

def test_run_condition_logs_the_code_version_and_the_map_hash(tmp_path, monkeypatch):
    # Ruling 35: a log names the liniennetz commit it was made with, also on dev where no freeze stamps it.
    monkeypatch.setattr(pipeline, "code_version", lambda: {"git_commit": "c0ffee", "git_dirty": True})
    task, ctx = Task("t1", "o/shop", "c", ISSUE, ""), context()
    run_condition("K4", [task], ctx, FakeLLM([reply_tool("antworte", {"funktionen": ["apply_discount"]})]), tmp_path,
                  words)
    start = json.loads((tmp_path / "K4" / "t1.jsonl").read_text().splitlines()[0])
    text = ctx["t1"].maps["K4"].to_text(ctx["t1"].graph)
    assert (start["git_commit"], start["git_dirty"]) == ("c0ffee", True)
    assert start["map_sha256"] == hashlib.sha256(text.encode()).hexdigest()

SETTINGS = {"tool_protocol": "native", "reasoning_effort": "off", "token_counter": "http://x/tokenize",
            "server_model_path": "/m/qwen4.gguf"}

def test_run_condition_logs_the_settings_of_the_run(tmp_path):
    # Ruling 71: the start event names how the run ran, also on dev where no freeze records it.
    task = Task("t1", "o/shop", "c", ISSUE, "")
    run_condition("K4", [task], context(), FakeLLM([reply_tool("antworte", {"funktionen": ["S4"]})]), tmp_path, words,
                  settings=SETTINGS)
    start = json.loads((tmp_path / "K4" / "t1.jsonl").read_text().splitlines()[0])
    assert {key: start[key] for key in SETTINGS} == SETTINGS

@pytest.mark.parametrize("change", [{"tool_protocol": "text"}, {"reasoning_effort": "high"},
                                    {"token_counter": "http://x/v1/messages/count_tokens"},
                                    {"server_model_path": "/m/other.gguf"}, "map"])
def test_run_condition_runs_a_log_of_another_map_or_setting_again_on_dev(tmp_path, change):
    # Ruling 71: like a log of another prompt; on the frozen splits (redo_changed False) a finished run stays.
    task = Task("t1", "o/shop", "c", ISSUE, "")
    answer = reply_tool("antworte", {"funktionen": ["apply_discount"]})
    run_condition("K4", [task], context(), FakeLLM([answer]), tmp_path, words, settings=SETTINGS)
    assert run_condition("K4", [task], context(), FakeLLM([]), tmp_path, words, settings=SETTINGS)[0]["acc5"]
    ctx, settings = context(), SETTINGS
    if change == "map":
        g = ctx["t1"].graph
        ctx["t1"].maps["K4"] = build_map("K4", {**SCORES, "shop/repo.py::save_order": 1.0}, g, words, budget=10_000)
    else:
        settings = {**SETTINGS, **change}
    kept = run_condition("K4", [task], ctx, FakeLLM([]), tmp_path, words, settings=settings, redo_changed=False)
    assert kept[0]["acc5"]
    llm = FakeLLM([answer])
    assert run_condition("K4", [task], ctx, llm, tmp_path, words, settings=settings)[0]["acc5"] and len(llm.calls) == 1
    start = json.loads((tmp_path / "K4" / "t1.jsonl").read_text().splitlines()[0])
    assert start["map_sha256"] == pipeline.map_sha256(ctx["t1"].maps["K4"], ctx["t1"].graph)
    assert {key: start[key] for key in settings} == settings

def test_run_condition_keeps_a_dev_log_while_the_model_path_is_unknown(tmp_path):
    # Ruling 71 records the model path "when known": an unknown path (None, e.g. after one failed GET /props) is no
    # change, neither in the current settings nor in the log; a log without the setting at all still differs.
    task = Task("t1", "o/shop", "c", ISSUE, "")
    answer = reply_tool("antworte", {"funktionen": ["apply_discount"]})
    log = tmp_path / "K4" / "t1.jsonl"
    unknown = {**SETTINGS, "server_model_path": None}
    run_condition("K4", [task], context(), FakeLLM([answer]), tmp_path, words, settings=SETTINGS)
    assert run_condition("K4", [task], context(), FakeLLM([]), tmp_path, words, settings=unknown)[0]["acc5"]
    assert pipeline.logged_start(log)["server_model_path"] == "/m/qwen4.gguf"
    log.unlink()
    run_condition("K4", [task], context(), FakeLLM([answer]), tmp_path, words, settings=unknown)
    assert run_condition("K4", [task], context(), FakeLLM([]), tmp_path, words, settings=SETTINGS)[0]["acc5"]
    assert pipeline.logged_start(log)["server_model_path"] is None
    lines = log.read_text().splitlines()
    start = json.loads(lines[0])
    del start["server_model_path"]  # a log from before Ruling 71
    log.write_text("\n".join([json.dumps(start), *lines[1:]]) + "\n")
    llm = FakeLLM([answer])
    assert run_condition("K4", [task], context(), llm, tmp_path, words, settings=SETTINGS)[0]["acc5"]
    assert len(llm.calls) == 1 and pipeline.logged_start(log)["server_model_path"] == "/m/qwen4.gguf"

def git_repo(path, files):
    """A git repo at path with files ({relative path: text}) committed; returns the commit."""
    path.mkdir()
    git(path, "init", "-q")
    write_files(path, files)
    return commit_all(path, "Code")

def write_files(root, files):
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)

CHECKOUT = {"src/pkg/code.py": "x = 1\n", "pyproject.toml": "[project]\n", "uv.lock": "version = 1\n",
            "docs/notiz.md": "offen\n"}

@pytest.mark.parametrize("change, dirty", [
    ({}, False),
    ({"docs/notiz.md": "erledigt\n", "docs/memo.md": "neu\n"}, False),  # notes, as the user's docs/superpowers/
    ({"src/pkg/code.py": "x = 2\n"}, True),
    ({"src/pkg/new.py": "y = 1\n"}, True),  # untracked files count
    ({"pyproject.toml": "[project]\nname = 'x'\n"}, True),
    ({"uv.lock": "version = 2\n"}, True),
])
def test_code_version_names_head_and_uncommitted_changes_to_the_code(tmp_path, change, dirty):
    # git_dirty looks only at the measurement code (src/, pyproject.toml, uv.lock), from wherever the code lies.
    commit = git_repo(tmp_path / "repo", CHECKOUT)
    write_files(tmp_path / "repo", change)
    assert pipeline.code_version(tmp_path / "repo" / "src" / "pkg") == {"git_commit": commit, "git_dirty": dirty}

def test_code_version_outside_a_git_checkout(tmp_path):
    assert pipeline.code_version(tmp_path) == {"git_commit": None, "git_dirty": None}

def test_code_version_is_read_once_per_process(tmp_path):
    # The code that runs is the code imported at the start, even if the checkout changes during a long run.
    commit = git_repo(tmp_path / "repo", {"code.py": "x = 1\n"})
    assert pipeline.code_version(tmp_path / "repo") == {"git_commit": commit, "git_dirty": False}
    (tmp_path / "repo" / "code.py").write_text("x = 2\n")
    commit_all(tmp_path / "repo", "Fix", day=2)
    assert pipeline.code_version(tmp_path / "repo") == {"git_commit": commit, "git_dirty": False}

def test_probe_tools_counts_a_failed_call_as_invalid():
    assert probe_tools(FakeLLM([RuntimeError("HTTP 500"), reply_tool("suche", {"text": "x"})]), n=2) == (1, 2)
    errors = []
    llm = FakeLLM([reply_tool("suche", {"text": "x"}), RuntimeError("HTTP 500"), RuntimeError("HTTP 400")])
    assert probe_tools(llm, n=3, errors=errors) == (1, 3)
    assert errors == ["RuntimeError: HTTP 500", "RuntimeError: HTTP 400"]
    with pytest.raises(ServerDown):
        probe_tools(FakeLLM([ServerDown("weg")]), n=2)

def test_evaluate_run_scores_only_ok_runs():
    ctx = context()["t1"]
    result = RunResult("t1", "K4", ("`apply_discount`", "nonsense", "shop/api.py::create_order"), "ok", 3, 100, 20, 1,
                       2.5)
    assert evaluate_run(result, ctx.labels, ctx.root, ctx.graph) == {
        "instance_id": "t1", "condition": "K4", "status": "ok",
        "answer": ["shop/pricing.py::apply_discount", "shop/api.py::create_order"],
        "acc1": True, "acc5": True, "acc10": True, "facc5": True, "tokens": 120, "steps": 3, "seconds": 2.5,
        "map_calls": 1}
    failed = evaluate_run(replace(result, status="budget"), ctx.labels, ctx.root, ctx.graph)
    assert [failed[key] for key in ("acc1", "acc5", "acc10", "facc5")] == [False] * 4

def test_evaluate_run_reads_a_bare_station_id_only_with_a_map():
    ctx = context()["t1"]
    result = RunResult("t1", "K4", ("S4",), "ok", 1, 10, 1, 1, 1.0)  # S4 apply_discount
    assert evaluate_run(result, ctx.labels, ctx.root, ctx.graph, ctx.maps["K4"])["answer"] == FIXES_LIST
    assert evaluate_run(result, ctx.labels, ctx.root, ctx.graph)["answer"] == []

def test_run_condition_reads_a_bare_station_id_through_the_map_of_its_condition(tmp_path):
    task = Task("t1", "o/shop", "c", ISSUE, "")
    for condition, answer in (("K4", FIXES_LIST), ("K0", [])):
        llm = FakeLLM([reply_tool("antworte", {"funktionen": ["S4"]})])
        assert run_condition(condition, [task], context(), llm, tmp_path, words)[0]["answer"] == answer

def test_round_robin_takes_the_repos_in_turns():
    ids = [("b-2", "o/b"), ("a-1", "o/a"), ("b-1", "o/b"), ("c-1", "o/c"), ("a-3", "o/a"), ("a-2", "o/a")]
    tasks = [Task(iid, repo, "c", "", "") for iid, repo in ids]
    assert [t.instance_id for t in round_robin(tasks)] == ["a-1", "b-1", "c-1", "a-2", "b-2", "a-3"]

@pytest.mark.parametrize("status, body, message", [
    (200, {"status": "ok"}, None),
    (200, {"family": "qwen4", "loaded": True}, None),
    (200, {"family": "qwen4", "loaded": False},  # rig-6: Strata answers 415 to a /load without a JSON body
     "Engine nicht geladen: `curl -s -X POST -H 'Content-Type: application/json' -d '{{}}' {url}/load`"),
    (503, {"error": "Loading model"}, "HTTP 503"),
])
def test_check_health(server, status, body, message):
    stub = server(health=(status, body))
    if message is None:
        check_health(stub.url)
    else:
        with pytest.raises(ServerDown) as caught:
            check_health(stub.url)
        assert message.format(url=stub.url) in str(caught.value)
    with pytest.raises(ServerDown):
        check_health(closed_port_url())

def test_sha256_path_hashes_a_directory_by_its_sorted_listing(tmp_path):
    (tmp_path / "pack" / "sub").mkdir(parents=True)
    (tmp_path / "pack" / "z.txt").write_text("z")
    (tmp_path / "pack" / "sub" / "a.txt").write_text("a")
    (tmp_path / "m.gguf").write_bytes(b"gguf")
    sha = lambda data: hashlib.sha256(data).hexdigest()
    listing = f"sub/a.txt  {sha(b'a')}\nz.txt  {sha(b'z')}\n".encode()
    assert sha256_path(tmp_path / "pack") == sha(listing) and sha256_path(tmp_path / "m.gguf") == sha(b"gguf")
    assert named_sha256([tmp_path / "pack", tmp_path / "m.gguf"]) == f"m.gguf={sha(b'gguf')}, pack={sha(listing)}"

def test_jsonl_appends_survive_a_line_cut_off_by_an_abort(tmp_path):
    path = tmp_path / "stats.jsonl"
    path.write_text('{"instance_id": "a"}\n{"instance_id": "b", "sec')  # the process died during an append
    pipeline.append_jsonl(path, {"instance_id": "c"})
    assert pipeline.read_jsonl(path) == [{"instance_id": "a"}, {"instance_id": "c"}]

def test_k1_scores_come_from_aiders_own_ranking(monkeypatch):
    # Ruling 23: one run of aider's ranking per task, in its order over the non-test functions; no budget steps.
    g = build_graph(FIX)
    tags = (RankedTag("tests/test_api.py", 3, "test_create_order"), RankedTag("shop/service.py", 5, "place"),
            RankedTag("shop/service.py", 4, "OrderService"), RankedTag("shop/pricing.py", 6, "compute_total"))
    roots = []
    monkeypatch.setattr(pipeline, "run_aider_ranking", lambda root: roots.append(root) or AiderRanking("0.86.2", tags))
    assert k1_scores(FIX, g) == (
        {"shop/service.py::OrderService.place": 1.0, "shop/pricing.py::compute_total": 0.5},
        {"source": "aider", "aider_version": "0.86.2", "ranking": "RepoMap.get_ranked_tags", "error": None})
    assert roots == [FIX]

def test_k1_falls_back_to_pagerank_when_aider_fails(monkeypatch):
    # Ruling 32: PageRank stands in for this task only, and the info says why.
    g = build_graph(FIX)
    def broken(root):
        raise RuntimeError("aider kaputt")
    monkeypatch.setattr(pipeline, "run_aider_ranking", broken)
    assert k1_scores(FIX, g) == (pagerank_scores(g), {"source": "pagerank", "aider_version": None,
                                                      "ranking": "pagerank_scores", "error": "aider kaputt"})
    def missing(root):
        raise FileNotFoundError("aider ist nicht installiert (nicht im PATH).")
    monkeypatch.setattr(pipeline, "run_aider_ranking", missing)
    assert k1_scores(FIX, g)[1]["error"] == "aider ist nicht installiert (nicht im PATH)."
    only_tests = AiderRanking("0.86.2", (RankedTag("tests/test_api.py", 3, "test_create_order"),))
    monkeypatch.setattr(pipeline, "run_aider_ranking", lambda root: only_tests)  # ran, but named no station
    assert k1_scores(FIX, g) == (pagerank_scores(g), {
        "source": "pagerank", "aider_version": "0.86.2", "ranking": "pagerank_scores",
        "error": "Aiders Rangfolge nennt keine Nicht-Test-Funktion des Straßennetzes."})

def test_a_k1_map_names_its_source_the_aider_version_and_the_ranking(tmp_path, monkeypatch, server):
    # Rulings 23 and 32: the saved map and its build record name them; map_tokens went with the budget steps.
    wd, cache = Workdir(tmp_path / "work"), tmp_path / "cache"
    tree = cache / "trees" / f"o__shop@{'c' * 12}"
    tree.mkdir(parents=True)
    (tree / ".liniennetz-ok").touch()  # checkout finds the tree without git
    write_json(wd.graph_file("t1"), build_graph(FIX).to_json())
    ranking = AiderRanking("0.86.2", (RankedTag("shop/pricing.py", 6, "compute_total"),
                                      RankedTag("shop/api.py", 3, "create_order")))
    monkeypatch.setattr(pipeline, "run_aider_ranking", lambda root: ranking)
    pipeline.build_map_file("K1", Task("t1", "o/shop", "c" * 40, ISSUE, ""), wd, cache, server().url)
    named = {"source": "aider", "aider_version": "0.86.2", "ranking": "RepoMap.get_ranked_tags"}
    saved = pipeline.read_json(wd.map_file("K1", "t1"))
    assert {key: saved.get(key) for key in named} == named and "map_tokens" not in saved
    assert [s["node_id"] for s in saved["stations"]] == ["shop/pricing.py::compute_total", "shop/api.py::create_order"]
    [record] = pipeline.read_jsonl(wd.build_file("K1"))
    assert {key: record.get(key) for key in named} == named and record["error"] is None and "map_tokens" not in record

class K3Model:
    """LLM for K3: one sentence per file summary; a selection gets all offered ids in their order."""

    def __init__(self):
        self.calls = 0

    def chat(self, messages, tools=None, max_tokens=1024):
        self.calls += 1
        prompt = messages[-1]["content"]
        text = json.dumps(offered_ids(prompt)) if "JSON-Liste" in prompt else "Eine Datei des Shops."
        return LLMReply(text, (), 10, 2)

def test_k3_picks_per_time_bucket_and_anew_when_stations_are_lost(tmp_path):
    billing = (FIX / "shop" / "billing.py").read_text().split("\ndef render_pdf")[0] + "\n"
    cache, commits = make_mirror(tmp_path, {"shop/billing.py": billing}, {}, {})  # render_pdf gone from day 2 on
    wd = Workdir(tmp_path / "work")
    tasks = [Task(f"t{day}", "o/shop", commit, ISSUE, "") for day, commit in enumerate(commits, start=1)]
    for task in tasks:
        tree = pipeline.checkout(pipeline.github_url(task.repo), task.base_commit, cache)
        write_json(wd.graph_file(task.instance_id), build_graph(tree).to_json())
    model = K3Model()
    assert build_k3_maps(tasks, wd, cache, model, words) == 4
    records = pipeline.read_jsonl(wd.build_file("K3"))
    # buckets by time: (day 1, day 2), day 3, day 4 with references days 1, 3, 4; summaries at the middle, day 2
    assert [(r["step"], r.get("commit")) for r in records if r["step"] != "map"] == [
        ("summaries", commits[1]), ("selection", commits[0]), ("selection", commits[2]), ("selection", commits[3])]
    maps = {r["instance_id"]: r for r in records if r["step"] == "map"}
    assert [maps[t]["reselected"] for t in ("t1", "t2", "t3", "t4")] == [False, True, False, False]
    assert maps["t2"]["survival"] == pytest.approx(6 / 7) and maps["t2"]["llm"]["files"] == 5
    stations = {t.instance_id: {s.node_id for s in wd.map("K3", t.instance_id).stations} for t in tasks}
    assert "shop/billing.py::render_pdf" in stations["t1"] and "shop/billing.py::render_pdf" not in stations["t2"]
    assert pipeline.read_json(wd.map_file("K3", "t1"))["tokens"] > 0
    calls = model.calls
    assert build_k3_maps(tasks, wd, cache, FakeLLM([]), words) == 0 and model.calls == calls
    (wd.map_file("K3", "t3")).unlink()
    assert build_k3_maps(tasks, wd, cache, FakeLLM([]), words) == 1  # summaries and picks come from their files

def test_k3_picks_anew_for_a_task_whose_bucket_selection_is_empty(tmp_path):
    # Ruling 28: an empty pick for the bucket used to give its tasks maps without stations, close to K0.
    cache, (commit,) = make_mirror(tmp_path)
    wd, task = Workdir(tmp_path / "work"), Task("t1", "o/shop", commit, ISSUE, "")
    tree = pipeline.checkout(pipeline.github_url(task.repo), commit, cache)
    write_json(wd.graph_file("t1"), build_graph(tree).to_json())
    summaries = [LLMReply("Eine Datei des Shops.", (), 10, 2)] * 5  # one per file with functions
    no_list = LLMReply("Am wichtigsten sind die Funktionen zum Bestellen.", (), 10, 2)  # also after the hint
    picks = LLMReply('["shop/api.py::create_order", "shop/pricing.py::apply_discount"]', (), 10, 2)
    llm = FakeLLM([*summaries, no_list, no_list, picks])
    assert build_k3_maps([task], wd, cache, llm, words) == 1 and len(llm.calls) == 8
    assert pipeline.read_json(wd.selection_file("o/shop", commit))["scores"] == {}  # the bucket's pick
    [record] = [r for r in pipeline.read_jsonl(wd.build_file("K3")) if r["step"] == "map"]
    assert (record["survival"], record["reselected"], record["stations"]) == (0.0, True, 2)
    assert [s.node_id for s in wd.map("K3", "t1").stations] == ["shop/api.py::create_order",
                                                                "shop/pricing.py::apply_discount"]

# --- CLI ---

def workdir_with_tasks(root, splits=("dev", "test", "reserve_a", "reserve_b")):
    wd = Workdir(root)
    root.mkdir(parents=True, exist_ok=True)
    for split in splits:
        save_tasks_jsonl([Task(f"{split}-1", "o/shop", "c" * 40, ISSUE, "")], wd.tasks_file(split))
    return wd

def test_maps_summary_counts_the_maps_without_stations(tmp_path, capsys):
    # Ruling 28: per kind the maps without stations (close to K0) and the smallest and mean number of stations.
    wd, g = workdir_with_tasks(tmp_path / "work", splits=("dev", "test", "reserve_a")), build_graph(FIX)
    full, empty = build_map("K1", SCORES, g, words, budget=10_000), build_map("K1", {}, g, words)
    for iid, m, tokens in (("dev-1", full, 120), ("test-1", empty, 9), ("reserve_a-1", full, 110)):
        write_json(wd.graph_file(iid), g.to_json())
        named = {"source": "aider", "aider_version": "0.86.2", "ranking": "RepoMap.get_ranked_tags"}
        write_json(wd.map_file("K1", iid), {**m.to_json(), "tokens": tokens, **named})
    assert main(["--work", str(wd.root), "maps", "--kind", "K1"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0] == "Karten K1: 0 gebaut, 3 schon vorhanden."
    assert out[1:5] == ["| Karte | Karten | ohne Stationen | Stationen (min) | Stationen (Mittel) | Tokens (max) |",
                        "| --- | ---: | ---: | ---: | ---: | ---: |",
                        "| K1 | 3 | 1 | 0 | 3.3 | 120 |",
                        "| K3 | 0 | 0 | – | – | – |"]

def test_maps_k1_refuses_another_aider_version_before_building_any_map(tmp_path, monkeypatch, capsys):
    # Ruling 43: another aider ranks differently, which per task would pass silently. The helper is asked once.
    wd = workdir_with_tasks(tmp_path / "work", splits=("dev", "test", "reserve_a"))
    for split in ("dev", "test", "reserve_a"):
        write_json(wd.graph_file(f"{split}-1"), build_graph(FIX).to_json())
    asked, run = [], subprocess.run

    def helper_of_another_aider(command, **kwargs):
        if command[0] != "/opt/aider/bin/python":
            return run(command, **kwargs)
        asked.append(command[3:])
        return subprocess.CompletedProcess(command, 0, '{"aider_version": "0.85.1"}\n', "")

    monkeypatch.setattr(aider_map, "_aider_python", lambda: "/opt/aider/bin/python")
    monkeypatch.setattr(aider_map.subprocess, "run", helper_of_another_aider)
    monkeypatch.setattr(cli, "_fetch_commits", lambda *args: pytest.fail("K1 began to build"))  # it would clone
    argv = ["--work", str(wd.root), "--cache", str(tmp_path / "cache"), "maps", "--kind", "K1"]
    assert main(argv) == 1
    err = capsys.readouterr().err
    assert "aider 0.85.1 statt 0.86.2" in err and asked == [["--version"]]
    assert not (wd.root / "maps").exists() and not (tmp_path / "cache").exists()

    def no_aider():
        raise FileNotFoundError("aider ist nicht installiert (nicht im PATH).")

    monkeypatch.setattr(aider_map, "_aider_python", no_aider)
    assert main(argv) == 1
    assert ("Aiders Version ist nicht lesbar: aider ist nicht installiert (nicht im PATH). K1 braucht aider 0.86.2"
            in capsys.readouterr().err)

def test_probe_tools_survives_server_errors_and_names_the_first(server, capsys):
    stub = server(probe=(500, {"error": {"message": "Failed to parse tool call", "type": "server_error"}}))
    assert main(["--server", stub.url, "probe-tools"]) == 0  # the real client: HTTP 500 is no ServerDown
    out = capsys.readouterr().out
    assert "0 von 20" in out and "Fehlgeschlagene Anfragen: 20 von 20" in out and "Failed to parse tool call" in out

def test_run_on_the_test_split_needs_a_preregistration(tmp_path, capsys):
    wd = workdir_with_tasks(tmp_path / "work")
    assert main(["--work", str(wd.root), "run", "--split", "test", "--condition", "K1"]) == 1
    assert "Vorregistrierung" in capsys.readouterr().err

def counter_down(stub):
    """The stub's token counter (/tokenize) answers 503 while /health and the chat still work."""
    serve = stub._post
    stub._post = lambda path, body: (503, {"error": "Loading model"}) if path == "/tokenize" else serve(path, body)

@pytest.mark.parametrize("outage, cause", [
    ("unreachable", "GET http://127.0.0.1:"),
    ("not loaded", "Engine nicht geladen: `curl -s -X POST -H 'Content-Type: application/json' -d '{}' "
                   "http://127.0.0.1:"),
    ("counter 503", "Server nicht bereit (HTTP 503) beim Zählen der Tokens"),  # Ruling 27
])
def test_every_server_outage_exits_2_with_the_marker_line(tmp_path, server, capsys, outage, cause):
    # The outage ends the run with exit code 2 before any task starts. rig/night.sh reloads the engine only after
    # exit code 2 with a line that starts "Serverausfall:" (Task 15); the mid-task outages are in test_cli_mock.py.
    wd = workdir_with_tasks(tmp_path / "work")
    g = build_graph(FIX)
    write_json(wd.graph_file("dev-1"), g.to_json())  # K0 needs no maps
    write_json(wd.labels_file("dev-1"), label_task("dev-1", "o/shop", ISSUE, FIXES, g).to_json())
    stub = server(health=(200, {"loaded": outage != "not loaded"}))
    if outage == "counter 503":
        counter_down(stub)
    url = closed_port_url() if outage == "unreachable" else stub.url
    assert main(["--work", str(wd.root), "--server", url, "run", "--split", "dev", "--condition", "K0"]) == 2
    marker, cause_line = capsys.readouterr().err.splitlines()
    assert marker == cli.SERVER_DOWN and marker.startswith("Serverausfall: ") and cause in cause_line

def test_a_usage_error_exits_2_without_the_marker_line(capsys):
    with pytest.raises(SystemExit) as exc:  # argparse exits with 2 as well, so night.sh must not take it for an outage
        main(["run", "--split", "nirgends", "--condition", "K0"])
    err = capsys.readouterr().err
    assert exc.value.code == 2 and "invalid choice" in err and "Serverausfall" not in err

HALF_RESOLVED = (
    "class Runner:\n"
    "    def run(self):\n"
    "        pass\n"
    "\n"
    "def confirmed():\n"
    "    return Runner().run()\n"   # Jedi finds the target
    "\n"
    "def unresolved(x):\n"
    "    return x.run()\n"          # Jedi finds no definition
)

def test_check_edges_prints_the_jedi_outcomes_and_a_verdict_per_repo(tmp_path, capsys):
    # Ruling 64: every dev repo is checked, not two of them.
    wd, cache = Workdir(tmp_path / "work"), tmp_path / "cache"
    tasks = [Task("dev-shop", "o/shop", "c" * 40, ISSUE, ""), Task("dev-half", "o/half", "c" * 40, ISSUE, ""),
             Task("dev-more", "o/more", "c" * 40, ISSUE, "")]
    wd.root.mkdir()
    save_tasks_jsonl(tasks, wd.tasks_file("dev"))
    shop, half, more = (cache / "trees" / f"{name}@{'c' * 12}" for name in ("o__shop", "o__half", "o__more"))
    for tree in (shop, more):
        shutil.copytree(FIX, tree, ignore=shutil.ignore_patterns("__pycache__"))
    half.mkdir(parents=True)
    (half / "m.py").write_text(HALF_RESOLVED)
    for task, tree in zip(tasks, (shop, half, more)):
        (tree / ".liniennetz-ok").touch()  # checkout finds the tree without git
        write_json(wd.graph_file(task.instance_id), build_graph(tree).to_json())
    assert main(["--work", str(wd.root), "--cache", str(cache), "check-edges"]) == 0
    shop_line = ("7 Kanten; Jedi bestätigt 1.00 (7 von 7), widerspricht 0.00 (0 von 7), unaufgelöst 0.00 (0 von 7); "
                 "Präzision unter aufgelösten Stellen 1.00 (7 von 7)")
    assert capsys.readouterr().out.splitlines() == [
        "o/half (dev-half): 2 Kanten; Jedi bestätigt 0.50 (1 von 2), widerspricht 0.00 (0 von 2), unaufgelöst 0.50 "
        "(1 von 2); Präzision unter aufgelösten Stellen 1.00 (1 von 1)",
        f"  {THIN}1 von mindestens 30 nötigen aufgelösten Stellen. {LARGER}{timing('dev-half')}",
        f"o/more (dev-more): {shop_line}",
        "  Namensgraph behalten: Jedi bestätigt 1.00 (7 von 7) ≥ 0.80.",
        f"o/shop (dev-shop): {shop_line}",
        "  Namensgraph behalten: Jedi bestätigt 1.00 (7 von 7) ≥ 0.80.",
        "Jedi-Präzision im Mittel: 0.83",
        "Gesamturteil: Namensgraph nicht behalten (2 von 3 Repos; nicht in o/half). Weiter nach dem Urteil oben.",
    ]
    assert any((cache / "jedi").rglob("*.pkl"))  # Ruling 35: Jedi's parso pickles lie below --cache
    assert main(["--work", str(wd.root), "--cache", str(cache), "check-edges", "--sample", "3"]) == 0
    assert [line.split(";")[0] for line in capsys.readouterr().out.splitlines() if "Kanten;" in line] == [
        "o/half (dev-half): 2 Kanten", "o/more (dev-more): 3 Kanten", "o/shop (dev-shop): 3 Kanten"]

THIN = "Zu wenig Belege: "
LARGER = "Größere Stichprobe ziehen (`liniennetz check-edges --sample N`) oder "

def timing(task):
    """The end of a verdict that asks for the timed Jedi build of task's checkout first (Ruling 58)."""
    return f"`python -m liniennetz.rig.checks time-jedi {task}` zuerst zeitlich messen, dann entscheiden."

TIMING = timing("t-1")

@pytest.mark.parametrize("check, keep, verdict", [
    (EdgeCheck(8, 2, 0), True, "Namensgraph behalten: Jedi bestätigt 0.80 (8 von 10) ≥ 0.80."),
    (EdgeCheck(52, 9, 39), True, "Namensgraph behalten: Präzision unter aufgelösten Stellen 0.85 (52 von 61) ≥ 0.80 "
                                 "(Jedi bestätigt 0.52, 52 von 100); beide Werte ins Memo."),
    (EdgeCheck(52, 20, 28), False, f"Präzision unter aufgelösten Stellen 0.72 (52 von 72) unter 0.80: {TIMING}"),
    # 0.7959 rounds to the target: the counts show that it lies below.
    (EdgeCheck(39, 10, 51), False, f"Präzision unter aufgelösten Stellen 0.80 (39 von 49) unter 0.80: {TIMING}"),
    # Ruling 41: fewer than 30 resolved edges cannot keep the name graph, however precise.
    (EdgeCheck(29, 0, 71), False, f"{THIN}29 von mindestens 30 nötigen aufgelösten Stellen. {LARGER}{TIMING}"),
    (EdgeCheck(1, 0, 99), False, f"{THIN}1 von mindestens 30 nötigen aufgelösten Stellen. {LARGER}{TIMING}"),
    (EdgeCheck(30, 0, 70), True, "Namensgraph behalten: Präzision unter aufgelösten Stellen 1.00 (30 von 30) ≥ 0.80 "
                                 "(Jedi bestätigt 0.30, 30 von 100); beide Werte ins Memo."),
    (EdgeCheck(0, 0, 3), False, f"{THIN}0 von mindestens 30 nötigen aufgelösten Stellen. {LARGER}{TIMING}"),
])
def test_check_edges_verdict_follows_rulings_25_and_41(check, keep, verdict):
    assert cli._edge_verdict(check, "t-1") == (keep, verdict)
    assert "0.80 unter 0.80" not in verdict

@pytest.mark.parametrize("kept, verdict", [
    ({"o/a": True, "o/b": True}, "Gesamturteil: Namensgraph behalten (2 von 2 Repos)."),
    ({"o/a": True, "o/b": False}, "Gesamturteil: Namensgraph nicht behalten (1 von 2 Repos; nicht in o/b). "
                                  "Weiter nach dem Urteil oben."),
    ({"o/a": False, "o/b": False}, "Gesamturteil: Namensgraph nicht behalten (0 von 2 Repos; nicht in o/a, o/b). "
                                   "Weiter nach den Urteilen oben."),
])
def test_check_edges_keeps_the_name_graph_only_if_every_repo_keeps_it(kept, verdict):
    # Ruling 41: one overall verdict ends the output, and runbook Step 4 decides by it.
    assert cli._overall_edge_verdict(kept) == verdict

def test_jedi_cache_goes_below_the_cache_dir(tmp_path):
    # Ruling 35: a Jedi rebuild leaves tens of GB of parso pickles; they belong below --cache, not in the user's cache.
    cli.use_jedi_cache(tmp_path / "cache")
    assert jedi.settings.cache_directory == str((tmp_path / "cache" / "jedi").resolve())

def record_jedi_cache(path):
    """Writes the Jedi cache directory of the process that runs it to path."""
    path.write_text(jedi.settings.cache_directory)

def test_pool_workers_keep_jedi_cache_below_the_cache_dir(tmp_path):
    # graphs --resolver jedi runs in a pool, and spawned workers start with Jedi's default directory.
    cache = tmp_path / "cache"
    cli._each(record_jedi_cache, [(tmp_path / "a.txt",), (tmp_path / "b.txt",)], 2, "jedi", cache)
    expected = str((cache / "jedi").resolve())
    assert (tmp_path / "a.txt").read_text() == (tmp_path / "b.txt").read_text() == expected

def runnable(tmp_path, iid):
    """Work dir and cache in which run can take iid under K0 (no maps): graph, labels and a checked-out tree."""
    wd = workdir_with_tasks(tmp_path / "work")
    g = build_graph(FIX)
    write_json(wd.graph_file(iid), g.to_json())
    write_json(wd.labels_file(iid), label_task(iid, "o/shop", ISSUE, FIXES, g).to_json())
    tree = tmp_path / "cache" / "trees" / f"o__shop@{'c' * 12}"
    shutil.copytree(FIX, tree, ignore=shutil.ignore_patterns("__pycache__"))
    (tree / ".liniennetz-ok").touch()  # checkout finds the tree without git
    return wd, tmp_path / "cache"

def test_run_on_dev_runs_logs_of_another_prompt_again_and_force_runs_all(tmp_path, monkeypatch, server, capsys):
    wd, cache = runnable(tmp_path, "dev-1")
    stub = server()
    common = ["--work", str(wd.root), "--cache", str(cache), "--server", stub.url]
    run, report = [*common, "run", "--split", "dev", "--condition", "K0"], [*common, "report", "--split", "dev"]
    assert main(run) == 0 and main(run) == 0 and stub.chats == 1  # the second start keeps the finished log
    edit_prompt(tmp_path, monkeypatch)  # runbook Step 8: the prompt changes
    capsys.readouterr()
    assert main(report) == 0
    out = capsys.readouterr().out
    assert "| K0 |" not in out and "- stale_logs: K0 1 (anderer Prompt" in out
    assert f"- prompt_sha256: {prompt_hash()}" in out
    assert main(run) == 0 and stub.chats == 2
    assert "1 fertige Läufe entstanden mit einem anderen Prompt" in capsys.readouterr().out
    assert pipeline.logged_prompt(wd.runs("dev") / "K0" / "dev-1.jsonl") == prompt_hash()
    assert main(report) == 0
    out = capsys.readouterr().out
    assert "| K0 | 1 |" in out and "stale_logs" not in out
    assert main([*run, "--force"]) == 0 and stub.chats == 3  # e.g. after a harness change, which the hash misses
    assert "--force: 1 Protokolle gelöscht" in capsys.readouterr().out

def test_a_bare_station_id_hits_through_the_map_the_run_saw(tmp_path, server, capsys):
    # Ruling 59: run and report resolve S<n> through the map of the run's condition; K0 has none. The report uses a
    # map only while its text is the one the run saw (map_sha256 of the start event).
    wd, cache = runnable(tmp_path, "dev-1")
    g = wd.graph("dev-1")
    write_json(wd.map_file("K4", "dev-1"), {**build_map("K4", SCORES, g, words, budget=10_000).to_json(), "tokens": 0})
    stub = server(answer=["S4"])  # S4 apply_discount, the fix
    common = ["--work", str(wd.root), "--cache", str(cache), "--server", stub.url]
    assert main([*common, "run", "--split", "dev", "--condition", "K0"]) == 0
    assert main([*common, "run", "--split", "dev", "--condition", "K4"]) == 0
    assert "K0: 1 Läufe (ok 1)" in capsys.readouterr().out
    assert main([*common, "report", "--split", "dev"]) == 0
    rows = capsys.readouterr().out
    assert "| K0 | 1 | 0.0 | 0.0 |" in rows and "| K4 | 1 | 100.0 | 100.0 |" in rows
    other = build_map("K4", {**SCORES, "shop/repo.py::save_order": 1.0}, g, words, budget=10_000)
    write_json(wd.map_file("K4", "dev-1"), {**other.to_json(), "tokens": 0})  # S4 is another station now
    assert main([*common, "report", "--split", "dev"]) == 0
    out = capsys.readouterr().out
    assert "| K4 | 1 | 0.0 | 0.0 |" in out
    # dev is not frozen: missing runs show in the basis but never make a verdict provisional (Ruling 67)
    assert "- Grundlage: auf 0 von 1 Aufgaben; ohne fertigen Lauf: K1 1, K3 1, K4 0" in out and "vorläufig" not in out

def test_run_on_dev_records_its_settings_and_runs_a_log_of_another_map_or_setting_again(tmp_path, server, capsys):
    wd, cache = runnable(tmp_path, "dev-1")
    g = wd.graph("dev-1")
    write_json(wd.map_file("K4", "dev-1"), {**build_map("K4", SCORES, g, words, budget=10_000).to_json(), "tokens": 0})
    stub = server()
    run = ["--work", str(wd.root), "--cache", str(cache), "--server", stub.url, "run", "--split", "dev",
           "--condition", "K4"]
    assert main(run) == 0 and main(run) == 0 and stub.chats == 1  # the second start keeps the finished log
    log = wd.runs("dev") / "K4" / "dev-1.jsonl"
    assert {key: pipeline.logged_start(log)[key] for key in SETTINGS} == {
        "tool_protocol": "native", "reasoning_effort": "off", "token_counter": f"{stub.url}/tokenize",
        "server_model_path": "/m/qwen4.gguf"}
    assert main([*run, "--reasoning-effort", "high"]) == 0 and stub.chats == 2
    assert pipeline.logged_start(log)["reasoning_effort"] == "high"
    other = build_map("K4", {**SCORES, "shop/repo.py::save_order": 1.0}, g, words, budget=10_000)
    write_json(wd.map_file("K4", "dev-1"), {**other.to_json(), "tokens": 0})  # e.g. after maps --force
    assert main([*run, "--reasoning-effort", "high"]) == 0 and stub.chats == 3
    assert pipeline.logged_start(log)["map_sha256"] == pipeline.map_sha256(other, g)
    stub.props = {}  # no /props data (or one failed request): the model path is unknown, which is no change
    assert main([*run, "--reasoning-effort", "high"]) == 0 and stub.chats == 3
    assert pipeline.logged_start(log)["server_model_path"] == "/m/qwen4.gguf"
    stub.props = {"model_path": "/m/other.gguf"}  # another model: the log is run again
    assert main([*run, "--reasoning-effort", "high"]) == 0 and stub.chats == 4
    assert pipeline.logged_start(log)["server_model_path"] == "/m/other.gguf"
    capsys.readouterr()

def test_each_condition_runs_with_its_own_map(tmp_path, server, capsys):
    # quality-1: the map is the only thing that differs between the conditions.
    wd, cache = runnable(tmp_path, "dev-1")
    g = wd.graph("dev-1")
    stations = {"K1": "shop/api.py::create_order", "K3": "shop/billing.py::build_lines",
                "K4": "shop/pricing.py::compute_total", "K4s": "shop/repo.py::save_order"}
    texts = {"K0": None}
    for kind, station in stations.items():
        m = build_map(kind, {station: 1.0}, g, words, budget=10_000)
        write_json(wd.map_file(kind, "dev-1"), {**m.to_json(), "tokens": 0})
        texts[kind] = hashlib.sha256(m.to_text(g).encode()).hexdigest()
    stub = server()
    assert main(["--work", str(wd.root), "--cache", str(cache), "--server", stub.url, "run", "--split", "dev",
                 "--condition", "all"]) == 0
    assert len(set(texts.values())) == 5
    assert {c: pipeline.logged_start(wd.runs("dev") / c / "dev-1.jsonl")["map_sha256"] for c in texts} == texts
    capsys.readouterr()

def freezable(tmp_path, monkeypatch, server):
    """A git repo as working directory with a work dir (ignored), files to hash and a stand-in server.

    Returns the repo, the work dir, the server, the repo's commit, the freeze command line and tmp_path.
    """
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q")
    (repo / ".gitignore").write_text("work/\ncache/\n")
    (repo / "code.py").write_text("x = 1\n")
    commit = commit_all(repo, "Code")
    monkeypatch.chdir(repo)
    wd = workdir_with_tasks(repo / "work")
    g = build_graph(FIX)
    write_json(wd.graph_file("test-1"), g.to_json())  # what a K0 run of test-1 needs
    write_json(wd.labels_file("test-1"), label_task("test-1", "o/shop", ISSUE, FIXES, g).to_json())
    tree = repo / "cache" / "trees" / f"o__shop@{'c' * 12}"
    shutil.copytree(FIX, tree)
    (tree / ".liniennetz-ok").touch()  # checkout finds the tree without git
    (tmp_path / "pack" / "tokenizer").mkdir(parents=True)
    (tmp_path / "pack" / "tokenizer" / "chat_template.jinja").write_text("{{ messages }}")
    (tmp_path / "trunk.gguf").write_bytes(b"GGUF")
    (tmp_path / "strata.json").write_text("{}")
    (tmp_path / "record").mkdir()
    (tmp_path / "record" / "health.json").write_text('{"loaded": true}')
    stub = server()
    args = ["--work", "work", "--server", stub.url, "freeze", "--gguf", str(tmp_path / "trunk.gguf"), "--gguf",
            str(tmp_path / "pack"), "--server-cmd", "rig/start-strata.sh", "--engine-config",
            str(tmp_path / "strata.json"), "--attach", str(tmp_path / "record")]
    return {"repo": repo, "wd": wd, "stub": stub, "commit": commit, "args": args, "tmp": tmp_path}

@pytest.fixture
def frozen(tmp_path, monkeypatch, server):
    """freezable, frozen by freeze."""
    setup = freezable(tmp_path, monkeypatch, server)
    assert main(setup["args"]) == 0
    return setup

def test_freeze_with_a_broken_template_fails_before_writing_anything(tmp_path, monkeypatch, server, capsys):
    # Ruling 35: a template broken in the dev pilot must stop the freeze, not the first test run.
    setup = freezable(tmp_path, monkeypatch, server)
    broken = tmp_path / "system.md"
    broken.write_text(agent._PROMPT_FILE.read_text(encoding="utf-8").replace("{karte}", "{Karte}"), encoding="utf-8")
    monkeypatch.setattr(agent, "_PROMPT_FILE", broken)
    assert main(setup["args"]) == 1
    err = capsys.readouterr().err
    assert err.startswith("Freeze verweigert: Prompt-Vorlage") and "Der Platzhalter {karte}" in err
    assert not setup["wd"].preregistration_file.exists()

def test_freeze_writes_the_preregistration(frozen):
    tmp, wd = frozen["tmp"], frozen["wd"]
    entries = read_preregistration(wd.preregistration_file)
    sha = lambda path: sha256_path(tmp / path)
    assert entries == {
        "git_commit": frozen["commit"], "prompt_sha256": prompt_hash(),
        "test_sha256": sha256_file(wd.tasks_file("test")), "reserve_a_sha256": sha256_file(wd.tasks_file("reserve_a")),
        "reserve_b_sha256": sha256_file(wd.tasks_file("reserve_b")),
        "model_sha256": f"pack={sha('pack')}, trunk.gguf={sha('trunk.gguf')}",
        "engine_config_sha256": sha("strata.json"), "attachments_sha256": f"record={sha('record')}",
        "server_version": "b5000-abc123", "server_model_path": "/m/qwen4.gguf", "server_cmd": "rig/start-strata.sh",
        "tool_protocol": "native", "reasoning_effort": "off", "token_counter": f"server {frozen['stub'].url}/tokenize",
        "primary": "all", "workers": "1", "swe_gym_revision": "bb94ed9e39bbeb96a7fcbfb533b80f25a7fd59cb",
        "engine_error_outages": "3",
        "ripgrep_version": subprocess.run(["rg", "--version"], capture_output=True, text=True).stdout.splitlines()[0],
        **{f"{split}_{part}_sha256": digest for split in ("test", "reserve_a", "reserve_b")
           for part, digest in pipeline.answer_key_sha256(wd, split).items()},
        "graph_resolver": "name"}
    assert "## Entscheidungsregel G0" in wd.preregistration_file.read_text()

def write_k4_map(wd, iid, scores=SCORES):
    g = wd.graph(iid)
    write_json(wd.map_file("K4", iid), {**build_map("K4", scores, g, words, budget=10_000).to_json(), "tokens": 0})

def test_freeze_hashes_the_maps_and_run_refuses_maps_changed_after_it(tmp_path, monkeypatch, server, capsys):
    # Ruling 40: maps are built once before the freeze. Rebuilt after it, they would change what test and the
    # reserves measure (aider's order varies between runs, K3 depends on the server), so run refuses them there.
    setup = freezable(tmp_path, monkeypatch, server)
    wd, url = setup["wd"], setup["stub"].url
    g = build_graph(FIX)
    write_json(wd.graph_file("dev-1"), g.to_json())
    write_json(wd.labels_file("dev-1"), label_task("dev-1", "o/shop", ISSUE, FIXES, g).to_json())
    for iid in ("dev-1", "test-1"):
        write_k4_map(wd, iid)
    assert main(setup["args"]) == 0
    entries = read_preregistration(wd.preregistration_file)
    listing = f"maps/K4/test-1.json  {sha256_file(wd.map_file('K4', 'test-1'))}\n"  # the path is part of the hash
    assert entries["test_maps_K4_sha256"] == hashlib.sha256(listing.encode()).hexdigest()
    assert [key for key in entries if "_maps_" in key] == ["test_maps_K4_sha256"]  # dev is not frozen
    run_test = ["--work", "work", "--server", url, "run", "--split", "test", "--condition", "K4"]
    assert main(run_test) == 0 and setup["stub"].chats == 1
    write_k4_map(wd, "test-1", {"shop/repo.py::save_order": 1.0})  # rebuilt after the freeze
    capsys.readouterr()
    assert main(run_test) == 1
    err = capsys.readouterr().err
    assert "Karten K4 von test" in err and "einmal vor dem Freeze" in err and entries["test_maps_K4_sha256"] in err
    write_json(wd.map_file("K1", "test-1"), json.loads(wd.map_file("K4", "test-1").read_text()) | {"kind": "K1"})
    assert main([*run_test[:-1], "K1"]) == 1  # built after the freeze: no frozen hash at all
    assert "keinen SHA-256 der Karten K1 von test" in capsys.readouterr().err
    write_k4_map(wd, "dev-1", {"shop/repo.py::save_order": 1.0})  # dev is tuned freely
    assert main(["--work", "work", "--server", url, "run", "--split", "dev", "--condition", "K4"]) == 0
    assert setup["stub"].chats == 2

def test_freeze_refuses_a_dirty_tree_and_does_not_overwrite(frozen, capsys):
    capsys.readouterr()
    assert main(frozen["args"]) == 1 and "--force" in capsys.readouterr().err
    (frozen["repo"] / "notiz.txt").write_text("offen")
    assert main([*frozen["args"], "--force"]) == 1 and "Uncommittete Änderungen" in capsys.readouterr().err

def edit_counter(frozen):
    path = frozen["wd"].preregistration_file
    path.write_text(path.read_text().replace("/tokenize", "/v1/messages/count_tokens"))

@pytest.mark.parametrize("change, options, code, message", [
    (None, [], 0, "K0: 1 Läufe (ok 1)"),  # nothing differs: the run starts
    (None, ["--tool-protocol", "text"], 1, "--tool-protocol text widerspricht dem eingefrorenen Wert native"),
    (None, ["--reasoning-effort", "high"], 1, "--reasoning-effort high widerspricht dem eingefrorenen Wert off"),
    (None, ["--workers", "2"], 1, "--workers 2 widerspricht dem eingefrorenen Wert 1"),
    (edit_counter, [], 1, "/v1/messages/count_tokens"),
    (lambda f: f["wd"].tasks_file("test").write_text(""), [], 1, "test.jsonl"),
    (lambda f: (f["repo"] / "notiz.txt").write_text("offen"), [], 1, "Uncommittete Änderungen"),
    (lambda f: ((f["repo"] / "code.py").write_text("x = 2\n"), commit_all(f["repo"], "Fix")), [], 1,
     "seit dem eingefrorenen Commit"),
])
def test_run_on_test_refuses_what_differs_from_the_freeze(frozen, capsys, change, options, code, message):
    if change is not None:
        change(frozen)
    capsys.readouterr()
    common, own = ([], options) if options[:1] == ["--workers"] else (options, [])
    argv = ["--work", "work", "--server", frozen["stub"].url, *common, "run", "--split", "test", "--condition", "K0",
            *own]
    assert main(argv) == code
    out, err = capsys.readouterr()
    assert message in (out if code == 0 else err)
    if change is edit_counter:
        assert f"{frozen['stub'].url}/tokenize" in err

def test_run_on_test_never_repeats_a_finished_run(frozen, capsys):
    argv = ["--work", "work", "--server", frozen["stub"].url, "run", "--split", "test", "--condition", "K0"]
    assert main(argv) == 0
    log = frozen["wd"].runs("test") / "K0" / "test-1.jsonl"
    other = log.read_text().replace(prompt_hash(), "0" * 64, 1)  # as if another prompt had made it
    log.write_text(other)
    capsys.readouterr()
    assert main(argv) == 1 and "1 fertige Läufe" in capsys.readouterr().err and log.read_text() == other
    assert main(["--work", "work", "report", "--split", "test"]) == 1 and "anderen Prompt" in capsys.readouterr().err
    assert main([*argv, "--force"]) == 1 and "--force gilt nur für dev" in capsys.readouterr().err
    assert log.read_text() == other and frozen["stub"].chats == 1

def test_run_on_test_refuses_the_logs_of_an_earlier_freeze(frozen, capsys):
    argv = ["--work", "work", "--server", frozen["stub"].url, "run", "--split", "test", "--condition", "K0"]
    assert main(argv) == 0
    (frozen["repo"] / "code.py").write_text("x = 2\n")  # a harness fix: the prompt stays the same
    commit_all(frozen["repo"], "Harness-Fix")
    assert main([*frozen["args"], "--force"]) == 0  # frozen anew (runbook Step 11)
    capsys.readouterr()
    assert main(argv) == 1
    err = capsys.readouterr().err
    assert "gehören nicht zur aktuellen Vorregistrierung" in err and "`mv work/runs/test work/runs/test-" in err
    assert main(["--work", "work", "report", "--split", "test"]) == 1
    runs = frozen["wd"].runs("test")
    runs.rename(runs.with_name("test-alt"))  # as the message says: all runs start over
    assert main(argv) == 0 and frozen["stub"].chats == 2

AFTER_FREEZE = ("Nach dem Freeze ändert sich im Repo nichts mehr: die Änderung zurücknehmen oder beiseitelegen "
                "(Runbook Abschnitt 8, Punkt 4), dann neu starten. Neu eingefroren wird nur nach einem Fehler im "
                "Harness, und ein neuer Freeze startet alle Läufe auf Test und den Reserven von vorn.")

@pytest.mark.parametrize("committed", [False, True])
def test_a_repo_change_after_the_freeze_is_undone_and_the_finished_runs_stay(frozen, capsys, committed):
    # Runbook sections 8 and 12: after the freeze nothing in the repo may change, docs/ included. run refuses such a
    # change, committed or not. Undone as the runbook says (reset --soft to the preregistration's commit, stash -u),
    # run goes on with the finished runs; a new freeze would start them all over.
    repo, wd = frozen["repo"], frozen["wd"]
    identity = ["-c", "user.email=t@t", "-c", "user.name=t", "-c", "commit.gpgsign=false"]
    git(repo, "add", "-f", str(wd.preregistration_file))  # committed as in the runbook; work/ is ignored here
    git(repo, *identity, "commit", "-qm", "Vorregistrierung Phase 0")
    argv = ["--work", "work", "--server", frozen["stub"].url, "run", "--split", "test", "--condition", "K0"]
    assert main(argv) == 0 and frozen["stub"].chats == 1
    memo = repo / "docs" / "g0-memo.md"
    memo.parent.mkdir()
    memo.write_text("Notiz")
    if committed:
        commit_all(repo, "Memo")
    capsys.readouterr()
    assert main(argv) == 1
    err = capsys.readouterr().err.strip()
    cause = (f"Dateien außerhalb von work haben sich seit dem eingefrorenen Commit {frozen['commit'][:12]} geändert."
             if committed else "Uncommittete Änderungen (1, etwa ?? docs/g0-memo.md).")
    # The refusal names the way back: "erst committen" or "neu einfrieren" would throw the finished runs away.
    assert err == f"Start verweigert: {cause} {AFTER_FREEZE}"
    git(repo, "reset", "-q", "--soft", git(repo, "log", "-n", "1", "--format=%H", "--", str(wd.preregistration_file)))
    git(repo, *identity, "stash", "push", "-q", "-u")
    assert git(repo, "status", "--short") == "" and not memo.exists()
    assert main(argv) == 0 and frozen["stub"].chats == 1  # the finished run counts, nothing runs again
    git(repo, "stash", "pop", "-q")  # after section 10
    assert memo.read_text() == "Notiz"

@pytest.mark.parametrize("refreeze", [False, True])
def test_a_preregistration_left_uncommitted_after_the_freeze_is_committed_not_set_aside(tmp_path, monkeypatch, server,
                                                                                       capsys, refreeze):
    # M-1: only the commit after freeze is missing (runbook section 8, item 3). Setting the preregistration aside
    # would undo the freeze, after a harness fix even silently, so run names the commit that freeze asks for.
    setup = freezable(tmp_path, monkeypatch, server)
    repo = setup["repo"]
    (repo / ".gitignore").write_text("work/*\n!work/preregistration.md\ncache/\n")  # as the repo ignores data/phase0
    commit_all(repo, "Arbeitsverzeichnis wie im Repo")
    argv = ["--work", "work", "--server", setup["stub"].url, "run", "--split", "test", "--condition", "K0"]
    assert main(setup["args"]) == 0
    if refreeze:  # runbook section 9: a harness fix, committed, then frozen anew
        commit_all(repo, "Vorregistrierung Phase 0")
        assert main(argv) == 0 and setup["stub"].chats == 1
        (repo / "code.py").write_text("x = 2\n")
        commit_all(repo, "Harness-Fix")
        assert main([*setup["args"], "--force"]) == 0
    capsys.readouterr()
    assert main(argv) == 1
    # Ruling 55: an unintended new freeze is taken back; the first freeze has no committed one to go back to.
    back = "; kein neuer Freeze gewollt: `git checkout -- work/preregistration.md`" if refreeze else ""
    assert capsys.readouterr().err.strip() == (
        "Start verweigert: Die Vorregistrierung work/preregistration.md ist nicht committet. Wie `liniennetz freeze` "
        f"sagt: `git add work/preregistration.md && git commit -m \"Vorregistrierung Phase 0\"`, dann "
        f"neu starten{back}.")
    commit_all(repo, "Vorregistrierung Phase 0")
    if refreeze:  # the test runs under the old freeze start over, as after every new freeze
        assert main(argv) == 1 and "gehören nicht zur aktuellen Vorregistrierung" in capsys.readouterr().err
        setup["wd"].runs("test").rename(setup["wd"].runs("test").with_name("test-alt"))
    assert main(argv) == 0 and setup["stub"].chats == 1 + refreeze

def test_an_unwanted_new_freeze_is_taken_back_as_run_says(tmp_path, monkeypatch, server, capsys):
    # Ruling 55: freeze --force by mistake; committed, it would start all finished runs over.
    setup = freezable(tmp_path, monkeypatch, server)
    repo = setup["repo"]
    (repo / ".gitignore").write_text("work/*\n!work/preregistration.md\ncache/\n")
    commit_all(repo, "Arbeitsverzeichnis wie im Repo")
    argv = ["--work", "work", "--server", setup["stub"].url, "run", "--split", "test", "--condition", "K0"]
    assert main(setup["args"]) == 0
    commit_all(repo, "Vorregistrierung Phase 0")
    assert main(argv) == 0 and setup["stub"].chats == 1
    assert main([*setup["args"], "--force", "--workers", "2"]) == 0
    capsys.readouterr()
    assert main(argv) == 1 and "kein neuer Freeze gewollt: `git checkout -- work/preregistration.md`" in (
        capsys.readouterr().err)
    git(repo, "checkout", "--", "work/preregistration.md")
    assert main(argv) == 0 and setup["stub"].chats == 1  # the finished run counts under the committed freeze

def stamp(wd, *splits):
    """Marks the logs of splits as made under the current preregistration, as run does."""
    for split in splits:
        wd.run_stamp_file(split).write_text(sha256_file(wd.preregistration_file))

def test_report_on_a_work_dir_with_finished_logs(tmp_path, monkeypatch, capsys):
    # The report's format on a frozen split; its guard (Ruling 66) is tested with a real freeze below.
    monkeypatch.setattr(cli, "_guard_report", lambda wd, split: read_preregistration(wd.preregistration_file))
    wd, cache = Workdir(tmp_path / "work"), tmp_path / "cache"
    g = build_graph(FIX)
    tasks = [Task(f"t{i}", "o/shop", "c" * 40, ISSUE, "") for i in range(1, 6)]
    wd.root.mkdir()
    save_tasks_jsonl(tasks[:4], wd.tasks_file("test"))
    save_tasks_jsonl(tasks[4:], wd.tasks_file("reserve_a"))
    tree = cache / "trees" / f"o__shop@{'c' * 12}"
    tree.mkdir(parents=True)
    (tree / ".liniennetz-ok").touch()  # checkout finds the tree without git
    hits = {"K1": {"t1", "t5"}, "K3": {"t1", "t2"}, "K4": {"t1", "t2", "t3", "t5"}}
    for task in tasks:
        iid = task.instance_id
        write_json(wd.graph_file(iid), g.to_json())
        labels = label_task(iid, task.repo, ISSUE, FIXES, g)
        write_json(wd.labels_file(iid), replace(labels, hard=iid != "t4").to_json())  # t4 is no hard task
        named = ({"source": "aider", "map_tokens": 3000} if iid == "t1"  # built before Ruling 23
                 else {"source": "pagerank", "aider_version": None, "ranking": "pagerank_scores"} if iid == "t4"
                 else {"source": "aider", "aider_version": "0.86.2", "ranking": "RepoMap.get_ranked_tags"})
        write_json(wd.map_file("K1", iid), {"kind": "K1", "stations": [], "lines": [], "tokens": 0, **named})
        for condition, ids in hits.items():
            split = "reserve_a" if iid == "t5" else "test"
            answer = ("apply_discount",) if iid in ids else ("save_order",)
            result = RunResult(iid, condition, answer, "ok", 2, 100, 10, 0, 1.0)
            logger = RunLogger(wd.runs(split) / condition / f"{iid}.jsonl")
            logger.event("start", instance_id=iid, condition=condition, prompt_sha256=prompt_hash())
            logger.event("result", **result.to_json())
    RunLogger(wd.runs("test") / "K0" / "t1.jsonl").event("start", instance_id="t1", condition="K0")  # unfinished
    wd.preregistration_file.write_text(preregistration_text({"git_commit": "abc", "primary": "all"}))
    stamp(wd, "test", "reserve_a")
    assert main(["--work", str(wd.root), "--cache", str(cache), "report", "--split", "test"]) == 0
    md = (wd.root / "report.md").read_text()
    assert capsys.readouterr().out == md
    assert "| K1 | 4 | 25.0 | 25.0 | 25.0 | 25.0 | 110 | 2.0 | 1.0 | 0.0 |" in md and "| K0 |" not in md
    assert "- K4 − K1: +50.00 Punkte (K4 3, K1 1 von 4 Aufgaben)" in md and "- Urteil: **" in md
    assert "- g0_basis: 4 gemeinsame Aufgaben von K1, K3 und K4" in md
    assert "- Grundlage: auf 4 von 4 Aufgaben; ohne fertigen Lauf: K1 0, K3 0, K4 0" in md and "vorläufig" not in md
    assert "- git_commit: abc" in md and "- k1_source: aider 3, pagerank 1" in md and "- splits: test" in md
    assert main(["--work", str(wd.root), "--cache", str(cache), "report", "--split", "test", "--with-reserve"]) == 0
    md = (wd.root / "report.md").read_text()
    assert "| K1 | 5 | 40.0 |" in md and "- splits: test+reserve_a" in md
    wd.preregistration_file.write_text(preregistration_text({"git_commit": "abc", "primary": "hard"}))
    stamp(wd, "test", "reserve_a")
    assert main(["--work", str(wd.root), "--cache", str(cache), "report", "--split", "test"]) == 0
    md = (wd.root / "report.md").read_text()
    # quality-3: primary hard decides on the hard tasks alone; on all four, K4 − K1 would be +50.00.
    assert "- g0_basis: 3 gemeinsame Aufgaben von K1, K3 und K4, nur schwere Fälle" in md
    assert "- K4 − K1: +66.67 Punkte (K4 3, K1 1 von 3 Aufgaben)" in md
    assert "- Grundlage: auf 3 von 3 Aufgaben (nur schwere Fälle); ohne fertigen Lauf: K1 0, K3 0, K4 0" in md
    # Ruling 67: on a frozen split a missing run leaves the verdict provisional and shows in the G0 block.
    (wd.runs("test") / "K3" / "t3.jsonl").unlink()
    assert main(["--work", str(wd.root), "--cache", str(cache), "report", "--split", "test"]) == 0
    md = (wd.root / "report.md").read_text()
    assert "- Grundlage: auf 2 von 3 Aufgaben (nur schwere Fälle); ohne fertigen Lauf: K1 0, K3 1, K4 0" in md
    assert "(vorläufig: nicht jede Aufgabe hat fertige Läufe von K1, K3 und K4)" in md

def gym_tasks(commit):
    kinds = [("d1", "discount"), ("d2", "discount"), ("s1", "inside_body"), ("s2", "inside_body"),
             ("m", "module_only"), ("n", "new_function")]
    return [Task(f"o__shop-{key}", "o/shop", commit, ISSUE, PATCH[patch]) for key, patch in kinds]

def test_runbook_commands_on_the_fixture_repo(tmp_path, monkeypatch, server, capsys):
    cache, (commit,) = make_mirror(tmp_path)
    monkeypatch.setattr(cli, "load_swe_gym", lambda: gym_tasks(commit))
    def no_aider(root):
        raise RuntimeError("aider fehlt")
    monkeypatch.setattr(pipeline, "run_aider_ranking", no_aider)  # in this process: --jobs 1 below
    monkeypatch.setattr(cli, "aider_version", lambda: "0.86.2")  # the check before K1 (Ruling 43) passes
    stub, wd = server(), Workdir(tmp_path / "work")

    def run(*args):
        code = main(["--work", str(wd.root), "--cache", str(cache), "--server", stub.url, "--jobs", "1", *args])
        return code, capsys.readouterr().out

    code, out = run("select", "--repos", "o/shop", "--sizes", "dev=2,test=2,reserve_a=0,reserve_b=0")
    assert code == 0 and "keine Fix-Funktion: 2" in out and "| o/shop | 2 | 2 | 0 | 0 |" in out
    assert [len(wd.tasks(s)) for s in ("dev", "test", "reserve_a", "reserve_b", "excluded")] == [2, 2, 0, 0, 2]
    assert sorted(len(fixes) for fixes in wd.fixes().values()) == [0, 0, 1, 1, 1, 1]
    assert run("select")[1].startswith("Aufteilung liegt schon vor")
    code, out = run("graphs", "--jobs", "2")
    assert code == 0 and "100.0 % (4 von 4)" in out and len(pipeline.read_jsonl(wd.graph_stats_file)) == 4
    code, out = run("graphs", "--resolver", "jedi")  # runbook: below 0.80 Jedi precision, rebuild with Jedi
    assert code == 0 and "Straßennetze: 4 gebaut" in out and "--force" in out
    assert {s["resolver"] for s in pipeline.read_jsonl(wd.graph_stats_file)[4:]} == {"jedi"}
    assert "Straßennetze: 0 gebaut, 4 schon vorhanden." in run("graphs")[1]
    code, out = run("labels")
    assert code == 0 and "| o/shop | 4 | 2 | 50.0 |" in out  # save_order lies 2 calls from create_order
    code, out = run("labels", "--sample", "1")
    assert code == 0 and "Fix-Funktionen:" in out and "Patch:" in out
    for kind in ("K1", "K4", "K4s", "K3"):
        assert run("maps", "--kind", kind)[0] == 0
    code, out = run("maps", "--kind", "K4")
    assert "Karten K4: 0 gebaut, 4 schon vorhanden." in out and "K1-Quelle: pagerank 4" in out
    code, out = run("coverage")
    assert code == 0 and pipeline.read_json(wd.root / "coverage.json")["summary"]["K4"]["tasks"] == 4
    assert run("coverage")[1].startswith("Abdeckung liegt schon vor")
    code, out = run("probe-tools")
    assert code == 0 and "20 von 20" in out and "Tokens pro Sekunde" in out
    code, out = run("run", "--split", "dev", "--condition", "all")
    assert code == 0 and len(list(wd.runs("dev").glob("*/*.jsonl"))) == 2 * 5
    code, out = run("report", "--split", "dev")
    assert code == 0 and "| K4 | 2 |" in out and "| K0 | 2 |" in out and "- k1_source: pagerank 2" in out
    code, out = run("check-determinism", "--n", "2")
    assert code == 0 and "Übereinstimmung von K0 auf 2 Dev-Aufgaben: 1.00" in out

def fixture_run(tmp_path, monkeypatch, stub, capsys):
    """run(*args): exit code, stdout and stderr of the CLI with stub as the server, on a mirror of the fixture repo
    after select (2 dev and 2 test tasks), graphs and labels; K1 from PageRank, as aider is left out."""
    cache, (commit,) = make_mirror(tmp_path)
    monkeypatch.setattr(cli, "load_swe_gym", lambda: gym_tasks(commit))
    def no_aider(root):
        raise RuntimeError("aider fehlt")
    monkeypatch.setattr(pipeline, "run_aider_ranking", no_aider)
    monkeypatch.setattr(cli, "aider_version", lambda: "0.86.2")

    def run(*args):
        code = main(["--work", str(tmp_path / "work"), "--cache", str(cache), "--server", stub.url, "--jobs", "1",
                     *args])
        out, err = capsys.readouterr()
        return code, out, err

    for step in (("select", "--repos", "o/shop", "--sizes", "dev=2,test=2,reserve_a=0,reserve_b=0"), ("graphs",),
                 ("labels",)):
        assert run(*step)[0] == 0
    return run

@pytest.mark.parametrize("kind, deleted", [
    ("K1", "4 Karten K1 gelöscht"),
    ("K3", "4 Karten K3 samt Zusammenfassungen und Auswahlen gelöscht"),
    ("K4", "4 Karten K4 gelöscht"),
])
def test_maps_force_stopped_by_an_outage_goes_on_without_force(tmp_path, monkeypatch, server, capsys, kind, deleted):
    # Rauchtest: an outage stopped `maps --force` with "ein neuer Start setzt fort", but the new start without --force
    # found the old maps and kept them all. --force deletes them first now, as run --force does with its logs.
    stub = server()
    run = fixture_run(tmp_path, monkeypatch, stub, capsys)
    assert run("maps", "--kind", "K4")[0] == 0 and run("maps", "--kind", kind)[0] == 0
    serve = stub._post
    stub._post = lambda path, body: (503, {"error": "Loading model"})  # the server is down
    parts = Workdir(tmp_path / "work").summary_parts_file("o/shop")
    parts.parent.mkdir(parents=True, exist_ok=True)
    parts.write_text('{"commit": "c", "path": "shop/api.py", "summary": "alt"}\n')  # of an earlier stopped build
    code, announced, err = run("maps", "--kind", kind, "--force")
    assert code == 2 and err.startswith(cli.SERVER_DOWN)
    assert parts.exists() == (kind != "K3")
    stub._post, chats = serve, stub.chats
    code, out, err = run("maps", "--kind", kind)
    assert code == 0 and out.startswith(f"Karten {kind}: 4 gebaut, 0 schon vorhanden.")
    assert announced.startswith(f"--force: {deleted}")
    assert (stub.chats > chats) == (kind == "K3")  # K3 sums up and picks anew, not from the old answers
    if kind == "K3":  # Ruling 58: a line per summed-up file and per map
        assert "K3 o/shop: Datei 5/5 zusammengefasst" in err and "maps K3: 4/4" in err

def test_maps_k1_force_deletes_no_map_before_the_aider_check(tmp_path, monkeypatch, server, capsys):
    # Ruling 43: a refused K1 build leaves the maps there are.
    run = fixture_run(tmp_path, monkeypatch, server(), capsys)
    assert run("maps", "--kind", "K1")[0] == 0
    monkeypatch.setattr(cli, "aider_version", lambda: "0.85.1")
    code, out, err = run("maps", "--kind", "K1", "--force")
    assert code == 1 and out == "" and "aider 0.85.1 statt 0.86.2" in err
    assert len(list((tmp_path / "work" / "maps" / "K1").glob("*.json"))) == 4

def test_coverage_gives_the_share_of_tasks_and_of_fix_functions(tmp_path, server, capsys):
    # Ruling 34: the share of tasks whose fix functions are all covered stays first; the share of fix functions follows.
    cache, (commit,) = make_mirror(tmp_path)
    wd, task, g = Workdir(tmp_path / "work"), Task("dev-1", "o/shop", commit, ISSUE, ""), build_graph(FIX)
    wd.root.mkdir()
    for split in ("dev", "test", "reserve_a"):
        save_tasks_jsonl([task] if split == "dev" else [], wd.tasks_file(split))
    save_tasks_jsonl([task], wd.pool_file)
    fixes = {"shop/service.py::OrderService.place", "shop/pricing.py::apply_discount"}  # 1 and 3 edges away
    write_json(wd.graph_file("dev-1"), g.to_json())
    write_json(wd.labels_file("dev-1"), label_task("dev-1", "o/shop", ISSUE, fixes, g).to_json())
    pipeline.write_jsonl(wd.pool_labels_file("dev-1"), [])
    write_json(wd.map_file("K4", "dev-1"), build_map("K4", {"shop/api.py::create_order": 1.0}, g, words).to_json())
    argv = ["--work", str(wd.root), "--cache", str(cache), "--server", server().url, "coverage"]
    assert main(argv) == 0
    saved = pipeline.read_json(wd.root / "coverage.json")
    assert saved["summary"]["K4"] == {"tasks": 1, "covered": 0, "share": 0.0, "fixes": 2, "covered_fixes": 1,
                                      "fix_share": 0.5}
    assert saved["summary"]["K1"] == {"tasks": 0, "covered": 0, "share": None, "fixes": 0, "covered_fixes": 0,
                                      "fix_share": None}
    assert saved["tasks"]["dev-1"]["K4"] == {"covered": False, "fixes": 2, "covered_fixes": 1}
    out = capsys.readouterr().out
    assert "| K4 | 1 | 0 | 0.0 | 2 | 1 | 50.0 |" in out and "| K1 | 0 | 0 | – | 0 | 0 | – |" in out
    # A summary saved before Ruling 34 still prints, without the share of fix functions.
    write_json(wd.root / "coverage.json", {"summary": {"K4": {"tasks": 4, "covered": 3, "share": 0.75}}, "tasks": {}})
    assert main(argv) == 0
    out = capsys.readouterr().out
    assert out.startswith("Abdeckung liegt schon vor") and "| K4 | 4 | 3 | 75.0 | – | – | – |" in out

def test_coverage_of_a_task_searches_the_ball_of_each_fix_function_once(tmp_path, monkeypatch):
    # A ball depends only on the graph and the fix function, not on the map: one search per fix function and task.
    wd, task, g = Workdir(tmp_path / "work"), Task("dev-1", "o/shop", "c" * 40, ISSUE, ""), build_graph(FIX)
    fixes = {"shop/service.py::OrderService.place", "shop/pricing.py::apply_discount"}
    write_json(wd.graph_file("dev-1"), g.to_json())
    write_json(wd.labels_file("dev-1"), label_task("dev-1", "o/shop", ISSUE, fixes, g).to_json())
    pipeline.write_jsonl(wd.pool_labels_file("dev-1"), [])
    for kind, station in (("K1", "shop/api.py::create_order"), ("K4", "shop/pricing.py::compute_total")):
        write_json(wd.map_file(kind, "dev-1"), build_map(kind, {station: 1.0}, g, words).to_json())
    searched, ball = [], oracle._ball
    monkeypatch.setattr(oracle, "_ball", lambda graph, fix, radius: searched.append(fix) or ball(graph, fix, radius))
    rows = pipeline.coverage_of_task(task, wd, words, earlier=set())
    assert sorted(searched) == sorted(fixes)
    assert {kind: row["covered_fixes"] for kind, row in rows.items()} == {"K1": 1, "K4": 2, "K4-Vergangenheit": 0}

def test_graphs_count_the_jedi_errors_in_the_stats_and_the_summary(tmp_path, monkeypatch, server, capsys):
    # Ruling 62: a call site at which Jedi raises stays unresolved; the count goes into stats.jsonl and the summary.
    from tests.test_graph_build import failing_goto
    run = fixture_run(tmp_path, monkeypatch, server(), capsys)
    wd = Workdir(tmp_path / "work")
    assert "Jedi-Fehler" not in run("graphs")[1]
    failing_goto(monkeypatch, lambda name, line: name == "billing.py")  # 4 call sites
    code, out, _ = run("graphs", "--resolver", "jedi")
    assert code == 0 and "Jedi-Fehler an Aufrufstellen (als unaufgelöst gezählt): 16 in 4 von 4 Straßennetzen" in out
    stats = pipeline.read_jsonl(wd.graph_stats_file)
    assert [(s["resolver"], s["jedi_errors"]) for s in stats] == [("name", 0)] * 4 + [("jedi", 4)] * 4

def test_graphs_keep_the_resolver_of_the_existing_graphs_and_refuse_a_mix(tmp_path, monkeypatch, server, capsys):
    # Ruling 65: a resumed Jedi rebuild without --resolver goes on with Jedi; graphs of two resolvers are refused.
    run = fixture_run(tmp_path, monkeypatch, server(), capsys)
    wd = Workdir(tmp_path / "work")
    iids = [task.instance_id for split in ("dev", "test") for task in wd.tasks(split)]
    assert {pipeline.graph_resolver(wd.graph_file(iid)) for iid in iids} == {"name"}
    assert run("graphs", "--resolver", "jedi")[0] == 0
    wd.graph_file(iids[0]).unlink()  # the rebuild stopped before this graph
    code, out, _ = run("graphs")
    assert code == 0 and out.startswith("Straßennetze: 1 gebaut, 3 schon vorhanden.")
    assert {pipeline.graph_resolver(wd.graph_file(iid)) for iid in iids} == {"jedi"}
    assert wd.graph(iids[0]).resolver == "jedi"
    # Stopped between its stats record and its graph file: the file, not the stats, says how it was built.
    write_json(wd.graph_file(iids[1]), replace(wd.graph(iids[1]), resolver="name").to_json())
    code, _, err = run("graphs")
    assert code == 1 and err.strip() == (
        "Die Straßennetze stammen von verschiedenen Resolvern (jedi 3, name 1). Mit `liniennetz graphs --resolver "
        "jedi` oder `--resolver name` alle mit einem Resolver bauen, danach `liniennetz labels` und die Karten mit "
        "--force.")
    code, out, _ = run("graphs", "--resolver", "jedi")
    assert code == 0 and out.startswith("Straßennetze: 1 gebaut, 3 schon vorhanden.")

def test_labels_force_deletes_first_and_labels_rebuild_what_is_stale(tmp_path, monkeypatch, server, capsys):
    # Ruling 63: an aborted labels --force left a silent mix of new and old labels, and labels kept labels by file
    # existence alone, so a new answer key (fixes.jsonl after select --force) or a rebuilt graph went unnoticed.
    run = fixture_run(tmp_path, monkeypatch, server(), capsys)
    wd = Workdir(tmp_path / "work")
    iids = [task.instance_id for split in ("dev", "test") for task in wd.tasks(split)]
    saved = pipeline.read_json(wd.labels_file(iids[0]))
    assert saved["graph_sha256"] == sha256_file(wd.graph_file(iids[0])) and len(saved["fixes_sha256"]) == 64
    label, built = pipeline.label_target, []
    def stops_after_two(task, *args):
        if len(built) == 2:
            raise KeyboardInterrupt  # Ctrl+C, an OOM kill of a pool worker or a reboot
        built.append(task.instance_id)
        label(task, *args)
    monkeypatch.setattr(cli, "label_target", stops_after_two)
    with pytest.raises(KeyboardInterrupt):
        run("labels", "--force")
    assert "--force: 4 Labels samt Pool-Labels gelöscht" in capsys.readouterr().out
    assert sorted(iid for iid in iids if wd.labels_file(iid).exists()) == sorted(built)
    assert not any(wd.pool_labels_file(iid).exists() for iid in iids if iid not in built)
    monkeypatch.setattr(cli, "label_target", label)
    assert run("labels")[1].startswith("Labels: 2 gebaut, 2 schon vorhanden.")
    # A sharpened gold rule: select --force writes new fix functions, which labels takes over without --force. The
    # task is in the pool of every task of its repo, so their pool labels, from which K4 is built, are stale too.
    fixes = pipeline.read_jsonl(wd.fixes_file)
    changed = next(record for record in fixes if record["instance_id"] == iids[0])
    changed["fixes"] = [*changed["fixes"], "shop/pricing.py::compute_total"]
    pipeline.write_jsonl(wd.fixes_file, fixes)
    code, out, _ = run("labels")
    assert code == 0 and out.startswith("4 Labels sind veraltet (andere Fix-Funktionen oder ein anderes Straßennetz) "
                                        "und werden neu gebaut.\nLabels: 4 gebaut, 0 schon vorhanden.")
    assert sorted(wd.labels(iids[0]).fixes) == sorted(changed["fixes"])
    assert {iids[0]: sorted(changed["fixes"])}.items() <= {
        labels.instance_id: sorted(labels.fixes) for labels in wd.pool_labels(iids[1])}.items()
    assert run("labels")[1].startswith("Labels: 0 gebaut, 4 schon vorhanden.")
    assert run("graphs", "--resolver", "jedi")[0] == 0  # the graph files change, so the labels are stale
    assert run("labels")[1].startswith("4 Labels sind veraltet")

def test_freeze_pins_the_answer_key_and_run_and_report_refuse_a_changed_one(frozen, capsys):
    # Ruling 63: fix functions, graphs and labels are scoring and run inputs; changed after the freeze, they would
    # silently change gold sets, hard flags and the maps' graph. run and report refuse them on the frozen splits.
    wd, repo = frozen["wd"], frozen["repo"]
    entries = read_preregistration(wd.preregistration_file)
    graph_listing = f"graphs/test-1.json  {sha256_file(wd.graph_file('test-1'))}\n"
    assert entries["test_graphs_sha256"] == hashlib.sha256(graph_listing.encode()).hexdigest()
    labels_listing = f"labels/test-1.json  {sha256_file(wd.labels_file('test-1'))}\n"
    assert entries["test_labels_sha256"] == hashlib.sha256(labels_listing.encode()).hexdigest()
    assert entries["test_fixes_sha256"] == pipeline.fixes_sha256({})  # the fixture has no fixes.jsonl
    assert entries["graph_resolver"] == "name"
    run_test = ["--work", "work", "--server", frozen["stub"].url, "run", "--split", "test", "--condition", "K0"]
    report = ["--work", "work", "--cache", str(repo / "cache"), "report", "--split", "test"]
    assert main(run_test) == 0 and main(report) == 0
    capsys.readouterr()
    labels = wd.labels_file("test-1")
    kept = labels.read_text()
    write_json(labels, {**json.loads(kept), "hard": not json.loads(kept)["hard"]})  # labels --force after the freeze
    changed = pipeline.labels_sha256(wd, "test")
    for argv in (run_test, report):
        assert main(argv) == 1
        assert capsys.readouterr().err.strip() == (
            f"Start verweigert: Die Labels von test weichen vom Freeze ab (SHA-256 {changed}, "
            f"eingefroren {entries['test_labels_sha256']}). Fix-Funktionen, Straßennetze und Labels werden vor dem "
            f"Freeze gebaut und danach nie neu: die eingefrorenen zurückholen; ein neuer Freeze startet alle Läufe von "
            f"vorn.")
    labels.write_text(kept)
    graph = wd.graph_file("test-1")
    write_json(graph, {**json.loads(graph.read_text()), "resolver": "jedi"})  # graphs --resolver jedi after it
    assert main(run_test) == 1 and "Die Straßennetze von test weichen vom Freeze ab" in capsys.readouterr().err
    assert main(report) == 1 and "Die Straßennetze von test weichen vom Freeze ab" in capsys.readouterr().err
    pipeline.write_jsonl(wd.fixes_file, [{"instance_id": "test-1", "repo": "o/shop", "fixes": ["x.py::f"]}])
    assert main(report) == 1 and "Die Fix-Funktionen von test weichen vom Freeze ab" in capsys.readouterr().err

def test_report_on_a_frozen_split_is_guarded_like_run(frozen, capsys):
    # Ruling 66: a scoring change after the freeze (here an uncommitted one) would silently change G0 while the report
    # looked preregistered; the metadata names the commit the report ran on next to the frozen one.
    repo, wd = frozen["repo"], frozen["wd"]
    report = ["--work", "work", "--cache", str(repo / "cache"), "report", "--split", "test"]
    assert main(["--work", "work", "--server", frozen["stub"].url, "run", "--split", "test", "--condition", "K0"]) == 0
    assert main(report) == 0
    out = capsys.readouterr().out
    assert f"- git_commit: {frozen['commit']}" in out and f"- report_git_commit: {frozen['commit']}" in out
    assert f"- test_sha256: {sha256_file(wd.tasks_file('test'))}" in out
    (repo / "code.py").write_text("G0_STOP = -50\n")
    assert main(report) == 1 and "Start verweigert: Uncommittete Änderungen (1, etwa M code.py)." in (
        capsys.readouterr().err)
    commit_all(repo, "Auswertung geändert")
    assert main(report) == 1 and "seit dem eingefrorenen Commit" in capsys.readouterr().err
    git(repo, "reset", "-q", "--hard", frozen["commit"])
    wd.tasks_file("test").write_text("")
    assert main(report) == 1 and "SHA-256 von test.jsonl ist" in capsys.readouterr().err
    wd.preregistration_file.unlink()
    assert main(report) == 1 and "Keine Vorregistrierung" in capsys.readouterr().err

def test_a_task_that_keeps_taking_the_engine_down_is_logged_as_engine_error(tmp_path):
    # Ruling 68: decoding is deterministic, so a prompt that kills the engine does so on every retry. The outages are
    # counted per task and condition next to the runs; after max_outages the next start logs engine_error, a miss.
    task = Task("t1", "o/shop", "c", ISSUE, "")
    for n in (1, 2):
        with pytest.raises(ServerDown) as caught:
            run_condition("K4", [task], context(), FakeLLM([ServerDown("HTTP 503")]), tmp_path, words, max_outages=2)
        assert str(caught.value) == f"Aufgabe t1, Bedingung K4 ({n}. Ausfall): HTTP 503"
    assert [(r["instance_id"], r["condition"]) for r in pipeline.read_jsonl(tmp_path / "outages.jsonl")] == [
        ("t1", "K4")] * 2
    llm = FakeLLM([])
    [record] = run_condition("K4", [task], context(), llm, tmp_path, words, max_outages=2)
    assert (record["status"], record["acc5"], record["answer"], llm.calls) == ("engine_error", False, [], [])
    log = tmp_path / "K4" / "t1.jsonl"
    start = pipeline.logged_start(log)
    assert start["prompt_sha256"] == prompt_hash() and start["map_sha256"] is not None
    assert [event["kind"] for event in pipeline.read_jsonl(log)] == ["start", "engine_error", "result"]
    assert run_condition("K4", [task], context(), FakeLLM([]), tmp_path, words, max_outages=2) == [record]

def test_run_names_the_task_of_an_outage_and_logs_engine_error_after_three(tmp_path, server, capsys):
    wd, cache = runnable(tmp_path, "dev-1")
    stub = server()
    serve = stub._post
    stub._post = lambda path, body: (503, {"error": "non-finite"}) if path.endswith("/completions") else serve(path,
                                                                                                             body)
    run = ["--work", str(wd.root), "--cache", str(cache), "--server", stub.url, "run", "--split", "dev", "--condition",
           "K0"]
    for n in (1, 2, 3):
        assert main(run) == 2
        marker, cause = capsys.readouterr().err.splitlines()[:2]
        assert marker == cli.SERVER_DOWN and cause.startswith(f"Aufgabe dev-1, Bedingung K0 ({n}. Ausfall): ")
    assert main(run) == 0 and "K0: 1 Läufe (engine_error 1)" in capsys.readouterr().out
    assert main(["--work", str(wd.root), "--cache", str(cache), "report", "--split", "dev"]) == 0
    assert ("- engine_errors: K0 1 (Aufgabe brachte die Engine 3-mal zu Fall; als Fehltreffer gezählt)"
            in capsys.readouterr().out)
    assert main([*run, "--force"]) == 2  # on dev, --force tries the task again

def test_run_on_test_takes_the_frozen_number_of_outages_before_engine_error(frozen, capsys):
    path = frozen["wd"].preregistration_file
    path.write_text(path.read_text().replace("- engine_error_outages: 3", "- engine_error_outages: 1"))
    stub = frozen["stub"]
    serve = stub._post
    stub._post = lambda path, body: (503, {}) if path.endswith("/completions") else serve(path, body)
    argv = ["--work", "work", "--server", stub.url, "run", "--split", "test", "--condition", "K0"]
    assert main(argv) == 2 and "Aufgabe test-1, Bedingung K0 (1. Ausfall)" in capsys.readouterr().err
    assert main(argv) == 0 and "K0: 1 Läufe (engine_error 1)" in capsys.readouterr().out

@pytest.mark.parametrize("command", [["run", "--split", "dev", "--condition", "K0"], ["check-determinism", "--n", "1"]])
def test_a_second_run_on_the_work_dir_is_refused_while_the_first_holds_the_lock(tmp_path, server, capsys, command):
    # Ruling 69: two processes doubled every run and interleaved their logs silently, which still passed as finished.
    import fcntl
    wd, cache = runnable(tmp_path, "dev-1")
    stub = server()
    argv = ["--work", str(wd.root), "--cache", str(cache), "--server", stub.url, *command]
    lock = wd.root / "runs" / ".lock"
    lock.parent.mkdir(parents=True)
    with lock.open("w") as held:
        fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
        held.write("4711\n")
        held.flush()
        assert main(argv) == 1
        assert capsys.readouterr().err.strip() == (
            f"Start verweigert: Ein anderer Prozess (PID 4711) läuft schon auf {wd.root / 'runs'} (Sperre {lock}). "
            f"Zwei zugleich ließen jede Aufgabe doppelt laufen und mischten die Protokolle: warten, bis er endet, oder "
            f"ihn beenden.")
        assert stub.chats == 0
    assert main(argv) == 0 and stub.chats > 0
    assert lock.read_text() == f"{os.getpid()}\n"

def fake_rg(tmp_path, monkeypatch, version):
    """rg on PATH as shutil.which finds it: a script that prints version as `rg --version`; None for no rg."""
    which = shutil.which
    path = None
    if version is not None:
        path = tmp_path / "fake-rg"
        path.write_text(f"#!/bin/sh\necho '{version}'\necho\necho 'features:+pcre2'\n")
        path.chmod(0o755)
    monkeypatch.setattr(cli.shutil, "which",
                        lambda name: (str(path) if path else None) if name == "rg" else which(name))

def test_freeze_needs_ripgrep_and_records_its_version(tmp_path, monkeypatch, server, capsys):
    # Ruling 70: without rg every suche fails; its version defines the ignore and binary rules of the search.
    setup = freezable(tmp_path, monkeypatch, server)
    fake_rg(tmp_path, monkeypatch, None)
    assert main(setup["args"]) == 1
    assert capsys.readouterr().err.strip() == ("Freeze verweigert: ripgrep (rg) ist nicht installiert; die Suche der "
                                                "Läufe braucht es (Runbook Abschnitt 1).")
    fake_rg(tmp_path, monkeypatch, "ripgrep 14.1.1")
    assert main(setup["args"]) == 0
    assert read_preregistration(setup["wd"].preregistration_file)["ripgrep_version"] == "ripgrep 14.1.1"

@pytest.mark.parametrize("change, message", [
    (lambda stub, tmp, mp: fake_rg(tmp, mp, None),
     "Start verweigert: ripgrep (rg) ist nicht installiert; eingefroren ist ripgrep 14.1.1."),
    (lambda stub, tmp, mp: fake_rg(tmp, mp, "ripgrep 15.0.0"),
     "Start verweigert: ripgrep ist ripgrep 15.0.0, eingefroren ist ripgrep 14.1.1."),
    (lambda stub, tmp, mp: stub.props.update(model_path="/m/other.gguf"),
     "Start verweigert: Der Server lädt /m/other.gguf (/props model_path), eingefroren ist /m/qwen4.gguf."),
    (lambda stub, tmp, mp: stub.props.pop("model_path"),
     "Start verweigert: Der Server lädt kein model_path in /props (/props model_path), eingefroren ist "
     "/m/qwen4.gguf."),
    (lambda stub, tmp, mp: stub.props.update(build_info="b5001-def456"),
     "Start verweigert: Der Server meldet build_info b5001-def456, eingefroren ist b5000-abc123."),
])
def test_run_on_test_refuses_another_engine_or_ripgrep_than_the_frozen(tmp_path, monkeypatch, server, capsys, change,
                                                                        message):
    # Ruling 70: the spec refuses test runs when the model file or the server start changes; ripgrep is frozen too.
    setup = freezable(tmp_path, monkeypatch, server)
    fake_rg(tmp_path, monkeypatch, "ripgrep 14.1.1")
    assert main(setup["args"]) == 0
    change(setup["stub"], tmp_path, monkeypatch)
    capsys.readouterr()
    assert main(["--work", "work", "--server", setup["stub"].url, "run", "--split", "test", "--condition", "K0"]) == 1
    assert capsys.readouterr().err.strip() == message and setup["stub"].chats == 0

class K3Down(K3Model):
    """K3Model, but the server goes down at the summary call number down (from 1)."""

    def __init__(self, down):
        super().__init__()
        self.down, self.summaries = down, 0

    def chat(self, messages, tools=None, max_tokens=1024):
        if "JSON-Liste" not in messages[-1]["content"]:
            self.summaries += 1
            if self.summaries == self.down:
                raise ServerDown("Engine nicht geladen")
        return super().chat(messages, tools, max_tokens)

def test_k3_saves_each_summary_at_once_and_a_new_start_reuses_them(tmp_path):
    # Ruling 58: an outage in the middle of pandas lost up to an hour of summaries; a progress line per file and map.
    cache, (commit,) = make_mirror(tmp_path)
    wd, task = Workdir(tmp_path / "work"), Task("t1", "o/shop", commit, ISSUE, "")
    tree = pipeline.checkout(pipeline.github_url(task.repo), commit, cache)
    write_json(wd.graph_file("t1"), build_graph(tree).to_json())
    lines = []
    with pytest.raises(ServerDown):
        build_k3_maps([task], wd, cache, K3Down(3), words, progress=lines.append)
    assert lines == ["K3 o/shop: Datei 1/5 zusammengefasst", "K3 o/shop: Datei 2/5 zusammengefasst"]
    assert len(pipeline.read_jsonl(wd.summary_parts_file("o/shop"))) == 2
    model, lines = K3Down(0), []
    assert build_k3_maps([task], wd, cache, model, words, progress=lines.append) == 1
    assert model.summaries == 3  # the two saved summaries are not asked for again
    assert lines == [*(f"K3 o/shop: Datei {n}/5 zusammengefasst" for n in (3, 4, 5)), "maps K3: 1/1 (t1)"]
    assert len(pipeline.read_json(wd.summaries_file("o/shop"))["summaries"]) == 5
    assert not wd.summary_parts_file("o/shop").exists()

def test_coverage_force_stopped_by_an_outage_computes_anew_without_force(tmp_path, monkeypatch, server, capsys):
    # Ruling 58: coverage --force kept the old coverage.json until its end, so after an outage a new start without
    # --force printed the old numbers.
    stub = server()
    run = fixture_run(tmp_path, monkeypatch, stub, capsys)
    assert run("maps", "--kind", "K4")[0] == 0 and run("coverage")[0] == 0
    covered = cli.coverage_of_task
    def down(*args):
        raise ServerDown("Server nicht bereit (HTTP 503) beim Zählen der Tokens")
    monkeypatch.setattr(cli, "coverage_of_task", down)
    code, out, err = run("coverage", "--force")
    assert code == 2 and err.startswith(cli.SERVER_DOWN)
    assert out.startswith("--force: Abdeckung gelöscht, sie wird neu gerechnet; nach einem Abbruch ohne --force "
                          "fortsetzen.")
    assert not (tmp_path / "work" / "coverage.json").exists()
    monkeypatch.setattr(cli, "coverage_of_task", covered)
    code, out, _ = run("coverage")
    assert code == 0 and not out.startswith("Abdeckung liegt schon vor") and "| K4 | 4 |" in out

def test_check_determinism_runs_pass_b_in_reverse_order_with_a_line_per_run(tmp_path, monkeypatch, server, capsys):
    # rig-10: in the same order each task followed the same predecessor in both passes, which hid a dependence on the
    # tasks before it. Ruling 58: a progress line per run.
    run = fixture_run(tmp_path, monkeypatch, server(), capsys)
    first, second = sorted(task.instance_id for task in Workdir(tmp_path / "work").tasks("dev"))
    code, out, err = run("check-determinism", "--n", "2")
    assert code == 0 and "Übereinstimmung von K0 auf 2 Dev-Aufgaben: 1.00" in out
    assert err.splitlines() == [f"check-determinism a: 1/2 ({first} ok)", f"check-determinism a: 2/2 ({second} ok)",
                                f"check-determinism b: 1/2 ({second} ok)", f"check-determinism b: 2/2 ({first} ok)"]

@pytest.mark.parametrize("argv", [
    ["check-edges", "--sample", "0"], ["check-edges", "--sample", "-1"], ["labels", "--sample", "-2"],
    ["check-determinism", "--n", "0"], ["run", "--split", "dev", "--condition", "K0", "--limit", "-1"],
    ["run", "--split", "dev", "--condition", "K0", "--workers", "0"], ["--jobs", "0", "graphs"],
    ["graphs", "--jobs", "0"], ["freeze", "--gguf", "x", "--server-cmd", "s", "--workers", "0"],
    ["check-edges", "--sample", "zehn"],
])
def test_numeric_options_take_only_positive_numbers(capsys, argv):
    # quality-6: 0 and negative numbers ended in tracebacks or silently dropped tasks (run --limit -1).
    with pytest.raises(SystemExit) as exc:
        main(argv)
    err = capsys.readouterr().err
    assert exc.value.code == 2 and ("muss mindestens 1 sein" in err or "keine ganze Zahl: 'zehn'" in err)

@pytest.mark.parametrize("argv, texts", [
    (["run", "--help"], ["auf test und den Reserven aus der Vorregistrierung", "K0 ohne Karte", "dev für den Piloten"]),
    (["maps", "--help"], ["K1 Aider", "K4s strenges Orakel"]),
    (["report", "--help"], ["auszuwertender Split"]),
])
def test_help_names_the_choices_and_where_the_settings_come_from(capsys, argv, texts):
    # quality-10: on test and the reserves --tool-protocol and --reasoning-effort come from the preregistration.
    with pytest.raises(SystemExit):
        main(argv)
    out = " ".join(capsys.readouterr().out.split())
    assert all(text in out for text in texts)
    if argv[0] == "run":
        assert out.count("auf test und den Reserven aus der Vorregistrierung") == 3  # protocol, effort, workers

def test_runs_on_test_take_protocol_and_effort_from_the_freeze_without_flags(tmp_path, monkeypatch, server, capsys):
    # quality-2: runbook section 3 and night.sh pass no protocol flag; the frozen text protocol must apply.
    setup = freezable(tmp_path, monkeypatch, server)
    stub = setup["stub"]
    assert main([*setup["args"], "--tool-protocol", "text", "--reasoning-effort", "high"]) == 0
    assert main(["--work", "work", "--server", stub.url, "run", "--split", "test", "--condition", "K0"]) == 0
    # The text protocol offers the stub no tools, so it never gets a call of antworte: 30 steps, no answer.
    assert stub.chats == 30 and not any("tools" in body for body in stub.bodies)
    assert {body["reasoning_effort"] for body in stub.bodies} == {"high"}
    start = pipeline.logged_start(setup["wd"].runs("test") / "K0" / "test-1.jsonl")
    assert (start["tool_protocol"], start["reasoning_effort"]) == ("text", "high")

def test_k0_and_k4s_run_on_their_subsamples_of_test(tmp_path, monkeypatch, server, capsys):
    # quality-4: without the subsamples about 690 more runs; every test split here is smaller than 150.
    setup = freezable(tmp_path, monkeypatch, server)
    wd = setup["wd"]
    tasks = [Task(f"test-{i}", "o/shop", "c" * 40, ISSUE, "") for i in (1, 2, 3)]
    save_tasks_jsonl(tasks, wd.tasks_file("test"))
    for task in tasks:
        write_json(wd.graph_file(task.instance_id), wd.graph("test-1").to_json())
        write_json(wd.labels_file(task.instance_id), {**pipeline.read_json(wd.labels_file("test-1")),
                                                      "instance_id": task.instance_id})
        for kind in ("K1", "K3", "K4", "K4s"):
            write_json(wd.map_file(kind, task.instance_id), {
                **build_map(kind, SCORES, wd.graph(task.instance_id), words, budget=10_000).to_json(), "tokens": 0})
    assert main(setup["args"]) == 0
    monkeypatch.setattr(cli, "_SUBSAMPLES", {"K0": 1, "K4s": 2})
    assert main(["--work", "work", "--server", setup["stub"].url, "run", "--split", "test", "--condition", "all"]) == 0
    logs = {c: len(list((wd.runs("test") / c).glob("*.jsonl"))) for c in ("K0", "K1", "K3", "K4", "K4s")}
    assert logs == {"K0": 1, "K1": 3, "K3": 3, "K4": 3, "K4s": 2}
