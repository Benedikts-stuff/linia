"""Checks of the Phase 0 runbook (docs/runbook-phase0.md): uv run python -m liniennetz.rig.checks <check> [options].

They were Python heredocs in the runbook, bound to internal names and to the log schema without a test (Ruling 47):
- prune-trees (section 1): rm lines for the checkouts that neither dev, test nor reserve A needs, and their size;
- time-jedi (section 4): the Jedi build of the Straßennetz of one task's checkout, timed (Ruling 25);
- long-files (section 5): the server's token count of the largest Python files that K3 sums up, of one checkout per
  repo, timed;
- k1-sources (section 5): sources and aider versions of the K1 maps per split, the PageRank share among the test
  tasks against its limit (Ruling 32), other aider versions (Ruling 43) and why PageRank stood in;
- k3-selections (section 5): the stations of each K3 selection against k (Ruling 28);
- pilot (section 6): counts per condition from the run logs of dev, unreadable answer entries included.

Each check reads the work directory, the repo cache or the server as the CLI leaves them, with the CLI's defaults.
Exit codes: 0 done (the output says what to look at), 1 an input is missing (the message names the step that makes
it), 2 server unreachable.
"""

from __future__ import annotations

import argparse
import functools
import json
import os
import shlex
import sys
import time
import urllib.error
from collections import Counter, defaultdict
from collections.abc import Callable, Sequence
from itertools import groupby
from pathlib import Path
from typing import Any

from liniennetz.cli import Refused, use_jedi_cache
from liniennetz.config import AIDER_VERSION
from liniennetz.data.repos import CommitNotFound, checkout, github_url, tree_path
from liniennetz.data.tasks import Task
from liniennetz.eval.answer import canonicalize
from liniennetz.graph.build import build_graph
from liniennetz.graph.model import CodeGraph
from liniennetz.harness.llm import ServerDown, llama_token_counter
from liniennetz.maps.llm_map import summary_paths
from liniennetz.maps.model import choose_k
from liniennetz.pipeline import Workdir, read_json, read_jsonl, run_map

_SPLITS = ("dev", "test", "reserve_a", "reserve_b")
_MAPPED_SPLITS = ("dev", "test", "reserve_a")  # those with maps and runs: their checkouts stay
_LONG_FILES = 3  # per repo
_MAX_PAGERANK_SHARE = 0.05  # Ruling 32: more PageRank among the test tasks is looked into before the freeze
_REASONS = 3  # why PageRank stood in, for so many K1 maps
_PILOT_COLUMNS = ("Läufe", "Aufrufe", "length", "abgeschnitten", "Cache leer", "Cache Schritt 1", "Fehler:",
                  "llm_error", "ohne Werkzeug", "unlesbar")
_OPTIONS: dict[str, dict[str, Any]] = {  # the CLI's defaults
    "work": {"type": Path, "default": Path("data/phase0"), "help": "Arbeitsverzeichnis (Standard: data/phase0)"},
    "cache": {"type": Path, "default": Path("cache"), "help": "Repo-Cache (Standard: cache)"},
    "server": {"default": "http://localhost:8080", "help": "Inferenzserver ohne /v1 (Standard: http://localhost:8080)"},
}


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        return args.handler(args)
    except ServerDown as error:
        print(error, file=sys.stderr)
        return 2
    except (Refused, CommitNotFound) as error:
        print(error, file=sys.stderr)
        return 1


# --- checks -------------------------------------------------------------------------------------------------------


def cmd_prune_trees(args: argparse.Namespace) -> int:
    """An rm line per checkout below cache/trees that no task of dev, test or reserve A needs, then their size.

    The lines are meant for `| sh` once checked: a checkout that is needed again is rebuilt from its mirror.
    """
    wd = Workdir(args.work)
    needed = {tree_path(github_url(task.repo), task.base_commit, args.cache) for task in _tasks(wd, _MAPPED_SPLITS)}
    trees = args.cache / "trees"
    spare = sorted(tree for tree in trees.iterdir() if tree.is_dir() and tree not in needed) if trees.is_dir() else []
    for tree in spare:
        print(f"rm -rf {shlex.quote(str(tree))}")
    size = sum(_size(tree) for tree in spare)
    print(f"# {len(spare)} Checkouts, die weder Dev, Test noch Reserve A braucht: zusammen {size / 1e9:.1f} GB")
    return 0


def cmd_time_jedi(args: argparse.Namespace) -> int:
    """The Straßennetz of the checkout of one task, built with Jedi and timed, with the call sites at which Jedi
    raised (Ruling 62); Jedi's cache goes below --cache."""
    task = _task(Workdir(args.work), args.task)
    root = checkout(github_url(task.repo), task.base_commit, args.cache)
    use_jedi_cache(args.cache)
    start = time.perf_counter()
    graph = build_graph(root, "jedi")
    seconds = time.perf_counter() - start
    print(f"{task.repo} ({task.instance_id}): Straßennetz mit Jedi in {seconds:.1f} s, {len(graph.nodes)} Knoten, "
          f"{sum(map(len, graph.edges.values()))} Kanten, {graph.jedi_errors} Jedi-Fehler (als unaufgelöst gezählt)")
    return 0


def cmd_long_files(args: argparse.Namespace) -> int:
    """Tokens of the _LONG_FILES largest Python files of one checkout per repo of the mapped splits, as the server
    counts them, and the seconds each count took: K3 counts whole files with the same counter to sum them up. Only the
    files K3 sums up count, those with a non-test function of the task's graph (rig-11); a file the server refuses to
    count (an HTTP error other than an outage) is named with its status."""
    wd = Workdir(args.work)
    if not (trees := _one_tree_per_repo(_tasks(wd, _MAPPED_SPLITS), args.cache)):
        raise Refused(f"Keine Checkouts der Aufgaben unter {args.cache / 'trees'}; zuerst `liniennetz graphs`.")
    count = llama_token_counter(args.server)
    for repo, task, tree in trees:
        files = sorted((tree / path for path in summary_paths(_graph(wd, task.instance_id))),
                       key=lambda path: (-path.stat().st_size, path))
        for path in files[:_LONG_FILES]:
            start = time.perf_counter()
            line = f"{repo} {path.relative_to(tree)}: {path.stat().st_size // 1024} KiB"
            try:
                tokens = count(path.read_text(encoding="utf-8", errors="replace"))
            except urllib.error.HTTPError as error:
                error.close()
                print(f"{line}, HTTP {error.code} beim Zählen ({error.reason})", flush=True)
                continue
            print(f"{line}, {tokens} Tokens, {time.perf_counter() - start:.1f} s", flush=True)
    return 0


def cmd_k1_sources(args: argparse.Namespace) -> int:
    """Per split the sources and aider versions of the K1 maps and the PageRank share; then the verdict on the
    PageRank share among the test tasks, the maps of another aider version and why PageRank stood in."""
    wd = Workdir(args.work)
    maps = {split: {task.instance_id: _k1_map(wd, task) for task in _tasks(wd, (split,))} for split in _MAPPED_SPLITS}
    for split, by_task in maps.items():
        labels = Counter(_source_label(m) for m in by_task.values())
        pagerank = _pagerank_ids(by_task)
        print(f"{split}: {', '.join(f'{label} {n}' for label, n in sorted(labels.items()))}; "
              f"PageRank {_percent(len(pagerank), len(by_task))} ({len(pagerank)} von {len(by_task)})")
    print(pagerank_verdict(len(_pagerank_ids(maps["test"])), len(maps["test"])))
    found = [m for by_task in maps.values() for m in by_task.values() if m is not None]
    if others := Counter(m["aider_version"] for m in found if m.get("aider_version") not in (None, AIDER_VERSION)):
        print(f"Karten mit einer anderen Aider-Version als {AIDER_VERSION}: {sum(others.values())} "
              f"({', '.join(f'{version}: {n}' for version, n in sorted(others.items()))}). K1 vor dem Freeze neu "
              f"bauen: `liniennetz maps --kind K1 --force`.")
    if pagerank := [iid for by_task in maps.values() for iid in _pagerank_ids(by_task)]:
        errors = _k1_errors(wd)
        print(f"Warum PageRank (bis zu {_REASONS} Karten):")
        for iid in pagerank[:_REASONS]:
            print(f"- {iid}: {errors.get(iid) or 'kein Grund im Build-Protokoll'}")
    return 0


def pagerank_verdict(pagerank: int, tasks: int) -> str:
    """The verdict on pagerank PageRank maps among the K1 maps of tasks test tasks: a share of at most
    _MAX_PAGERANK_SHARE is fine, a larger one is looked into before the freeze."""
    share, limit = f"{_percent(pagerank, tasks)} ({pagerank} von {tasks})", f"{100 * _MAX_PAGERANK_SHARE:g} %"
    if tasks and pagerank / tasks > _MAX_PAGERANK_SHARE:
        return f"PageRank unter den Testaufgaben: {share}, mehr als {limit}: vor dem Freeze untersuchen (Ruling 32)."
    return f"PageRank unter den Testaufgaben: {share}, höchstens {limit}."


def cmd_k3_selections(args: argparse.Namespace) -> int:
    """Per K3 selection (one per time bucket and repo) its stations against k of its graph, then how many have too
    few: such a bucket's K3 maps are at a disadvantage, which makes "K4 vor K3" easier to meet."""
    wd = Workdir(args.work)
    at: dict[tuple[str, str], Task] = {}
    for task in _tasks(wd, _MAPPED_SPLITS):
        at.setdefault((task.repo, task.base_commit), task)
    rows = [(task, read_json(path)) for (repo, commit), task in at.items()
            if (path := wd.selection_file(repo, commit)).exists()]
    if not rows:
        raise Refused(f"Keine K3-Auswahl unter {wd.root / 'maps' / 'K3' / 'selections'}; zuerst `liniennetz maps "
                      f"--kind K3`.")
    few = 0
    for task, pick in rows:
        functions = len(wd.graph(task.instance_id).non_test_ids())
        k = min(choose_k(functions), functions)  # the model can pick no more than the non-test functions
        few += len(pick["scores"]) < k
        print(f"{task.repo}@{pick['commit'][:12]}: {len(pick['scores'])} von k = {k}"
              f"{' (zu wenige)' if len(pick['scores']) < k else ''}")
    print(f"Auswahlen mit zu wenigen Stationen: {few} von {len(rows)}")
    return 0


def cmd_pilot(args: argparse.Namespace) -> int:
    """The counts of the dev pilot per condition (pilot_counts) as a table."""
    wd = Workdir(args.work)
    if not (counts := pilot_counts(wd, args.cache)):
        raise Refused(f"Keine Protokolle unter {wd.runs('dev')}; zuerst den Pilotlauf: "
                      f"`rig/night.sh --split dev --condition all`.")
    rows = [[condition, *(str(counts[condition][column]) for column in _PILOT_COLUMNS)] for condition in sorted(counts)]
    print(_table(["Bedingung", *_PILOT_COLUMNS], rows))
    return 0


def pilot_counts(wd: Workdir, cache: Path) -> dict[str, Counter[str]]:
    """Per condition (a subfolder of the dev runs) the runbook's counts over its run logs (runbook section 6):

    Läufe (result events), Aufrufe (call events), length (calls cut off at max_tokens), abgeschnitten (of these, those
    whose cut-off tool call Strata dropped: cut_off in strata_unread_tool_markup), Cache leer (steps after the first
    with cached_tokens 0), Cache Schritt 1 (first steps with cached_tokens above 0: the run found a cache of the runs
    before it, rig-10), Fehler: (tool results with a line that starts so), llm_error (failed calls), ohne Werkzeug
    (calls whose reply has no tool call, which only get the hint) and unlesbar (entries of the final answers that name
    no function as the report reads them: with the task's Straßennetz, its checkout below cache and the map the run
    saw). A line cut off by a run that is being written counts as no event.
    """
    roots = {task.instance_id: tree_path(github_url(task.repo), task.base_commit, cache)
             for task in _tasks(wd, ("dev",))}
    logs = sorted(wd.runs("dev").glob("*/*.jsonl"), key=lambda log: (log.stem, log.parent.name))
    counts: dict[str, Counter[str]] = defaultdict(Counter)
    for iid, task_logs in groupby(logs, key=lambda log: log.stem):
        graph = functools.cache(functools.partial(_graph, wd, iid))  # read once per task, and only for an answer
        root = str(roots[iid].resolve()) if iid in roots else ""
        for log in task_logs:
            tally = counts[log.parent.name]
            if answer := _count_events(tally, log):
                station_map = run_map(wd, log.parent.name, iid, graph(), log)
                tally["unlesbar"] += sum(canonicalize(raw, root, graph(), station_map) is None for raw in answer)
    return dict(counts)


def _count_events(tally: Counter[str], log: Path) -> list[str]:
    """Adds the events of log to tally, all counts but unlesbar; returns the entries of the final answer."""
    answer: list[str] = []
    for event in read_jsonl(log):
        if event["kind"] == "call":
            meta = event["meta"] or {}
            tally["Aufrufe"] += 1
            tally["length"] += event["finish_reason"] == "length"
            tally["abgeschnitten"] += "cut_off" in json.dumps(meta.get("strata_unread_tool_markup"))
            tally["Cache leer"] += event["step"] > 1 and meta.get("cached_tokens") == 0
            tally["Cache Schritt 1"] += event["step"] == 1 and (meta.get("cached_tokens") or 0) > 0
            tally["ohne Werkzeug"] += not event["tool_calls"]
        elif event["kind"] == "tool":
            tally["Fehler:"] += any(line.startswith("Fehler:") for line in event["result"].splitlines())
        elif event["kind"] == "llm_error":
            tally["llm_error"] += 1
        elif event["kind"] == "result":
            tally["Läufe"] += 1
            answer = event["answer"]
    return answer


def _graph(wd: Workdir, iid: str) -> CodeGraph:
    if not wd.graph_file(iid).exists():
        raise Refused(f"Straßennetz fehlt für {iid}; zuerst `liniennetz graphs`.")
    return wd.graph(iid)


# --- parser and helpers -------------------------------------------------------------------------------------------


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m liniennetz.rig.checks",
                                     description="Prüfungen des Runbooks Phase 0 (docs/runbook-phase0.md)")
    checks = parser.add_subparsers(dest="check", required=True, metavar="PRÜFUNG")

    def check(name: str, handler: Callable[[argparse.Namespace], int], text: str,
              options: Sequence[str]) -> argparse.ArgumentParser:
        sub = checks.add_parser(name, help=text, description=text)
        sub.set_defaults(handler=handler)
        for option in options:
            sub.add_argument(f"--{option}", **_OPTIONS[option])
        return sub

    check("prune-trees", cmd_prune_trees, "rm-Zeilen für die Checkouts, die weder Dev, Test noch Reserve A braucht "
          "(Abschnitt 1)", ("work", "cache"))
    jedi = check("time-jedi", cmd_time_jedi, "Straßennetz einer Aufgabe mit Jedi bauen und die Zeit messen "
                 "(Abschnitt 4)", ("work", "cache"))
    jedi.add_argument("task", metavar="AUFGABE", help="instance_id, wie check-edges sie hinter dem Repo nennt")
    check("long-files", cmd_long_files, "Tokens der größten Python-Dateien je Repo vom Server zählen lassen, mit "
          "Zeit (Abschnitt 5, vor K3)", ("work", "cache", "server"))
    check("k1-sources", cmd_k1_sources, "Quellen und Aider-Versionen der K1-Karten je Split (Abschnitt 5)", ("work",))
    check("k3-selections", cmd_k3_selections, "Stationen jeder K3-Auswahl gegen k (Abschnitt 5)", ("work",))
    check("pilot", cmd_pilot, "Zählungen je Bedingung aus den Dev-Protokollen (Abschnitt 6)", ("work", "cache"))
    return parser


def _tasks(wd: Workdir, splits: Sequence[str]) -> list[Task]:
    if missing := [path for split in splits if not (path := wd.tasks_file(split)).exists()]:
        raise Refused(f"Aufgabenlisten fehlen, etwa {missing[0]}; zuerst `liniennetz select`.")
    return [task for split in splits for task in wd.tasks(split)]


def _task(wd: Workdir, instance_id: str) -> Task:
    """The task instance_id from the task lists there are; Refused without any list or without the task."""
    lists = [split for split in _SPLITS if wd.tasks_file(split).exists()] or _SPLITS
    if task := next((task for task in _tasks(wd, lists) if task.instance_id == instance_id), None):
        return task
    raise Refused(f"Aufgabe {instance_id} steht in keiner Aufgabenliste unter {wd.root}; check-edges nennt die "
                  f"Aufgabe in Klammern hinter dem Repo.")


def _size(tree: Path) -> int:
    """Bytes of the files below tree, symlinks not followed."""
    return sum((Path(folder) / name).lstat().st_size for folder, _, names in os.walk(tree) for name in names)


def _one_tree_per_repo(tasks: list[Task], cache: Path) -> list[tuple[str, Task, Path]]:
    """Per repo of tasks (by name) its first task (by instance id) that has a checkout, and the checkout."""
    by_repo: dict[str, list[Task]] = defaultdict(list)
    for task in tasks:
        by_repo[task.repo].append(task)
    found = []
    for repo, repo_tasks in sorted(by_repo.items()):
        trees = ((task, tree_path(github_url(repo), task.base_commit, cache))
                 for task in sorted(repo_tasks, key=lambda task: task.instance_id))
        if first := next(((task, tree) for task, tree in trees if tree.is_dir()), None):
            found.append((repo, *first))
    return found


def _k1_map(wd: Workdir, task: Task) -> dict[str, Any] | None:
    path = wd.map_file("K1", task.instance_id)
    return read_json(path) if path.exists() else None


def _source_label(m: dict[str, Any] | None) -> str:
    """"<source> <aider version>" of a K1 map, "–" for no version; "fehlt" without a map."""
    return "fehlt" if m is None else f"{m.get('source', '?')} {m.get('aider_version') or '–'}"


def _pagerank_ids(maps: dict[str, dict[str, Any] | None]) -> list[str]:
    return [iid for iid, m in maps.items() if m is not None and m.get("source") == "pagerank"]


def _k1_errors(wd: Workdir) -> dict[str, str | None]:
    """Per instance id the error of the last K1 build record: why PageRank stood in (Ruling 32)."""
    path = wd.build_file("K1")
    records = read_jsonl(path) if path.exists() else []
    return {record["instance_id"]: record.get("error") for record in records if record.get("step") == "map"}


def _percent(part: int, whole: int) -> str:
    return f"{100 * part / whole:.1f} %" if whole else "–"


def _table(header: Sequence[str], rows: Sequence[Sequence[str]]) -> str:
    align = ["---", *["---:"] * (len(header) - 1)]
    return "\n".join("| " + " | ".join(cells) + " |" for cells in [header, align, *rows])


if __name__ == "__main__":
    raise SystemExit(main())
