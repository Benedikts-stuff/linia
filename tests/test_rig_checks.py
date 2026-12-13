"""The runbook's checks (liniennetz.rig.checks, Ruling 47) on small work dirs built with the test helpers.

The inputs come from the code that makes them on the RIG (checkout, build_map_file, build_k3_maps, run_condition), so
a renamed field or file breaks these tests, not the runbook step.
"""

import json
import re
import shlex
import subprocess
from dataclasses import replace

import pytest

from liniennetz import pipeline
from liniennetz.data.repos import checkout, github_url, tree_path
from liniennetz.data.tasks import Task, save_tasks_jsonl
from liniennetz.devtools import mock_server
from liniennetz.graph.build import build_graph
from liniennetz.harness.llm import FakeLLM, LLMReply
from liniennetz.maps.aider_map import AiderRanking, RankedTag
from liniennetz.maps.model import build_map
from liniennetz.pipeline import Workdir, build_k3_maps, run_condition, write_json
from liniennetz.rig import checks
from tests.helpers import FIX, reply_tool, words
from tests.test_pipeline import ISSUE, K3Model, Server, closed_port_url, context, make_mirror, runnable


def check(capsys, *argv):
    code = checks.main(list(argv))
    out, err = capsys.readouterr()
    return code, out, err


def workdir(root, splits):
    """Work dir with the task lists of splits, {split: [Task]}; all four lists exist, the others empty."""
    wd = Workdir(root)
    root.mkdir(parents=True, exist_ok=True)
    for split in ("dev", "test", "reserve_a", "reserve_b"):
        save_tasks_jsonl(splits.get(split, []), wd.tasks_file(split))
    return wd


# --- prune-trees (runbook section 1) ---

def test_prune_trees_lists_the_checkouts_that_neither_dev_test_nor_reserve_a_needs(tmp_path, capsys):
    cache, commits = make_mirror(tmp_path, {}, {}, {})
    splits = ("dev", "test", "reserve_a", "reserve_b")
    wd = workdir(tmp_path / "work", {split: [Task(f"{split}-1", "o/shop", commit, ISSUE, "")]
                                     for split, commit in zip(splits, commits)})
    trees = [checkout(github_url("o/shop"), commit, cache) for commit in commits]  # as graphs leaves them
    stray = cache / "trees" / "o__gone@0123456789ab"  # of no task (any more)
    stray.mkdir()
    (stray / "big.py").write_bytes(b"x" * 1000)
    code, out, _ = check(capsys, "prune-trees", "--work", str(wd.root), "--cache", str(cache))
    *lines, total = out.splitlines()
    assert code == 0 and lines == [f"rm -rf {shlex.quote(str(tree))}" for tree in sorted([trees[3], stray])]
    assert re.fullmatch(r"# 2 Checkouts, die weder Dev, Test noch Reserve A braucht: zusammen \d+\.\d GB", total)
    subprocess.run(["sh"], input=out, text=True, check=True)  # as the runbook says: check, then | sh
    assert [tree.exists() for tree in trees] == [True, True, True, False] and not stray.exists()


def test_prune_trees_names_the_checkouts_as_checkout_does(tmp_path):
    cache, (commit,) = make_mirror(tmp_path)
    assert checkout(github_url("o/shop"), commit, cache) == tree_path(github_url("o/shop"), commit, cache)


@pytest.mark.parametrize("argv", [["prune-trees", "--cache", "{tmp}/cache"], ["time-jedi", "dev-1"],
                                  ["long-files", "--cache", "{tmp}/cache"], ["k1-sources"], ["k3-selections"]],
                         ids=lambda argv: argv[0])
def test_a_check_without_task_lists_names_the_step_that_makes_them(tmp_path, capsys, argv):
    given = [part.format(tmp=tmp_path) for part in argv]
    code, _, err = check(capsys, *given, "--work", str(tmp_path / "work"))
    assert code == 1 and "Aufgabenlisten fehlen" in err and "liniennetz select" in err


# --- time-jedi (runbook section 4) ---

def test_time_jedi_times_the_jedi_build_of_the_checkout_of_a_task(tmp_path, capsys):
    wd, cache = runnable(tmp_path, "dev-1")
    code, out, _ = check(capsys, "time-jedi", "dev-1", "--work", str(wd.root), "--cache", str(cache))
    graph = build_graph(FIX, "jedi")
    edges = sum(map(len, graph.edges.values()))
    assert code == 0
    assert re.fullmatch(rf"o/shop \(dev-1\): Straßennetz mit Jedi in \d+\.\d s, {len(graph.nodes)} Knoten, "
                        rf"{edges} Kanten, 0 Jedi-Fehler \(als unaufgelöst gezählt\)\n", out)
    assert any((cache / "jedi").rglob("*.pkl"))  # Jedi's cache lies below --cache, as in the CLI (Ruling 35)
    code, _, err = check(capsys, "time-jedi", "nirgends-1", "--work", str(wd.root), "--cache", str(cache))
    assert code == 1 and "nirgends-1" in err


# --- long-files (runbook section 5) ---

def test_long_files_counts_the_largest_python_files_of_one_checkout_per_repo(tmp_path, capsys):
    # rig-11: only files that K3 counts, those with a non-test function of the graph; not a large data module.
    wd, cache = runnable(tmp_path, "dev-1")
    tree = cache / "trees" / f"o__shop@{'c' * 12}"
    (tree / "shop" / "table.py").write_text("TABLE = [\n" + "    1,\n" * 5000 + "]\n")
    (tree / "tests" / "test_api.py").write_text((tree / "tests" / "test_api.py").read_text() + "#" * 5000 + "\n")
    with_functions = {node.path for node in wd.graph("dev-1").nodes.values() if not node.is_test}
    largest = sorted((tree / path for path in with_functions), key=lambda path: (-path.stat().st_size, path))[:3]
    server = mock_server.start(flavor="strata")  # counts with /v1/messages/count_tokens, as Strata does
    try:
        url = f"http://127.0.0.1:{server.server_port}"
        code, out, _ = check(capsys, "long-files", "--work", str(wd.root), "--cache", str(cache), "--server", url)
    finally:
        mock_server.stop(server)
    assert code == 0
    for line, path in zip(out.splitlines(), largest, strict=True):
        tokens = mock_server.count_tokens(path.read_text(encoding="utf-8"))
        assert re.fullmatch(rf"o/shop {path.relative_to(tree)}: {path.stat().st_size // 1024} KiB, {tokens} Tokens, "
                            rf"\d+\.\d s", line)


def test_long_files_names_a_file_the_server_does_not_count_and_goes_on(tmp_path, capsys):
    # rig-11: an HTTP error other than an outage (400, 413) ended in a traceback.
    wd, cache = runnable(tmp_path, "dev-1")
    stub = Server()
    serve = stub._post
    stub._post = lambda path, body: ((413, {"error": "zu groß"}) if path == "/tokenize" and "def place" in
                                     body["content"] else serve(path, body))
    try:
        code, out, _ = check(capsys, "long-files", "--work", str(wd.root), "--cache", str(cache), "--server", stub.url)
    finally:
        stub.close()
    assert code == 0 and len(out.splitlines()) == 3
    assert re.search(r"^o/shop shop/service\.py: \d+ KiB, HTTP 413 beim Zählen \(.+\)$", out, re.MULTILINE)


def test_long_files_needs_the_graph_of_the_checkout(tmp_path, capsys):
    wd, cache = runnable(tmp_path, "dev-1")
    wd.graph_file("dev-1").unlink()
    code, _, err = check(capsys, "long-files", "--work", str(wd.root), "--cache", str(cache), "--server",
                         closed_port_url())
    assert code == 1 and err.strip() == "Straßennetz fehlt für dev-1; zuerst `liniennetz graphs`."


def test_long_files_without_checkouts_names_the_step_that_makes_them(tmp_path, capsys):
    wd = workdir(tmp_path / "work", {"dev": [Task("dev-1", "o/shop", "c" * 40, ISSUE, "")]})
    code, _, err = check(capsys, "long-files", "--work", str(wd.root), "--cache", str(tmp_path / "cache"), "--server",
                         closed_port_url())
    assert code == 1 and "liniennetz graphs" in err


def test_long_files_exits_2_when_the_server_is_down(tmp_path, capsys):
    wd, cache = runnable(tmp_path, "dev-1")
    code, _, err = check(capsys, "long-files", "--work", str(wd.root), "--cache", str(cache), "--server",
                         closed_port_url())
    assert code == 2 and "Server nicht erreichbar" in err


# --- k1-sources (runbook section 5) ---

RANKING = (RankedTag("shop/pricing.py", 6, "compute_total"), RankedTag("shop/api.py", 3, "create_order"))


def k1_workdir(tmp_path, monkeypatch, rankings):
    """Work dir with tasks of o/shop and their K1 maps, built by build_map_file with aider's ranking per task from
    rankings ({instance_id: AiderRanking or an error to raise}); a task not in rankings gets no map."""
    wd, cache = runnable(tmp_path, "dev-1")
    tasks = {"dev": ["dev-1", "dev-2"], "test": ["test-1", "test-2", "test-3"], "reserve_a": ["reserve_a-1"]}
    workdir(wd.root, {split: [Task(iid, "o/shop", "c" * 40, ISSUE, "") for iid in iids]
                      for split, iids in tasks.items()})
    graph = build_graph(FIX).to_json()
    for iids in tasks.values():
        for iid in iids:
            write_json(wd.graph_file(iid), graph)

    def ranking(root):
        outcome = rankings[current]
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    monkeypatch.setattr(pipeline, "run_aider_ranking", ranking)
    counter = Server()  # counts the map tokens with /tokenize
    try:
        for iids in tasks.values():
            for current in (iid for iid in iids if iid in rankings):
                pipeline.build_map_file("K1", Task(current, "o/shop", "c" * 40, ISSUE, ""), wd, cache, counter.url)
    finally:
        counter.close()
    return wd


def test_k1_sources_count_sources_and_versions_and_name_why_pagerank_stood_in(tmp_path, monkeypatch, capsys):
    aider, old = AiderRanking("0.86.2", RANKING), AiderRanking("0.85.1", RANKING)
    rankings = {"dev-1": aider, "dev-2": RuntimeError("aider kaputt"), "test-1": aider, "test-2": aider,
                "test-3": old}
    wd = k1_workdir(tmp_path, monkeypatch, rankings)
    code, out, _ = check(capsys, "k1-sources", "--work", str(wd.root))
    assert code == 0 and out.splitlines() == [
        "dev: aider 0.86.2 1, pagerank – 1; PageRank 50.0 % (1 von 2)",
        "test: aider 0.85.1 1, aider 0.86.2 2; PageRank 0.0 % (0 von 3)",
        "reserve_a: fehlt 1; PageRank 0.0 % (0 von 1)",
        "PageRank unter den Testaufgaben: 0.0 % (0 von 3), höchstens 5 %.",
        "Karten mit einer anderen Aider-Version als 0.86.2: 1 (0.85.1: 1). K1 vor dem Freeze neu bauen: "
        "`liniennetz maps --kind K1 --force`.",
        "Warum PageRank (bis zu 3 Karten):",
        "- dev-2: aider kaputt",
    ]


def test_k1_sources_ask_to_investigate_more_than_5_percent_pagerank_among_the_test_tasks(tmp_path, monkeypatch,
                                                                                       capsys):
    aider = AiderRanking("0.86.2", RANKING)
    rankings = {"test-1": aider, "test-2": aider, "test-3": RuntimeError("Checkout fehlt")}
    wd = k1_workdir(tmp_path, monkeypatch, rankings)
    code, out, _ = check(capsys, "k1-sources", "--work", str(wd.root))
    assert code == 0
    assert ("PageRank unter den Testaufgaben: 33.3 % (1 von 3), mehr als 5 %: vor dem Freeze untersuchen (Ruling 32)."
            in out.splitlines())
    assert "- test-3: Checkout fehlt" in out and "anderen Aider-Version" not in out


@pytest.mark.parametrize("pagerank, tasks, verdict", [(0, 20, "höchstens"), (1, 20, "höchstens"),
                                                      (2, 20, "mehr als")])
def test_the_pagerank_limit_is_5_percent_of_the_test_tasks(pagerank, tasks, verdict):
    assert verdict in checks.pagerank_verdict(pagerank, tasks)


# --- k3-selections (runbook section 5) ---

class ShortPick(K3Model):
    """K3Model, but the first selection keeps only two of the offered ids: too few stations for that bucket."""

    def __init__(self):
        super().__init__()
        self.picks = 0

    def chat(self, messages, tools=None, max_tokens=1024):
        reply = super().chat(messages, tools, max_tokens)
        if "JSON-Liste" not in messages[-1]["content"]:
            return reply
        self.picks += 1
        return replace(reply, content=json.dumps(json.loads(reply.content)[:2])) if self.picks == 1 else reply


def test_k3_selections_compare_the_stations_of_each_bucket_with_k(tmp_path, capsys):
    cache, commits = make_mirror(tmp_path, {}, {})
    tasks = [Task(f"t{day}", "o/shop", commit, ISSUE, "") for day, commit in enumerate(commits, start=1)]
    wd = workdir(tmp_path / "work", {"dev": tasks[:2], "test": tasks[2:]})
    for task in tasks:
        tree = pipeline.checkout(pipeline.github_url(task.repo), task.base_commit, cache)
        write_json(wd.graph_file(task.instance_id), build_graph(tree).to_json())
    build_k3_maps(tasks, wd, cache, ShortPick(), words)  # three buckets, one selection each
    code, out, _ = check(capsys, "k3-selections", "--work", str(wd.root))
    k = len(build_graph(FIX).non_test_ids())  # 7 functions, fewer than K_MIN
    assert code == 0 and out.splitlines() == [
        f"o/shop@{commits[0][:12]}: 2 von k = {k} (zu wenige)",
        f"o/shop@{commits[1][:12]}: {k} von k = {k}",
        f"o/shop@{commits[2][:12]}: {k} von k = {k}",
        "Auswahlen mit zu wenigen Stationen: 1 von 3",
    ]


def test_k3_selections_without_any_selection_name_the_step_that_makes_them(tmp_path, capsys):
    # A K3 build that stopped before its first selection read like a pass: "0 von 0".
    wd = workdir(tmp_path / "work", {"dev": [Task("t1", "o/shop", "c" * 40, ISSUE, "")]})
    code, out, err = check(capsys, "k3-selections", "--work", str(wd.root))
    assert (code, out) == (1, "") and err.strip() == (
        f"Keine K3-Auswahl unter {wd.root / 'maps' / 'K3' / 'selections'}; zuerst `liniennetz maps --kind K3`.")


# --- pilot (runbook section 6) ---

def test_pilot_counts_per_condition_what_the_harness_logs(tmp_path, capsys):
    task, ctx = Task("t1", "o/shop", "c", ISSUE, ""), context()
    wd = workdir(tmp_path / "work", {"dev": [task]})
    write_json(wd.graph_file("t1"), ctx["t1"].graph.to_json())
    write_json(wd.map_file("K4", "t1"), {**ctx["t1"].maps["K4"].to_json(), "tokens": 0})
    answer = reply_tool("antworte", {"funktionen": ["apply_discount", "S4", "kaputt"], "begruendung": ["x"]})
    cut = {"cached_tokens": 0, "strata_unread_tool_markup": [{"tool": "suche", "reason": "cut_off"}]}
    replies = [
        LLMReply(None, (), 900, 1024, "length", None, cut),  # step 1: cut off inside a tool call, so without one
        RuntimeError("Error code: 500 - kaputt"),  # a failed call (llm_error), no step
        replace(reply_tool("zaubere", {}), meta={"cached_tokens": 0}),  # step 2: the cache was lost; "Fehler: …"
        replace(answer, meta={"cached_tokens": 50}),  # step 3: S4 and kaputt are unreadable without a map
    ]
    run_condition("K0", [task], ctx, FakeLLM(replies), wd.runs("dev"), words)
    mapped = reply_tool("antworte", {"funktionen": ["S4", "OrderService.place [shop/service.py]", "kaputt"]})
    mapped = replace(mapped, meta={"cached_tokens": 1200})  # rig-10: the first request found a cache of before
    run_condition("K4", [task], ctx, FakeLLM([mapped]), wd.runs("dev"), words)  # S4 reads through the map
    writing = wd.runs("dev") / "K1" / "t1.jsonl"  # a run that is being written: its last line is cut off
    writing.parent.mkdir(parents=True)
    writing.write_text('{"kind": "start", "instance_id": "t1"}\n{"kind": "call", "st')
    code, out, _ = check(capsys, "pilot", "--work", str(wd.root), "--cache", str(tmp_path / "cache"))
    assert code == 0 and out.splitlines() == [
        "| Bedingung | Läufe | Aufrufe | length | abgeschnitten | Cache leer | Cache Schritt 1 | Fehler: | llm_error "
        "| ohne Werkzeug | unlesbar |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        "| K0 | 1 | 3 | 1 | 1 | 1 | 0 | 1 | 1 | 1 | 2 |",
        "| K1 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |",
        "| K4 | 1 | 1 | 0 | 0 | 0 | 1 | 0 | 0 | 0 | 1 |",
    ]


def test_pilot_reads_a_station_id_only_through_the_map_the_run_saw(tmp_path, capsys):
    # Ruling 59: unlesbar counts as the report scores; after a change of the map, S4 is no longer the station it was.
    task, ctx = Task("t1", "o/shop", "c", ISSUE, ""), context()
    wd = workdir(tmp_path / "work", {"dev": [task]})
    write_json(wd.graph_file("t1"), ctx["t1"].graph.to_json())
    run_condition("K4", [task], ctx, FakeLLM([reply_tool("antworte", {"funktionen": ["S4"]})]), wd.runs("dev"), words)
    argv = ("pilot", "--work", str(wd.root), "--cache", str(tmp_path / "cache"))
    assert check(capsys, *argv)[1].splitlines()[2].endswith("| 1 |")  # no map file: S4 cannot be read
    write_json(wd.map_file("K4", "t1"), {**ctx["t1"].maps["K4"].to_json(), "tokens": 0})
    assert check(capsys, *argv)[1].splitlines()[2].endswith("| 0 |")
    other = build_map("K4", {"shop/repo.py::save_order": 1.0}, ctx["t1"].graph, words, budget=10_000)
    write_json(wd.map_file("K4", "t1"), {**other.to_json(), "tokens": 0})
    assert check(capsys, *argv)[1].splitlines()[2].endswith("| 1 |")


def test_pilot_names_the_step_that_makes_a_missing_graph(tmp_path, capsys):
    task, ctx = Task("t1", "o/shop", "c", ISSUE, ""), context()
    wd = workdir(tmp_path / "work", {"dev": [task]})
    run_condition("K0", [task], ctx, FakeLLM([reply_tool("antworte", {"funktionen": ["x"]})]), wd.runs("dev"), words)
    code, _, err = check(capsys, "pilot", "--work", str(wd.root), "--cache", str(tmp_path / "cache"))
    assert code == 1 and err.strip() == "Straßennetz fehlt für t1; zuerst `liniennetz graphs`."


def test_pilot_without_dev_logs_names_the_pilot_run(tmp_path, capsys):
    wd = workdir(tmp_path / "work", {})
    code, _, err = check(capsys, "pilot", "--work", str(wd.root))
    assert code == 1 and "rig/night.sh --split dev --condition all" in err
