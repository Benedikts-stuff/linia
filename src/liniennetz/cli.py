"""Commands of the Phase 0 runbook: liniennetz [options] <command> [options].

Each command reads and writes the work directory (--work, see pipeline.Workdir) and may be started again: finished
results are kept unless --force. A finished run log counts only if its run used the current prompt, and on test and
the reserves a finished run is never repeated (see cmd_run). Exit codes: 0 done, 1 refused (the message says why), 2
server outage (a new start resumes). Every server outage first prints the line SERVER_DOWN, which starts with
"Serverausfall:"; rig/night.sh retries only on exit code 2 with that line, since argparse exits with 2 on a usage error.
"""

from __future__ import annotations

import argparse
import fcntl
import os
import random
import shutil
import subprocess
import sys
from collections import Counter, defaultdict
from collections.abc import Callable, Iterator, Sequence
from concurrent.futures import ProcessPoolExecutor, as_completed
from contextlib import contextmanager
from dataclasses import dataclass, replace
from functools import partial
from pathlib import Path
from statistics import mean
from typing import Any
from urllib.parse import urlsplit

import jedi

from liniennetz.config import (AIDER_VERSION, CONDITIONS, ENGINE_ERROR_OUTAGES, K0_SUBSAMPLE, K4S_SUBSAMPLE,
                               MAX_FIX_FUNCTIONS, REASONING_EFFORTS, SEED, SPLIT_SIZES, SWE_GYM_REVISION)
from liniennetz.data.repos import CommitNotFound, checkout, commit_time, github_url
from liniennetz.data.select import Selection, select_tasks, subsample, write_selection
from liniennetz.data.tasks import Task, load_swe_gym, load_tasks_jsonl, save_tasks_jsonl
from liniennetz.eval.gate import G0Result, g0_decision
from liniennetz.eval.report import G0Basis, build_report
from liniennetz.graph.resolve import EdgeCheck, jedi_edge_check
from liniennetz.harness.agent import prompt_hash, system_prompt
from liniennetz.harness.llm import ServerDown, ServerTokenCounter, engine_marker, llama_token_counter
from liniennetz.harness.log import RunLogger
from liniennetz.maps.aider_map import aider_version
from liniennetz.pipeline import (ENGINE_ERROR, MAP_KINDS, PAST_MAP, Meter, Workdir, agreement, answer_key_sha256,
                                 append_jsonl, build_k3_maps, build_map_file, build_task_graph, check_health,
                                 coverage_of_task, evaluate_run, forget_outages, graph_resolver, label_target,
                                 labels_current, load_context, logged_prompt, logged_result, make_client, maps_sha256,
                                 named_sha256, preregistration_text, probe_tools, read_json, read_jsonl,
                                 read_preregistration, round_robin, run_condition, run_map, server_props, sha256_file,
                                 sha256_path, stale_logs, task_fixes, write_json, write_jsonl)

SERVER_DOWN = "Serverausfall: Lauf abgebrochen; ein neuer Start setzt fort."  # marker line for rig/night.sh
_SPLITS = ("dev", "test", "reserve_a", "reserve_b")
_FROZEN_SPLITS = ("test", "reserve_a", "reserve_b")  # run only after the freeze
_MAPPED_SPLITS = ("dev", "test", "reserve_a")
_MAPLESS = "K0"
_G0_CONDITIONS = ("K1", "K3", "K4")
_SUBSAMPLES = {"K0": K0_SUBSAMPLE, "K4s": K4S_SUBSAMPLE}  # conditions that run on part of the test split
_BLOCK = 10  # tasks per block of run, so that partial results stay paired
_COUNT_PROBE = "Liniennetz"  # counted once to find the counter's endpoint
_EDGE_SAMPLE = 100
_MIN_JEDI_PRECISION = 0.80  # runbook Step 4 and Ruling 25
_MIN_RESOLVED_EDGES = 30  # fewer cannot keep the name graph by the precision among resolved edges (Ruling 41)
_PROBE_MIN_VALID = 19
# The way back after a change in the repo since the freeze: a commit or a new freeze would start the runs over.
_AFTER_FREEZE = ("Nach dem Freeze ändert sich im Repo nichts mehr: die Änderung zurücknehmen oder beiseitelegen "
                 "(Runbook Abschnitt 8, Punkt 4), dann neu starten. Neu eingefroren wird nur nach einem Fehler im "
                 "Harness, und ein neuer Freeze startet alle Läufe auf Test und den Reserven von vorn.")
_ISSUE_LINES, _PATCH_LINES = 15, 60
# Common options may come before or after the command; parse_args leaves out those not given (SUPPRESS).
_DEFAULTS = {"work": Path("data/phase0"), "cache": Path("cache"), "server": "http://localhost:8080",
             "tool_protocol": None, "reasoning_effort": None, "jobs": min(8, os.cpu_count() or 1)}


class Refused(Exception):
    """A step does not start or stops early; the message says why and what to do."""


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    for key, value in _DEFAULTS.items():
        if not hasattr(args, key):
            setattr(args, key, value)
    args.server = args.server.rstrip("/")
    use_jedi_cache(args.cache)
    try:
        return args.handler(args)
    except ServerDown as error:
        print(f"{SERVER_DOWN}\n{error}", file=sys.stderr)
        return 2
    except (Refused, CommitNotFound) as error:
        print(error, file=sys.stderr)
        return 1


# --- commands -----------------------------------------------------------------------------------------------------


def cmd_select(args: argparse.Namespace) -> int:
    """Fix functions of all SWE-Gym tasks, then the split into dev, test and the reserves."""
    wd = Workdir(args.work)
    sums = wd.root / "SHA256SUMS"
    if sums.exists() and not args.force:
        print(f"Aufteilung liegt schon vor ({sums}); --force teilt neu auf.")
        _print_selection(Selection(**{name: wd.tasks(name) for name in (*_SPLITS, "excluded")}), wd.fixes())
        return 0
    tasks = load_swe_gym()
    if args.repos:
        if missing := sorted(set(args.repos) - {task.repo for task in tasks}):
            raise Refused(f"Nicht in SWE-Gym: {', '.join(missing)}")
        tasks = [task for task in tasks if task.repo in args.repos]
    fixes = _all_fixes(tasks, wd, args.cache, reuse=not args.force)
    try:
        selection = select_tasks(tasks, fixes, {**SPLIT_SIZES, **(args.sizes or {})})
    except ValueError as error:  # more tasks asked for than there are
        raise Refused(str(error)) from None
    write_selection(selection, wd.root)
    _print_selection(selection, fixes)
    return 0


def cmd_graphs(args: argparse.Namespace) -> int:
    """Straßennetze of the tasks of all splits, with the parse share of the patched files and build times.

    A resolver given explicitly also rebuilds the graphs that another resolver built. Without --resolver, graphs
    builds with the resolver of the existing graphs, so a resumed Jedi rebuild goes on with Jedi, and refuses graphs
    of different resolvers (Ruling 65); without any graph, with the name resolver.
    """
    wd = Workdir(args.work)
    tasks = _split_tasks(wd, _SPLITS)
    built_with = _graph_resolvers(wd, tasks)
    resolver = args.resolver or _resolver_of(built_with)
    replaced = {iid for iid, used in built_with.items() if args.resolver and used != resolver}
    todo = [task for task in tasks
            if args.force or task.instance_id in replaced or not wd.graph_file(task.instance_id).exists()]
    _fetch_commits(todo, args.cache)
    _each(build_task_graph, [(task, wd, args.cache, resolver) for task in todo], args.jobs, "graphs", args.cache)
    print(f"Straßennetze: {len(todo)} gebaut, {len(tasks) - len(todo)} schon vorhanden.")
    if replaced:
        print(f"{len(replaced)} Straßennetze mit dem Resolver {resolver} neu gebaut: Labels und Karten bauen darauf "
              f"auf, also `liniennetz labels --force` und `liniennetz maps --kind … --force` wiederholen.")
    stats = _graph_stats(wd, tasks)
    changed, parsed = sum(s["changed_py"] for s in stats), sum(s["parsed_py"] for s in stats)
    print(f"Vom Patch geänderte Python-Dateien, die sich parsen lassen: {_percent(parsed, changed)} "
          f"({parsed} von {changed})")
    if stats:
        slowest = max(stats, key=lambda s: s["seconds"])
        print(f"Bauzeit je Aufgabe: Mittel {mean(s['seconds'] for s in stats):.1f} s, "
              f"Maximum {slowest['seconds']:.1f} s ({slowest['instance_id']})")
    if jedi_built := [s for s in stats if s["resolver"] == "jedi"]:
        errors = [s.get("jedi_errors", 0) for s in jedi_built]
        print(f"Jedi-Fehler an Aufrufstellen (als unaufgelöst gezählt): {sum(errors)} in "
              f"{sum(n > 0 for n in errors)} von {len(jedi_built)} Straßennetzen")
    return 0


def cmd_labels(args: argparse.Namespace) -> int:
    """Labels of all tasks and of their ideal-map pools; with --sample, N dev tasks to check by hand.

    Saved labels are kept only while they are current (labels_current): built from the task's graph file as it is
    and from the fix functions of the task and its pool as fixes.jsonl gives them; stale ones are built anew (Ruling
    63). With --force the labels and pool labels of the targets are deleted before the build (_drop_labels), so a
    forced build that stops goes on with a new start without --force.
    """
    wd = Workdir(args.work)
    tasks = _split_tasks(wd, _SPLITS)
    targets = tasks
    if args.sample:
        dev = wd.tasks("dev")
        targets = random.Random(SEED).sample(dev, min(args.sample, len(dev)))
    _require(wd.graph_file, targets, "Straßennetze", "liniennetz graphs")
    _require_paths([wd.fixes_file, wd.pool_file], "Fix-Funktionen", "liniennetz select")
    fixes = wd.fixes()
    pools: dict[str, list[Task]] = defaultdict(list)
    for task in load_tasks_jsonl(wd.pool_file):
        pools[task.repo].append(replace(task, patch=""))  # labels need no patches; less to send to the pool

    def pool_fixes(task: Task) -> dict[str, list[str]]:
        return {other.instance_id: fixes[other.instance_id] for other in [*pools[task.repo], task]}

    if args.force:
        _drop_labels(wd, targets)
    stale = [task for task in targets if wd.labels_file(task.instance_id).exists()
             and not labels_current(wd, task.instance_id, pool_fixes(task))]
    if stale:
        print(f"{len(stale)} Labels sind veraltet (andere Fix-Funktionen oder ein anderes Straßennetz) und werden neu "
              f"gebaut.", flush=True)
    rebuilt = {task.instance_id for task in stale}
    todo = [task for task in targets
            if task.instance_id in rebuilt or not wd.labels_file(task.instance_id).exists()]
    if todo:
        jobs = [(task, pools[task.repo], pool_fixes(task), wd) for task in todo]
        _each(label_target, jobs, args.jobs, "labels", args.cache)
    if args.sample:
        _print_sample(wd, targets)
    else:
        print(f"Labels: {len(todo)} gebaut, {len(targets) - len(todo)} schon vorhanden.")
        _print_hard_shares(wd, tasks)
    return 0


def cmd_maps(args: argparse.Namespace) -> int:
    """Maps of one kind for dev, test and reserve A; then station counts and tokens of all kinds.

    K1 first checks, once, that the aider on PATH is AIDER_VERSION (Ruling 43). With --force the maps of the kind are
    deleted before the build (_drop_maps), so a forced build that stops, e.g. on an outage, goes on with a new start
    without --force.
    """
    wd = Workdir(args.work)
    tasks = _split_tasks(wd, _MAPPED_SPLITS)
    _require(wd.graph_file, tasks, "Straßennetze", "liniennetz graphs")
    if args.kind in ("K4", "K4s"):
        _require(wd.labels_file, tasks, "Labels", "liniennetz labels")
    todo = [task for task in tasks if args.force or not wd.map_file(args.kind, task.instance_id).exists()]
    if args.kind == "K1" and todo:
        _require_aider()
    if args.force:
        _drop_maps(wd, args.kind, tasks)
    if args.kind == "K3":
        llm = make_client(args.server, _protocol(args), _effort(_effort_name(args)))
        built = build_k3_maps(tasks, wd, args.cache, llm, llama_token_counter(args.server), progress=_say)
    else:
        if args.kind == "K1":
            _fetch_commits(todo, args.cache)
        jobs = [(args.kind, task, wd, args.cache, args.server) for task in todo]
        _each(build_map_file, jobs, args.jobs, f"maps {args.kind}", args.cache)
        built = len(todo)
    print(f"Karten {args.kind}: {built} gebaut, {len(tasks) - built} schon vorhanden.")
    _print_map_summary(wd, tasks)
    return 0


def cmd_coverage(args: argparse.Namespace) -> int:
    """Offline-Vortest: share of the tasks whose fix functions each kind of map covers, then of the fix functions.

    With --force the saved coverage is deleted first (Ruling 58), so a new start after a stop computes anew.
    """
    wd = Workdir(args.work)
    path = wd.root / "coverage.json"
    if path.exists() and not args.force:
        print(f"Abdeckung liegt schon vor ({path}); --force rechnet neu.")
        _print_coverage(read_json(path)["summary"])
        return 0
    tasks = _split_tasks(wd, _MAPPED_SPLITS)
    _require(wd.labels_file, tasks, "Labels", "liniennetz labels")
    if args.force and path.exists():
        path.unlink()
        print("--force: Abdeckung gelöscht, sie wird neu gerechnet; nach einem Abbruch ohne --force fortsetzen.",
              flush=True)
    pool = load_tasks_jsonl(wd.pool_file)
    times = _commit_times([*pool, *tasks], args.cache)
    count = llama_token_counter(args.server)
    rows = {}
    for done, task in enumerate(tasks, start=1):
        earlier = {p.instance_id for p in pool
                   if p.repo == task.repo and times[p.instance_id] < times[task.instance_id]}
        rows[task.instance_id] = coverage_of_task(task, wd, count, earlier)
        _progress("coverage", done, len(tasks))
    summary = {kind: _coverage_summary([row[kind] for row in rows.values() if kind in row])
               for kind in (*MAP_KINDS, PAST_MAP)}
    write_json(path, {"summary": summary, "tasks": rows})
    _print_coverage(summary)
    return 0


def cmd_check_edges(args: argparse.Namespace) -> int:
    """Jedi's check of the name graph on --sample edges (100, seeded) of every dev repo (Ruling 64), in the checkout of
    its first dev task.

    Per repo the shares of the edges that Jedi confirms (the plan's Jedi precision), contradicts or cannot resolve, the
    precision among the resolved ones, each with its counts, and the verdict of Rulings 25 and 41 (_edge_verdict);
    then the plan's mean and the overall verdict, by which runbook Step 4 decides (_overall_edge_verdict).
    """
    wd = Workdir(args.work)
    dev = _split_tasks(wd, ("dev",))
    shares, kept = [], {}
    for repo in sorted({task.repo for task in dev}):
        task = min((task for task in dev if task.repo == repo), key=lambda task: task.instance_id)
        _require(wd.graph_file, [task], "Straßennetze", "liniennetz graphs")
        root = checkout(github_url(repo), task.base_commit, args.cache)
        check = jedi_edge_check(root, wd.graph(task.instance_id), sample=args.sample)
        print(f"{repo} ({task.instance_id}): {check.sample} Kanten; "
              f"Jedi bestätigt {_counted(check.confirmed, check.sample)}, "
              f"widerspricht {_counted(check.contradicted, check.sample)}, "
              f"unaufgelöst {_counted(check.unresolved, check.sample)}; "
              f"Präzision unter aufgelösten Stellen {_counted(check.confirmed, check.resolved)}")
        kept[repo], verdict = _edge_verdict(check, task.instance_id)
        print(f"  {verdict}")
        shares.append(check.precision)
    if shares:
        print(f"Jedi-Präzision im Mittel: {mean(shares):.2f}")
        print(_overall_edge_verdict(kept))
    return 0


def cmd_probe_tools(args: argparse.Namespace) -> int:
    """Tool probe against the server, and its decode speed."""
    protocol = _protocol(args)
    meter = Meter(make_client(args.server, protocol, _effort(_effort_name(args))))
    errors: list[str] = []
    valid, total = probe_tools(meter, errors=errors)
    print(f"Gültige Werkzeugaufrufe ({protocol}): {valid} von {total}")
    if errors:
        print(f"Fehlgeschlagene Anfragen: {len(errors)} von {total}, als ungültig gezählt; die erste: {errors[0]}")
    speed = meter.completion_tokens / meter.seconds if meter.seconds else 0.0
    print(f"Tokens pro Sekunde: {speed:.1f} ({meter.completion_tokens} Tokens in {meter.seconds:.1f} s)")
    if valid < _PROBE_MIN_VALID:
        print(f"Weniger als {_PROBE_MIN_VALID} gültig: Chat-Template prüfen, dann mit --tool-protocol text "
              "wiederholen.")
    return 0


def cmd_check_determinism(args: argparse.Namespace) -> int:
    """K0 twice on the first n dev tasks (in turns over the repos), in separate folders, and their agreement.

    Pass b takes the tasks in reverse order, so that each follows other tasks than in pass a (rig-10); a line per run
    goes to stderr (Ruling 58). Like run, it holds the lock of the runs folder (_runs_locked, Ruling 69).
    """
    wd = Workdir(args.work)
    with _runs_locked(wd):
        return _check_determinism(args, wd)


def _check_determinism(args: argparse.Namespace, wd: Workdir) -> int:
    tasks = round_robin(_split_tasks(wd, ("dev",)))[: args.n]
    _require_inputs(wd, {"K0": tasks})
    check_health(args.server)
    count = llama_token_counter(args.server)
    llm = make_client(args.server, _protocol(args), _effort(_effort_name(args)))
    recorded = _run_settings(args.server, _protocol(args), _effort_name(args), count)
    ctx = {task.instance_id: load_context(wd, args.cache, task, ()) for task in tasks}
    passes = {name: wd.root / "runs" / "determinism" / name for name in ("a", "b")}
    if args.force:
        for folder in passes.values():
            shutil.rmtree(folder, ignore_errors=True)
    marker = partial(engine_marker, args.server)
    records: dict[str, list[dict]] = {name: [] for name in passes}
    for name, folder in passes.items():
        ordered = tasks if name == "a" else tasks[::-1]
        for done, task in enumerate(ordered, start=1):
            records[name] += run_condition("K0", [task], ctx, llm, folder, count, marker=marker, settings=recorded)
            _say(f"check-determinism {name}: {done}/{len(ordered)} ({task.instance_id} {records[name][-1]['status']})")
    print(f"Übereinstimmung von K0 auf {len(tasks)} Dev-Aufgaben: {agreement(records['a'], records['b']):.2f}")
    return 0


def cmd_freeze(args: argparse.Namespace) -> int:
    """Preregistration with the hashes and settings that the test runs must keep, the maps (Ruling 40) and the answer
    key (fix functions, graphs and labels, with the graphs' resolver; Ruling 63) of test and the reserves included,
    and the version of ripgrep, without which it refuses (Ruling 70)."""
    wd = Workdir(args.work)
    path = wd.preregistration_file
    if path.exists() and not args.force:
        raise Refused(f"Vorregistrierung liegt schon vor ({path}); --force schreibt sie neu.")
    _require_template()
    if (ripgrep := _ripgrep_version()) is None:
        raise Refused("Freeze verweigert: ripgrep (rg) ist nicht installiert; die Suche der Läufe braucht es (Runbook "
                      "Abschnitt 1).")
    top = _git_top()
    _require_clean(top, ignore=path)
    for given in [*args.gguf, *args.attach, *([args.engine_config] if args.engine_config else [])]:
        if not given.exists():
            raise Refused(f"Nicht gefunden: {given}")
    _require_paths([wd.tasks_file(split) for split in _FROZEN_SPLITS], "Aufgabenlisten", "liniennetz select")
    count = llama_token_counter(args.server)
    count(_COUNT_PROBE)
    props = server_props(args.server)
    print("SHA-256 der Modelldateien und Anhänge wird berechnet; bei großen Dateien dauert das Minuten.",
          file=sys.stderr, flush=True)
    meta = {"git_commit": _git(top, "rev-parse", "HEAD").stdout.strip(), "prompt_sha256": prompt_hash(),
            **{f"{split}_sha256": sha256_file(wd.tasks_file(split)) for split in _FROZEN_SPLITS},
            "model_sha256": named_sha256(args.gguf), "server_version": str(props.get("build_info") or "unbekannt"),
            "server_cmd": args.server_cmd, "tool_protocol": _protocol(args), "reasoning_effort": _effort_name(args),
            "token_counter": f"server {count.endpoint}", "primary": args.primary, "workers": str(args.workers),
            "swe_gym_revision": SWE_GYM_REVISION, "engine_error_outages": str(ENGINE_ERROR_OUTAGES),
            "ripgrep_version": ripgrep,
            **_maps_entries(wd), **_answer_key_entries(wd)}
    if props.get("model_path"):
        meta["server_model_path"] = str(props["model_path"])
    if args.engine_config:
        meta["engine_config_sha256"] = sha256_path(args.engine_config)
    if args.attach:
        meta["attachments_sha256"] = named_sha256(args.attach)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(preregistration_text(meta), encoding="utf-8")
    print(f"Vorregistrierung geschrieben: {path}")
    print(f"Jetzt committen: {_commit_preregistration(path)}")
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    """Agent runs of one condition or all, in blocks of _BLOCK tasks taken in turns over the repos.

    A finished log counts only if its run used the current prompt. On dev, logs of another prompt run again, and so do
    logs of another map text, tool protocol, reasoning effort, token counter or server model path (Ruling 71); --force
    deletes the logs of the chosen tasks and conditions first (after a change that neither shows, such as one of the
    harness). On test and the reserves a finished run is never repeated:
    run refuses --force, logs of another prompt, and logs of an earlier freeze (_require_own_runs); after a new freeze
    all runs start over in a fresh folder. There run also refuses maps (Ruling 40), fix functions, graphs or labels
    (Ruling 63), ripgrep and a serving engine (Ruling 70) other than the frozen ones. A task that took the engine down
    engine_error_outages times under a condition is logged as engine_error, a miss (Ruling 68). One run at a time per
    work directory: run holds the lock of the runs folder (_runs_locked, Ruling 69).
    """
    wd = Workdir(args.work)
    with _runs_locked(wd):
        return _run(args, wd)


def _run(args: argparse.Namespace, wd: Workdir) -> int:
    tasks = _split_tasks(wd, (args.split,))
    if args.force and args.split in _FROZEN_SPLITS:
        raise Refused(f"Start verweigert: --force gilt nur für dev; auf {args.split} wird kein fertiger Lauf "
                      f"wiederholt. Nach einem neuen Freeze starten alle Läufe von vorn: "
                      f"{_set_aside(wd.runs(args.split), 'alt')}")
    frozen = _guard(args, wd, args.split) if args.split in _FROZEN_SPLITS else None
    settings = _settings(args, frozen)
    conditions = CONDITIONS if args.condition == "all" else (args.condition,)
    members = _members(args.split, tasks, conditions)
    ordered = [task for task in round_robin(tasks) if any(task.instance_id in members[c] for c in conditions)]
    ordered = ordered if args.limit is None else ordered[: args.limit]
    chosen = {c: [task for task in ordered if task.instance_id in members[c]] for c in conditions}
    _require_inputs(wd, chosen)
    if frozen is not None:
        _require_frozen_maps(wd, frozen, args.split, conditions)
        _require_frozen_answer_key(wd, frozen, args.split)
        _require_frozen_ripgrep(frozen)
    logs = [wd.runs(args.split) / c / f"{task.instance_id}.jsonl" for c in conditions for task in chosen[c]]
    _prepare_logs(wd, args.split, logs, args.force)
    check_health(args.server)
    count = llama_token_counter(args.server)
    count(_COUNT_PROBE)
    if frozen is not None:
        _check_counter(frozen, count.endpoint)
        _check_engine(frozen, server_props(args.server))
    llm = make_client(args.server, settings.tool_protocol, _effort(settings.reasoning_effort))
    recorded = _run_settings(args.server, settings.tool_protocol, settings.reasoning_effort, count)
    marker = partial(engine_marker, args.server)
    statuses: dict[str, Counter[str]] = {condition: Counter() for condition in conditions}

    def map_kinds(task: Task) -> list[str]:
        return [c for c in conditions if c != _MAPLESS and task.instance_id in members[c]]

    blocks = [ordered[i:i + _BLOCK] for i in range(0, len(ordered), _BLOCK)]
    for number, block in enumerate(blocks, start=1):
        ctx = {task.instance_id: load_context(wd, args.cache, task, map_kinds(task)) for task in block}
        done = []
        for condition in conditions:
            if block_tasks := [task for task in block if task.instance_id in members[condition]]:
                records = run_condition(condition, block_tasks, ctx, llm, wd.runs(args.split), count,
                                        workers=settings.workers, marker=marker, settings=recorded,
                                        redo_changed=frozen is None, max_outages=settings.engine_error_outages)
                statuses[condition].update(record["status"] for record in records)
                done.append(f"{condition} {len(records)}")
        print(f"Block {number}/{len(blocks)}: {', '.join(done)}", flush=True)
    for condition in conditions:
        counts = statuses[condition]
        detail = ", ".join(f"{status} {n}" for status, n in sorted(counts.items())) or "keine"
        print(f"{condition}: {sum(counts.values())} Läufe ({detail})")
    return 0


def cmd_report(args: argparse.Namespace) -> int:
    """Report of the finished runs with the G0 verdict, to report.md and stdout.

    On test and the reserves the report is guarded like run (_guard_report, Ruling 66): the repo, the split, the logs,
    the maps and the answer key must be those of the freeze. Only logs whose run used the reported prompt (the frozen
    one, else the current one) count. On dev the others are left out and named in the metadata (run starts them
    again); on test and the reserves they, and logs of an earlier freeze, are refused. G0's basis counts every task
    of the reported splits, so each needs its labels.
    """
    wd = Workdir(args.work)
    splits = [args.split, *(["reserve_a"] if args.with_reserve and args.split != "reserve_a" else [])]
    for split in splits:
        if split in _FROZEN_SPLITS:
            _guard_report(wd, split)
    frozen = read_preregistration(wd.preregistration_file) if wd.preregistration_file.exists() else {}
    prompt = frozen.get("prompt_sha256") or prompt_hash()
    records: dict[str, list[dict]] = defaultdict(list)
    hard: dict[str, bool] = {}
    repo_of: dict[str, str] = {}
    stale: Counter[str] = Counter()
    for split in splits:
        other: list[Path] = []
        tasks = _split_tasks(wd, (split,))
        _require(wd.labels_file, tasks, "Labels", "liniennetz labels")  # G0's basis counts every task (Ruling 67)
        for task in tasks:
            hard[task.instance_id] = wd.labels(task.instance_id).hard
            logs = {c: wd.runs(split) / c / f"{task.instance_id}.jsonl" for c in CONDITIONS}
            finished = {c: log for c, log in logs.items() if RunLogger.finished(log)}
            current = {c: log for c, log in finished.items() if logged_prompt(log) == prompt}
            other += [log for c, log in finished.items() if c not in current]
            stale.update(c for c in finished if c not in current)
            if current:
                context = load_context(wd, args.cache, task, ())
                repo_of[task.instance_id] = task.repo
                for condition, log in current.items():
                    m = run_map(wd, condition, task.instance_id, context.graph, log)
                    records[condition].append(evaluate_run(logged_result(log), context.labels, context.root,
                                                           context.graph, m))
        if other and split in _FROZEN_SPLITS:
            raise _other_prompt(split, wd.runs(split), other, prompt)
    provisional = any(split in _FROZEN_SPLITS for split in splits)  # while runs are missing there
    g0, basis = _g0(records, hard, frozen.get("primary", "all"), provisional)
    text = build_report(dict(records), hard, g0, repo_of,
                        _report_meta(wd, splits, frozen, prompt, records, basis, stale), basis)
    (wd.root / "report.md").write_text(text, encoding="utf-8")
    print(text, end="")
    return 0


# --- parser -------------------------------------------------------------------------------------------------------


def _parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False, argument_default=argparse.SUPPRESS)
    common.add_argument("--work", type=Path, help="Arbeitsverzeichnis (Standard: data/phase0)")
    common.add_argument("--cache", type=Path, help="Repo-Cache, mit Jedis Cache unter jedi/ (Standard: cache)")
    common.add_argument("--server", help="Inferenzserver ohne /v1 (Standard: http://localhost:8080)")
    common.add_argument("--tool-protocol", choices=("native", "text"),
                        help="Werkzeugformat; text hüllt den Client in TextToolAdapter (Standard: native; auf test "
                             "und den Reserven aus der Vorregistrierung)")
    common.add_argument("--reasoning-effort", choices=REASONING_EFFORTS,
                        help="Denkaufwand je Anfrage; none sendet keinen (Standard: off; auf test und den Reserven aus "
                             "der Vorregistrierung)")
    common.add_argument("--jobs", type=_positive,
                        help="Prozesse für graphs, labels und maps K1/K4/K4s (Standard: min(8, CPU-Kerne))")
    parser = argparse.ArgumentParser(prog="liniennetz", parents=[common],
                                     description="Messstand Liniennetz Phase 0 (Orakel-Test).")
    commands = parser.add_subparsers(dest="command", required=True, metavar="BEFEHL")

    def command(name: str, handler: Callable[[argparse.Namespace], int], text: str,
                force: bool = False) -> argparse.ArgumentParser:
        sub = commands.add_parser(name, parents=[common], help=text, description=text)
        sub.set_defaults(handler=handler)
        if force:
            sub.add_argument("--force", action="store_true", help="vorhandene Ergebnisse neu bauen")
        return sub

    select = command("select", cmd_select, "SWE-Gym laden, Fix-Funktionen bestimmen, Aufgaben aufteilen", force=True)
    select.add_argument("--repos", type=_names, help="nur diese Repos, durch Kommas getrennt (Rauchtest)")
    select.add_argument("--sizes", type=_sizes, help="Größen der Splits, z. B. dev=3,test=6,reserve_a=1,reserve_b=1")
    graphs = command("graphs", cmd_graphs, "Straßennetze aller Aufgaben bauen", force=True)
    graphs.add_argument("--resolver", choices=("name", "jedi"),
                        help="Auflösung der Aufrufe; ausdrücklich gesetzt baut er auch Straßennetze neu, die ein "
                             "anderer Resolver gebaut hat (Standard: der Resolver der vorhandenen Straßennetze, ohne "
                             "solche name)")
    labels = command("labels", cmd_labels, "Einstiege, Fix-Funktionen und Lösungswege bestimmen", force=True)
    labels.add_argument("--sample", type=_positive, metavar="N",
                        help="N zufällige Dev-Aufgaben zur Prüfung von Hand zeigen")
    maps = command("maps", cmd_maps, "Karten einer Art für Dev, Test und Reserve A bauen", force=True)
    maps.add_argument("--kind", choices=MAP_KINDS, required=True,
                      help="Kartenart: K1 Aider, K3 LLM-Karte, K4 Orakel, K4s strenges Orakel")
    command("coverage", cmd_coverage, "Offline-Vortest: Abdeckung der Fix-Funktionen durch die Karten", force=True)
    edges = command("check-edges", cmd_check_edges, "Jedi-Präzision der Kanten in jedem Dev-Repo")
    edges.add_argument("--sample", type=_positive, default=_EDGE_SAMPLE, metavar="N",
                       help=f"Kanten je Repo (Standard: {_EDGE_SAMPLE})")
    command("probe-tools", cmd_probe_tools, "Werkzeug-Probe gegen den Server, mit Tokens pro Sekunde")
    determinism = command("check-determinism", cmd_check_determinism,
                          "K0 zweimal auf Dev-Aufgaben laufen lassen und vergleichen", force=True)
    determinism.add_argument("--n", type=_positive, default=30, help="Zahl der Dev-Aufgaben (Standard: 30)")
    freeze = command("freeze", cmd_freeze, "Vorregistrierung schreiben, vor den Testläufen", force=True)
    freeze.add_argument("--gguf", type=Path, action="append", required=True, metavar="PFAD",
                        help="Modelldatei oder -verzeichnis, mehrfach möglich")
    freeze.add_argument("--server-cmd", required=True, help="Startzeile des Servers")
    freeze.add_argument("--primary", choices=("all", "hard"), default="all",
                        help="G0 auf allen Aufgaben oder nur auf den schweren (Standard: all)")
    freeze.add_argument("--engine-config", type=Path, metavar="PFAD",
                        help="Startkonfiguration der Engine, etwa die Strata-JSON")
    freeze.add_argument("--attach", type=Path, action="append", default=[], metavar="PFAD",
                        help="Aufzeichnung der RIG, Datei oder Verzeichnis, mehrfach möglich")
    freeze.add_argument("--workers", type=_positive, default=1, help="Worker der Testläufe (Standard: 1)")
    run = command("run", cmd_run, "Agentenläufe einer Bedingung oder aller")
    run.add_argument("--split", choices=_SPLITS, required=True,
                     help="Split der Aufgaben: dev für den Piloten, test und die Reserven erst nach dem Freeze")
    run.add_argument("--condition", choices=(*CONDITIONS, "all"), required=True,
                     help="Bedingung: K0 ohne Karte, K1 Aider, K3 LLM-Karte, K4 Orakel, K4s strenges Orakel; all alle")
    run.add_argument("--limit", type=_positive, metavar="N", help="nur die ersten N Aufgaben, reihum über die Repos")
    run.add_argument("--workers", type=_positive,
                     help="parallele Läufe (Standard: 1; auf test und den Reserven aus der Vorregistrierung)")
    run.add_argument("--force", action="store_true",
                     help="nur dev: Protokolle der gewählten Aufgaben und Bedingungen löschen und neu laufen lassen, "
                          "etwa nach Änderungen an Harness oder Kartenformat (einen geänderten Prompt erkennt run "
                          "selbst); nach einem Abbruch ohne --force fortsetzen")
    report = command("report", cmd_report, "Bericht mit G0-Urteil nach report.md")
    report.add_argument("--split", choices=_SPLITS, required=True, help="auszuwertender Split")
    report.add_argument("--with-reserve", action="store_true", help="Test und Reserve A gemeinsam auswerten")
    return parser


def _names(text: str) -> list[str]:
    return [name.strip() for name in text.split(",") if name.strip()]


def _positive(text: str) -> int:
    """argparse type of the numeric options: a whole number of at least 1 (quality-6)."""
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"keine ganze Zahl: {text!r}") from None
    if value < 1:
        raise argparse.ArgumentTypeError(f"muss mindestens 1 sein, nicht {value}")
    return value


def _sizes(text: str) -> dict[str, int]:
    sizes = {}
    for item in _names(text):
        name, _, value = item.partition("=")
        if name not in _SPLITS or not value.isdigit():
            raise argparse.ArgumentTypeError(f"ungültige Größe {item!r}; erwartet z. B. dev=3,test=6")
        sizes[name] = int(value)
    return sizes


def _protocol(args: argparse.Namespace) -> str:
    return args.tool_protocol or "native"


def _effort_name(args: argparse.Namespace) -> str:
    return args.reasoning_effort or "off"


def _effort(name: str) -> str | None:
    return None if name == "none" else name


# --- run guard ----------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class _Settings:
    tool_protocol: str
    reasoning_effort: str  # as on the command line: off, low, high, xhigh or none
    workers: int
    engine_error_outages: int  # Ruling 68


def _settings(args: argparse.Namespace, frozen: dict[str, str] | None) -> _Settings:
    if frozen is None:
        return _Settings(_protocol(args), _effort_name(args), args.workers or 1, ENGINE_ERROR_OUTAGES)
    return _Settings(_frozen(frozen, "tool_protocol"), _frozen(frozen, "reasoning_effort"),
                     int(_frozen(frozen, "workers")), int(_frozen(frozen, "engine_error_outages")))


def _run_settings(server: str, tool_protocol: str, reasoning_effort: str, count: ServerTokenCounter) -> dict[str, Any]:
    """What the start event of each run records and dev compares before it keeps a finished run (Ruling 71): tool
    protocol, reasoning effort (as on the command line), the token counter's endpoint and the server's model path from
    /props, None if it gives none or the request fails; dev takes None for unknown, not for a change."""
    count(_COUNT_PROBE)  # the endpoint is known after the first count
    model_path = server_props(server).get("model_path")
    return {"tool_protocol": tool_protocol, "reasoning_effort": reasoning_effort, "token_counter": count.endpoint,
            "server_model_path": str(model_path) if model_path else None}


def _guard(args: argparse.Namespace, wd: Workdir, split: str) -> dict[str, str]:
    """Entries of the preregistration; Refused if it is missing or anything differs from the freeze.

    Checked: the split file's SHA-256, options given against their frozen values, uncommitted changes, and files
    changed since the frozen commit outside the work directory; a change in the repo is refused with the way back,
    not with a commit or a new freeze, which would start the finished runs over (_require_untouched). The maps, the
    answer key and ripgrep are checked once the inputs are there (_require_frozen_maps, _require_frozen_answer_key,
    _require_frozen_ripgrep), the token counter and the engine once the server is up (_check_counter, _check_engine).
    """
    frozen = _frozen_split(wd, split)
    given = {"tool_protocol": args.tool_protocol, "reasoning_effort": args.reasoning_effort,
             "workers": None if args.workers is None else str(args.workers)}
    if conflicts := [f"--{key.replace('_', '-')} {value} widerspricht dem eingefrorenen Wert {_frozen(frozen, key)}"
                     for key, value in given.items() if value is not None and value != _frozen(frozen, key)]:
        raise Refused(f"Start verweigert: {'; '.join(conflicts)}.")
    _require_frozen_repo(wd, frozen)
    return frozen


def _guard_report(wd: Workdir, split: str) -> dict[str, str]:
    """Entries of the preregistration; Refused unless the report on the frozen split may use the runs there (Ruling
    66): the checks of _guard but the options, then those of the logs (_require_own_runs), the maps of the conditions
    that have logs (Ruling 40) and the answer key (Ruling 63)."""
    frozen = _frozen_split(wd, split)
    _require_frozen_repo(wd, frozen)
    _require_own_runs(wd, split)
    present = [c for c in CONDITIONS if any((wd.runs(split) / c).glob("*.jsonl"))]
    _require_frozen_maps(wd, frozen, split, present)
    _require_frozen_answer_key(wd, frozen, split)
    return frozen


def _frozen_split(wd: Workdir, split: str) -> dict[str, str]:
    """Entries of the preregistration; Refused if it is missing or the split file's SHA-256 differs from the freeze."""
    if not wd.preregistration_file.exists():
        raise Refused(f"Keine Vorregistrierung ({wd.preregistration_file}): {split} läuft erst nach "
                      f"`liniennetz freeze`.")
    frozen = read_preregistration(wd.preregistration_file)
    digest, expected = sha256_file(wd.tasks_file(split)), _frozen(frozen, f"{split}_sha256")
    if digest != expected:
        raise Refused(f"SHA-256 von {wd.tasks_file(split).name} ist {digest}, eingefroren ist {expected}.")
    return frozen


def _require_frozen_repo(wd: Workdir, frozen: dict[str, str]) -> None:
    """Refused if the repo has changed since the freeze: uncommitted changes, or files changed since the frozen
    commit outside the work directory (_require_untouched, _require_unchanged)."""
    top = _git_top()
    _require_untouched(top, wd.preregistration_file)
    _require_unchanged(top, _frozen(frozen, "git_commit"), wd.root)


def _maps_entries(wd: Workdir) -> dict[str, str]:
    """Preregistration entries with the maps_sha256 of each kind of map that test and the reserves have (Ruling 40)."""
    return {_maps_key(split, kind): digest for split in _FROZEN_SPLITS for kind in MAP_KINDS
            if (digest := maps_sha256(wd, split, kind)) is not None}


def _maps_key(split: str, kind: str) -> str:
    return f"{split}_maps_{kind}_sha256"


_ANSWER_KEY = {"fixes": "Fix-Funktionen", "graphs": "Straßennetze", "labels": "Labels"}  # part -> German name


def _answer_key_entries(wd: Workdir) -> dict[str, str]:
    """Preregistration entries with the SHA-256 of the fix functions, graphs and labels of each frozen split and the
    resolver of their graphs (Ruling 63)."""
    entries = {f"{split}_{part}_sha256": digest for split in _FROZEN_SPLITS
               for part, digest in answer_key_sha256(wd, split).items()}
    resolvers = {graph_resolver(path) or "unbekannt" for split in _FROZEN_SPLITS for task in wd.tasks(split)
                 if (path := wd.graph_file(task.instance_id)).exists()}
    return {**entries, "graph_resolver": ", ".join(sorted(resolvers)) or "keine"}


def _require_frozen_answer_key(wd: Workdir, frozen: dict[str, str], split: str) -> None:
    """Refused unless fix functions, graphs and labels of split are those the freeze hashed (Ruling 63)."""
    once = "Fix-Funktionen, Straßennetze und Labels werden vor dem Freeze gebaut und danach nie neu"
    for part, digest in answer_key_sha256(wd, split).items():
        what = f"Die {_ANSWER_KEY[part]} von {split}"
        if (expected := frozen.get(f"{split}_{part}_sha256")) is None:
            raise Refused(f"Start verweigert: Die Vorregistrierung hat keinen SHA-256 der {_ANSWER_KEY[part]} von "
                          f"{split}. {once}; ein neuer Freeze startet alle Läufe von vorn.")
        if digest != expected:
            raise Refused(f"Start verweigert: {what} weichen vom Freeze ab (SHA-256 {digest}, eingefroren {expected}). "
                          f"{once}: die eingefrorenen zurückholen; ein neuer Freeze startet alle Läufe von vorn.")


def _require_frozen_maps(wd: Workdir, frozen: dict[str, str], split: str, conditions: Sequence[str]) -> None:
    """Refused unless the maps of split of each map condition are those the freeze hashed (Ruling 40)."""
    once = "Karten werden einmal vor dem Freeze gebaut und danach nie neu"
    for kind in conditions:
        if kind == _MAPLESS:
            continue
        expected, digest = frozen.get(_maps_key(split, kind)), maps_sha256(wd, split, kind)
        if expected is None:
            raise Refused(f"Start verweigert: Die Vorregistrierung hat keinen SHA-256 der Karten {kind} von {split}. "
                          f"{once}; ein neuer Freeze startet alle Läufe von vorn.")
        if digest != expected:
            raise Refused(f"Start verweigert: Die Karten {kind} von {split} weichen vom Freeze ab (SHA-256 {digest}, "
                          f"eingefroren {expected}). {once}: die eingefrorenen Karten zurückholen; ein neuer Freeze "
                          f"startet alle Läufe von vorn.")


def _prepare_logs(wd: Workdir, split: str, logs: list[Path], force: bool) -> None:
    """Deals with the existing logs among logs before a run, as cmd_run describes; stamps a frozen split's folder."""
    folder, prompt = wd.runs(split), prompt_hash()
    if split in _FROZEN_SPLITS:
        _require_own_runs(wd, split)
        if stale := stale_logs(logs, prompt):
            raise _other_prompt(split, folder, stale, prompt)
        _stamp_runs(wd, split)
    elif force:
        removed = [log for log in logs if log.exists()]
        for log in removed:
            log.unlink()
        forget_outages(folder, logs)  # an engine_error task runs again too (Ruling 68)
        print(f"--force: {len(removed)} Protokolle gelöscht, diese Läufe starten neu.", flush=True)
    elif stale := stale_logs(logs, prompt):  # run_condition deletes them
        print(f"{len(stale)} fertige Läufe entstanden mit einem anderen Prompt und starten neu.", flush=True)


@contextmanager
def _runs_locked(wd: Workdir) -> Iterator[None]:
    """Holds an exclusive lock on <work>/runs/.lock, with this process's PID in it; Refused, naming the holder's PID,
    while another process holds it (Ruling 69). The lock ends with the process, also when it is killed."""
    path = wd.root / "runs" / ".lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+", encoding="utf-8") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            f.seek(0)
            holder = f.read().strip() or "unbekannt"
            raise Refused(f"Start verweigert: Ein anderer Prozess (PID {holder}) läuft schon auf {path.parent} (Sperre "
                          f"{path}). Zwei zugleich ließen jede Aufgabe doppelt laufen und mischten die Protokolle: "
                          f"warten, bis er endet, oder ihn beenden.") from None
        f.truncate(0)
        f.write(f"{os.getpid()}\n")
        f.flush()
        yield


def _require_own_runs(wd: Workdir, split: str) -> None:
    """Refused if runs/<split> holds logs that were not made under the current preregistration.

    Before its first run there, run stamps the folder with the SHA-256 of the preregistration (_stamp_runs). Logs
    under another stamp, or without one, stem from an earlier freeze; after a new freeze all runs start over
    (runbook Step 11), so they may neither be reused nor be reported.
    """
    folder = wd.runs(split)
    if not any(folder.glob("*/*.jsonl")):
        return
    stamped = _run_stamp(wd, split)
    current = sha256_file(wd.preregistration_file) if wd.preregistration_file.exists() else None
    if stamped is None or stamped != current:
        raise Refused(f"Die Protokolle in {folder} gehören nicht zur aktuellen Vorregistrierung (Stempel "
                      f"{stamped or 'fehlt'}, Vorregistrierung {current or 'fehlt'}). Nach einem neuen Freeze starten "
                      f"alle Läufe von vorn: {_set_aside(folder, (stamped or 'alt')[:12])}")


def _run_stamp(wd: Workdir, split: str) -> str | None:
    path = wd.run_stamp_file(split)
    return path.read_text(encoding="utf-8").strip() if path.exists() else None


def _stamp_runs(wd: Workdir, split: str) -> None:
    """Stamps runs/<split> with the SHA-256 of the preregistration, unless it carries that stamp already."""
    current = sha256_file(wd.preregistration_file)
    if _run_stamp(wd, split) != current:
        path = wd.run_stamp_file(split)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(current + "\n", encoding="utf-8")


def _other_prompt(split: str, folder: Path, stale: list[Path], prompt: str) -> Refused:
    """Refusal for finished logs of a frozen split whose run used another prompt."""
    return Refused(f"{len(stale)} fertige Läufe in {folder} entstanden mit einem anderen Prompt (etwa "
                   f"{stale[0].relative_to(folder)}: {logged_prompt(stale[0])}, erwartet {prompt}). Auf {split} wird "
                   f"kein fertiger Lauf wiederholt; nach einem neuen Freeze starten alle Läufe von vorn: "
                   f"{_set_aside(folder, 'alt')}")


def _set_aside(folder: Path, tag: str) -> str:
    return f"den Ordner beiseitelegen, etwa `mv {folder} {folder}-{tag}`, dann neu starten."


def _require_aider() -> None:
    """Refused unless the aider on PATH is AIDER_VERSION: another version ranks differently (Ruling 43)."""
    install = (f"`uv tool install --python 3.12 aider-chat=={AIDER_VERSION}` (Runbook Abschnitt 1, Punkt 3), dann "
               f"`liniennetz maps --kind K1` neu starten.")
    try:
        version = aider_version()
    except (OSError, RuntimeError) as error:
        raise Refused(f"Karten K1 verweigert, Aiders Version ist nicht lesbar: {str(error).rstrip('.')}. K1 braucht "
                      f"aider {AIDER_VERSION}: {install}") from None
    if version != AIDER_VERSION:
        raise Refused(f"Karten K1 verweigert: aider {version} statt {AIDER_VERSION}; eine andere Version ordnet "
                      f"anders. {install}")


def _require_template() -> None:
    """Refused unless the system prompt renders for K0 and for a map condition (Ruling 35): a template broken in the
    dev pilot stops the freeze instead of the first test run."""
    try:
        system_prompt(_MAPLESS, None)
        system_prompt("K4", "Karte: 0 Stationen, 0 Linien")
    except ValueError as error:
        raise Refused(f"Freeze verweigert: {error}") from None


def _frozen(frozen: dict[str, str], key: str) -> str:
    if key not in frozen:
        raise Refused(f"Die Vorregistrierung hat keinen Eintrag {key}; neu einfrieren.")
    return frozen[key]


def _check_counter(frozen: dict[str, str], endpoint: str | None) -> None:
    """Refused unless the token counter uses the frozen endpoint (/tokenize or /v1/messages/count_tokens)."""
    expected = _frozen(frozen, "token_counter").removeprefix("server ")
    if urlsplit(expected).path != urlsplit(endpoint or "").path:
        raise Refused(f"Start verweigert: Der Tokenzähler nutzt {endpoint}, eingefroren ist {expected}.")


def _check_engine(frozen: dict[str, str], props: dict[str, Any]) -> None:
    """Refused unless the server's /props names the frozen model path and build info, where the freeze had them
    (Ruling 70)."""
    if (expected := frozen.get("server_model_path")) and (path := str(props.get("model_path") or "")) != expected:
        raise Refused(f"Start verweigert: Der Server lädt {path or 'kein model_path in /props'} (/props model_path), "
                      f"eingefroren ist {expected}.")
    expected = frozen.get("server_version", "unbekannt")
    if expected != "unbekannt" and (build := str(props.get("build_info") or "unbekannt")) != expected:
        raise Refused(f"Start verweigert: Der Server meldet build_info {build}, eingefroren ist {expected}.")


def _ripgrep_version() -> str | None:
    """The first line of `rg --version`, such as "ripgrep 14.1.1"; None without rg."""
    if (rg := shutil.which("rg")) is None:
        return None
    result = subprocess.run([rg, "--version"], capture_output=True, text=True)
    return result.stdout.splitlines()[0].strip() if result.returncode == 0 and result.stdout.strip() else None


def _require_frozen_ripgrep(frozen: dict[str, str]) -> None:
    """Refused without rg or with another version than the frozen one (Ruling 70)."""
    expected = _frozen(frozen, "ripgrep_version")
    if (version := _ripgrep_version()) is None:
        raise Refused(f"Start verweigert: ripgrep (rg) ist nicht installiert; eingefroren ist {expected}.")
    if version != expected:
        raise Refused(f"Start verweigert: ripgrep ist {version}, eingefroren ist {expected}.")


def _git_top() -> Path:
    result = subprocess.run(["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True)
    if result.returncode != 0:
        raise Refused(f"Kein Git-Repository im aktuellen Verzeichnis: {result.stderr.strip()}")
    return Path(result.stdout.strip())


def _git(top: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], cwd=top, capture_output=True, text=True)


def _require_clean(top: Path, ignore: Path | None = None) -> None:
    """Refused if git status shows any change, untracked files included; ignore is left out (e.g. the file to write)."""
    if changes := _uncommitted(top, ignore):
        raise Refused(f"Uncommittete Änderungen ({len(changes)}, etwa {changes[0].strip()}): erst committen.")


def _require_untouched(top: Path, preregistration: Path) -> None:
    """After the freeze: Refused if git status shows any change, untracked files included (runbook Step 8.4).

    The message names the way back instead of a commit (_AFTER_FREEZE). Only a preregistration that freeze wrote and
    that is not committed yet is to be committed, as freeze says: set aside, it would take the freeze back, after a
    harness fix even unnoticed, since the runs would go on under the old freeze. If an earlier freeze is committed,
    the message also names how to take an unwanted new freeze back (Ruling 55).
    """
    if not (changes := _uncommitted(top)):
        return
    if {change[3:] for change in changes} == {_inside(preregistration, top)}:
        back = ("" if changes[0].startswith("??")
                else f"; kein neuer Freeze gewollt: `git checkout -- {preregistration}`")
        raise Refused(f"Start verweigert: Die Vorregistrierung {preregistration} ist nicht committet. Wie `liniennetz "
                      f"freeze` sagt: `{_commit_preregistration(preregistration)}`, dann neu starten{back}.")
    raise Refused(f"Start verweigert: Uncommittete Änderungen ({len(changes)}, etwa {changes[0].strip()}). "
                  f"{_AFTER_FREEZE}")


def _uncommitted(top: Path, ignore: Path | None = None) -> list[str]:
    """Changes that git status shows, as "XY path" (porcelain), each untracked file on its own; ignore is left out."""
    inside = None if ignore is None else _inside(ignore, top)
    spec = ["--", ".", f":(exclude){inside}"] if inside else []
    fields = iter(_git(top, "status", "--porcelain", "-z", "--untracked-files=all", *spec).stdout.split("\0"))
    changes = []
    for field in fields:
        if field:
            changes.append(field)
            if {"R", "C"} & set(field[:2]):
                next(fields, None)  # -z puts the old path of a rename or copy in a field of its own
    return changes


def _commit_preregistration(path: Path) -> str:
    return f'git add {path} && git commit -m "Vorregistrierung Phase 0"'


def _require_unchanged(top: Path, commit: str, work: Path) -> None:
    """Refused if files outside work differ between commit and HEAD; the message names the way back (_AFTER_FREEZE)."""
    inside = _inside(work, top)
    spec = [".", f":(exclude){inside}"] if inside else ["."]
    diff = _git(top, "diff", "--quiet", commit, "HEAD", "--", *spec)
    if diff.returncode == 1:
        raise Refused(f"Start verweigert: Dateien außerhalb von {inside or work} haben sich seit dem eingefrorenen "
                      f"Commit {commit[:12]} geändert. {_AFTER_FREEZE}")
    if diff.returncode != 0:
        raise Refused(f"git diff {commit[:12]} HEAD fehlgeschlagen: {diff.stderr.strip()}")


def _inside(path: Path, top: Path) -> str | None:
    """path relative to top as POSIX text; None outside top."""
    try:
        return path.resolve().relative_to(top.resolve()).as_posix()
    except ValueError:
        return None


# --- helpers ------------------------------------------------------------------------------------------------------


def _all_fixes(tasks: list[Task], wd: Workdir, cache: Path, reuse: bool) -> dict[str, set[str]]:
    """Fix functions of each task, saved to fixes.jsonl, and the tasks that have any to pool.jsonl.

    Each result is appended at once; with reuse, those of an aborted earlier start are taken over.
    """
    known = {iid: set(fixes) for iid, fixes in wd.fixes().items()} if reuse and wd.fixes_file.exists() else {}
    wd.fixes_file.unlink(missing_ok=True)
    ordered = sorted(tasks, key=lambda task: (task.repo, task.instance_id))
    fixes: dict[str, set[str]] = {}
    for done, task in enumerate(ordered, start=1):
        iid = task.instance_id
        fixes[iid] = known[iid] if iid in known else task_fixes(task, cache)
        append_jsonl(wd.fixes_file, _fixes_record(task, fixes[iid]))
        _progress("select", done, len(ordered))
    write_jsonl(wd.fixes_file, [_fixes_record(task, fixes[task.instance_id]) for task in ordered])
    save_tasks_jsonl([task for task in ordered if fixes[task.instance_id]], wd.pool_file)
    return fixes


def _fixes_record(task: Task, fixes: set[str]) -> dict[str, Any]:
    return {"instance_id": task.instance_id, "repo": task.repo, "fixes": sorted(fixes)}


def _print_selection(selection: Selection, fixes: dict[str, Any]) -> None:
    reasons = Counter("keine Fix-Funktion" if not fixes[task.instance_id]
                      else f"mehr als {MAX_FIX_FUNCTIONS} Fix-Funktionen" for task in selection.excluded)
    print("Ausschlüsse je Grund:" + ("" if reasons else " keine"))
    for reason, n in sorted(reasons.items()):
        print(f"- {reason}: {n}")
    splits = [getattr(selection, name) for name in _SPLITS]
    repos = sorted({task.repo for tasks in splits for task in tasks})
    rows = [[repo, *(str(sum(task.repo == repo for task in tasks)) for tasks in splits)] for repo in repos]
    print("Aufgaben je Split und Repo:")
    print(_table(["Repo", *_SPLITS], [*rows, ["Summe", *(str(len(tasks)) for tasks in splits)]]))


def _print_hard_shares(wd: Workdir, tasks: list[Task]) -> None:
    counts: dict[str, list[int]] = defaultdict(lambda: [0, 0])  # repo -> [tasks, hard]
    for task in tasks:
        if wd.labels_file(task.instance_id).exists():
            counts[task.repo][0] += 1
            counts[task.repo][1] += wd.labels(task.instance_id).hard
    total = [sum(n for n, _ in counts.values()), sum(h for _, h in counts.values())]
    rows = [[repo, str(n), str(h), _percent(h, n, sign=False)] for repo, (n, h) in sorted(counts.items())]
    print("Anteil schwerer Fälle je Repo:")
    print(_table(["Repo", "Aufgaben", "schwer", "Anteil (%)"],
                 [*rows, ["Summe", str(total[0]), str(total[1]), _percent(total[1], total[0], sign=False)]]))


def _print_sample(wd: Workdir, tasks: list[Task]) -> None:
    for task in tasks:
        labels = wd.labels(task.instance_id)
        distance = "–" if labels.distance is None else labels.distance
        print(f"## {task.instance_id} ({task.repo})")
        print("Issue (Anfang):")
        print(_head(task.problem_statement, _ISSUE_LINES))
        print(f"Einstiege: {', '.join(labels.anchors) or '–'}")
        print(f"Fix-Funktionen: {', '.join(sorted(labels.fixes))}")
        print(f"Weg (Abstand {distance}, schwer: {'ja' if labels.hard else 'nein'}): {' > '.join(labels.route)}")
        print("Patch:")
        print(_head(task.patch, _PATCH_LINES))
        print()


def _print_map_summary(wd: Workdir, tasks: list[Task]) -> None:
    """Per kind the saved maps of tasks: how many, how many without stations (close to K0, Ruling 28), the smallest
    and the mean number of stations, the most tokens; then the sources of the K1 maps."""
    rows, sources = [], Counter()
    for kind in MAP_KINDS:
        saved = [read_json(path) for task in tasks if (path := wd.map_file(kind, task.instance_id)).exists()]
        if kind == "K1":
            sources = Counter(m.get("source", "?") for m in saved)
        counts = [len(m["stations"]) for m in saved]
        stations = [str(min(counts)), f"{mean(counts):.1f}"] if counts else ["–", "–"]
        tokens = str(max(m["tokens"] for m in saved)) if saved else "–"
        rows.append([kind, str(len(saved)), str(counts.count(0)), *stations, tokens])
    print(_table(["Karte", "Karten", "ohne Stationen", "Stationen (min)", "Stationen (Mittel)", "Tokens (max)"], rows))
    if sources:
        print("K1-Quelle: " + ", ".join(f"{source} {n}" for source, n in sorted(sources.items())))


def _drop_maps(wd: Workdir, kind: str, tasks: list[Task]) -> None:
    """maps --force: deletes the saved maps of kind of tasks, for K3 also the summaries (saved parts included) and
    selections they come from.

    Overwritten one by one instead, the maps that a forced build had not reached when it stopped would be kept by a
    new start without --force, and K3 would build the others again from the old summaries and selections.
    """
    maps = [path for task in tasks if (path := wd.map_file(kind, task.instance_id)).exists()]
    sources = [] if kind != "K3" else [*{wd.summaries_file(task.repo) for task in tasks},
                                       *{wd.summary_parts_file(task.repo) for task in tasks},
                                       *{wd.selection_file(task.repo, task.base_commit) for task in tasks}]
    for path in [*maps, *sources]:
        path.unlink(missing_ok=True)
    what = f"{len(maps)} Karten {kind}" + (" samt Zusammenfassungen und Auswahlen" if sources else "")
    print(f"--force: {what} gelöscht, sie werden neu gebaut; nach einem Abbruch ohne --force fortsetzen.", flush=True)


def _drop_labels(wd: Workdir, tasks: list[Task]) -> None:
    """labels --force: deletes the labels and pool labels of tasks, as _drop_maps does for maps (Ruling 63)."""
    labels = [path for task in tasks if (path := wd.labels_file(task.instance_id)).exists()]
    for task in tasks:
        wd.labels_file(task.instance_id).unlink(missing_ok=True)
        wd.pool_labels_file(task.instance_id).unlink(missing_ok=True)
    print(f"--force: {len(labels)} Labels samt Pool-Labels gelöscht, sie werden neu gebaut; nach einem Abbruch ohne "
          f"--force fortsetzen.", flush=True)


def _edge_verdict(check: EdgeCheck, task: str) -> tuple[bool, str]:
    """Whether the name graph stays in a repo, and the verdict line (Rulings 25 and 41).

    It stays if Jedi confirms enough of its edges, or, given at least _MIN_RESOLVED_EDGES resolved edges, enough of
    those (then both numbers go into the memo). With fewer, the evidence is too thin: a larger sample or the timed
    Jedi build decides; else the Jedi build of the checkout of task, the checked one, is timed first (Ruling 58). Each
    share comes with its counts, so a share that rounds to the target is not read as reaching it.
    """
    target = _MIN_JEDI_PRECISION
    confirmed, among = _counted(check.confirmed, check.sample), _counted(check.confirmed, check.resolved)
    timing = f"`python -m liniennetz.rig.checks time-jedi {task}` zuerst zeitlich messen, dann entscheiden."
    if check.precision >= target:
        return True, f"Namensgraph behalten: Jedi bestätigt {confirmed} ≥ {target:.2f}."
    if check.resolved < _MIN_RESOLVED_EDGES:
        return False, (f"Zu wenig Belege: {check.resolved} von mindestens {_MIN_RESOLVED_EDGES} nötigen aufgelösten "
                       f"Stellen. Größere Stichprobe ziehen (`liniennetz check-edges --sample N`) oder {timing}")
    if check.confirmed / check.resolved >= target:
        return True, (f"Namensgraph behalten: Präzision unter aufgelösten Stellen {among} ≥ {target:.2f} (Jedi "
                      f"bestätigt {check.precision:.2f}, {check.confirmed} von {check.sample}); beide Werte ins Memo.")
    return False, f"Präzision unter aufgelösten Stellen {among} unter {target:.2f}: {timing}"


def _overall_edge_verdict(kept: dict[str, bool]) -> str:
    """The name graph stays only if it stays in every repo checked (Ruling 41); kept maps a repo to its verdict."""
    dropped = [repo for repo, keep in kept.items() if not keep]
    if not dropped:
        return f"Gesamturteil: Namensgraph behalten ({len(kept)} von {len(kept)} Repos)."
    return (f"Gesamturteil: Namensgraph nicht behalten ({len(kept) - len(dropped)} von {len(kept)} Repos; nicht in "
            f"{', '.join(dropped)}). Weiter nach {'dem Urteil' if len(dropped) == 1 else 'den Urteilen'} oben.")


def use_jedi_cache(cache: Path) -> None:
    """Jedi's parso pickles go to <cache>/jedi instead of the user's cache, for the rest of this process."""
    jedi.settings.cache_directory = str((cache / "jedi").resolve())


def _coverage_summary(records: list[dict[str, Any]]) -> dict[str, Any]:
    """Tasks whose fix functions are all covered (the main number) and covered fix functions, each with its share."""
    tasks, covered = len(records), sum(record["covered"] for record in records)
    fixes, covered_fixes = (sum(record[key] for record in records) for key in ("fixes", "covered_fixes"))
    return {"tasks": tasks, "covered": covered, "share": covered / tasks if tasks else None,
            "fixes": fixes, "covered_fixes": covered_fixes, "fix_share": covered_fixes / fixes if fixes else None}


def _print_coverage(summary: dict[str, dict[str, Any]]) -> None:
    """The share of tasks first (Ruling 34), then that of fix functions: "–" if the summary predates the ruling."""
    rows = []
    for kind, s in summary.items():
        by_task = [str(s["tasks"]), str(s["covered"]), _percent(s["covered"], s["tasks"], sign=False)]
        by_fix = (["–"] * 3 if "fixes" not in s
                  else [str(s["fixes"]), str(s["covered_fixes"]), _percent(s["covered_fixes"], s["fixes"], sign=False)])
        rows.append([kind, *by_task, *by_fix])
    print(_table(["Karte", "Aufgaben", "abgedeckt", "Anteil (%)", "Fix-Funktionen", "davon abgedeckt",
                  "Anteil Fix-Funktionen (%)"], rows))


def _members(split: str, tasks: list[Task], conditions: Sequence[str]) -> dict[str, set[str]]:
    """Instance ids each condition runs on: on test, K0 and K4s only on their subsamples; otherwise all."""
    def chosen(condition: str) -> list[Task]:
        if split != "test" or condition not in _SUBSAMPLES:
            return tasks
        return subsample(tasks, min(_SUBSAMPLES[condition], len(tasks)))
    return {condition: {task.instance_id for task in chosen(condition)} for condition in conditions}


def _require_inputs(wd: Workdir, by_condition: dict[str, list[Task]]) -> None:
    """Refused unless graphs, labels and the maps of the map conditions exist for the tasks to run."""
    tasks = list({task.instance_id: task for tasks in by_condition.values() for task in tasks}.values())
    _require(wd.graph_file, tasks, "Straßennetze", "liniennetz graphs")
    _require(wd.labels_file, tasks, "Labels", "liniennetz labels")
    for condition, condition_tasks in by_condition.items():
        if condition != _MAPLESS:
            _require(partial(wd.map_file, condition), condition_tasks, f"Karten {condition}",
                     f"liniennetz maps --kind {condition}")


def _require(path_of: Callable[[str], Path], tasks: list[Task], what: str, step: str) -> None:
    if missing := [task.instance_id for task in tasks if not path_of(task.instance_id).exists()]:
        raise Refused(f"{what} fehlen für {len(missing)} von {len(tasks)} Aufgaben, etwa {missing[0]}; zuerst "
                      f"`{step}`.")


def _require_paths(paths: list[Path], what: str, step: str) -> None:
    if missing := [path for path in paths if not path.exists()]:
        raise Refused(f"{what} fehlen, etwa {missing[0]}; zuerst `{step}`.")


def _split_tasks(wd: Workdir, splits: Sequence[str]) -> list[Task]:
    _require_paths([wd.tasks_file(split) for split in splits], "Aufgabenlisten", "liniennetz select")
    return [task for split in splits for task in wd.tasks(split)]


def _fetch_commits(tasks: list[Task], cache: Path) -> None:
    """Clones missing mirrors and fetches missing commits one after another, before checkouts in parallel."""
    for repo, commit in sorted({(task.repo, task.base_commit) for task in tasks}):
        commit_time(github_url(repo), commit, cache)


def _commit_times(tasks: list[Task], cache: Path) -> dict[str, int]:
    times = {(repo, commit): commit_time(github_url(repo), commit, cache)
             for repo, commit in sorted({(task.repo, task.base_commit) for task in tasks})}
    return {task.instance_id: times[task.repo, task.base_commit] for task in tasks}


def _each(fn: Callable[..., Any], calls: list[tuple], jobs: int, label: str, cache: Path) -> None:
    """fn(*args) for each args of calls, in a pool of jobs processes if jobs > 1; progress goes to stderr.

    The pool's processes start afresh, so they too point Jedi's cache below cache (use_jedi_cache).
    """
    if jobs <= 1 or len(calls) <= 1:
        for done, call in enumerate(calls, start=1):
            fn(*call)
            _progress(label, done, len(calls))
        return
    pool = ProcessPoolExecutor(max_workers=jobs, initializer=use_jedi_cache, initargs=(cache,))
    try:
        futures = [pool.submit(fn, *call) for call in calls]
        for done, future in enumerate(as_completed(futures), start=1):
            future.result()
            _progress(label, done, len(futures))
    finally:
        pool.shutdown(wait=True, cancel_futures=True)


def _say(line: str) -> None:
    """A progress line to stderr, at once."""
    print(line, file=sys.stderr, flush=True)


def _progress(label: str, done: int, total: int) -> None:
    if done == total or done % max(1, total // 20) == 0:
        print(f"{label}: {done}/{total}", file=sys.stderr, flush=True)


def _graph_resolvers(wd: Workdir, tasks: list[Task]) -> dict[str, str | None]:
    """The resolver of each saved graph of tasks: as its file names it (Ruling 65), for an older file as its last
    build stats name it; None if neither does."""
    stats = {s["instance_id"]: s["resolver"] for s in _graph_stats(wd, tasks)}
    return {task.instance_id: graph_resolver(path) or stats.get(task.instance_id)
            for task in tasks if (path := wd.graph_file(task.instance_id)).exists()}


def _resolver_of(built_with: dict[str, str | None]) -> str:
    """The one resolver of the saved graphs, name without any; Refused if they come from different resolvers."""
    used = Counter(resolver or "unbekannt" for resolver in built_with.values())
    if len(used) > 1:
        mix = ", ".join(f"{resolver} {n}" for resolver, n in sorted(used.items()))
        raise Refused(f"Die Straßennetze stammen von verschiedenen Resolvern ({mix}). Mit `liniennetz graphs "
                      f"--resolver jedi` oder `--resolver name` alle mit einem Resolver bauen, danach `liniennetz "
                      f"labels` und die Karten mit --force.")
    only = next(iter(used), "unbekannt")
    return "name" if only == "unbekannt" else only


def _graph_stats(wd: Workdir, tasks: list[Task]) -> list[dict]:
    """The last build stats of each task that has some."""
    records = read_jsonl(wd.graph_stats_file) if wd.graph_stats_file.exists() else []
    last = {record["instance_id"]: record for record in records}
    return [last[task.instance_id] for task in tasks if task.instance_id in last]


def _g0(records: dict[str, list[dict]], hard: dict[str, bool], primary: str,
        frozen: bool) -> tuple[G0Result | None, G0Basis]:
    """G0 on the tasks that K1, K3 and K4 all ran, and its basis among the tasks of hard (all reported tasks; with
    primary hard, only the hard ones). On a frozen split the verdict is provisional while any of these lacks a run.

    No verdict without a hard task among the common ones.
    """
    hits = {c: {record["instance_id"]: record["acc5"] for record in records.get(c, ())} for c in _G0_CONDITIONS}
    hard_only = primary == "hard"
    tasks = sorted(iid for iid, is_hard in hard.items() if is_hard or not hard_only)
    common = [iid for iid in tasks if all(iid in hits[c] for c in _G0_CONDITIONS)]
    missing = {c: sum(iid not in hits[c] for iid in tasks) for c in _G0_CONDITIONS}
    basis = G0Basis(len(common), len(tasks), missing, frozen and any(missing.values()), hard_only)
    mask = [hard[iid] for iid in common]  # all True with primary hard: G0 decides on the hard cases alone
    if not any(mask):
        return None, basis
    k4, k1, k3 = ([hits[c][iid] for iid in common] for c in ("K4", "K1", "K3"))
    return g0_decision(k4, k1, k3, mask), basis


def _report_meta(wd: Workdir, splits: list[str], frozen: dict[str, str], prompt: str, records: dict[str, list[dict]],
                 basis: G0Basis, stale: Counter[str]) -> dict[str, str]:
    """Metadata of the report: the preregistration and the commit the report ran on (report_git_commit; without a
    preregistration, git_commit), prompt (the hash of the prompt that the evaluated runs used), the split hashes of
    the files, the G0 basis, the sources of the K1 maps and the logs of another prompt that were left out."""
    meta = {**frozen, "report_git_commit": _current_commit()} if frozen else {"git_commit": _current_commit()}
    meta["prompt_sha256"] = prompt
    if stale:
        meta["stale_logs"] = (", ".join(f"{c} {n}" for c, n in sorted(stale.items()))
                              + " (anderer Prompt, nicht ausgewertet; `liniennetz run` startet sie neu)")
    limit = frozen.get("engine_error_outages", str(ENGINE_ERROR_OUTAGES))
    if engine_errors := Counter(c for c, runs in records.items() for run in runs if run["status"] == ENGINE_ERROR):
        meta["engine_errors"] = (", ".join(f"{c} {n}" for c, n in sorted(engine_errors.items()))
                                 + f" (Aufgabe brachte die Engine {limit}-mal zu Fall; als Fehltreffer gezählt)")
    for split in splits:
        meta[f"{split}_sha256"] = sha256_file(wd.tasks_file(split))
    meta |= {"splits": "+".join(splits), "g0_basis": f"{basis.tasks} gemeinsame Aufgaben von K1, K3 und K4"
                                                     + (", nur schwere Fälle" if basis.hard_only else "")}
    k1_maps = [wd.map_file("K1", record["instance_id"]) for record in records.get("K1", ())]
    if sources := Counter(read_json(path).get("source", "?") for path in k1_maps if path.exists()):
        meta["k1_source"] = ", ".join(f"{source} {n}" for source, n in sorted(sources.items()))
    return meta


def _current_commit() -> str:
    result = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True)
    return result.stdout.strip() if result.returncode == 0 else "unbekannt"


def _percent(part: int, whole: int, sign: bool = True) -> str:
    if not whole:
        return "–"
    return f"{100 * part / whole:.1f}" + (" %" if sign else "")


def _counted(part: int, whole: int) -> str:
    """Share part/whole with two decimals and its counts, e.g. "0.80 (39 von 49)"; "–" for the share of nothing."""
    return f"{part / whole:.2f} ({part} von {whole})" if whole else f"– ({part} von {whole})"


def _head(text: str, lines: int) -> str:
    """The first lines of text, indented, and how many more there are."""
    rows = text.splitlines()
    shown = rows[:lines] + ([f"… ({len(rows) - lines} weitere Zeilen)"] if len(rows) > lines else [])
    return "\n".join(f"  {row}" for row in shown)


def _table(header: Sequence[str], rows: Sequence[Sequence[str]]) -> str:
    align = ["---", *["---:"] * (len(header) - 1)]
    return "\n".join("| " + " | ".join(cells) + " |" for cells in [header, align, *rows])
