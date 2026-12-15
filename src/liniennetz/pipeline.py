"""Runs of the conditions, the tool probe, the preregistration, and the work directory of the Phase 0 runbook.

The builders below (fixes, graphs, labels, maps, coverage) each handle one task and save their result, so every
runbook step can be resumed; the CLI runs them, those for graphs, labels and maps K1/K4/K4s in a process pool.
"""

from __future__ import annotations

import fcntl
import functools
import hashlib
import json
import os
import re
import subprocess
import threading
import time
import urllib.error
import urllib.request
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from liniennetz.config import CI_LEVEL, G0_FULL, G0_HARD, G0_REDUCED, G0_STOP, MAPLESS, MIN_SURVIVAL
from liniennetz.data.repos import checkout, commit_time, github_url, show_file
from liniennetz.data.tasks import Task, load_tasks_jsonl
from liniennetz.eval.answer import canonical_list
from liniennetz.eval.metrics import acc_at_k, file_acc_at_k
from liniennetz.graph.build import build_graph
from liniennetz.graph.model import CodeGraph
from liniennetz.harness.agent import RunConfig, RunResult, prompt_hash, run_task
from liniennetz.harness.llm import (LLMClient, LLMReply, OpenAIClient, ServerDown, TextToolAdapter,
                                    llama_token_counter, tool_choice_kwargs)
from liniennetz.harness.log import RunLogger
from liniennetz.harness.position import PositionTracker
from liniennetz.harness.tools import Toolbox
from liniennetz.labels.gold import fix_functions, touched_files
from liniennetz.labels.routes import TaskLabels, label_task
from liniennetz.maps.aider_map import pagerank_scores, ranking_scores, run_aider_ranking
from liniennetz.maps.llm_map import LLMMapStats, llm_scores, summarize_files, summary_paths
from liniennetz.maps.model import StationMap, build_map
from liniennetz.maps.oracle import covered_by, fix_balls, oracle_scores
from liniennetz.maps.project import bucket_commits, survival
from liniennetz.tokens import TokenCounter

MAP_KINDS = ("K1", "K3", "K4", "K4s")
PAST_MAP = "K4-Vergangenheit"  # K4 fed only by tasks with an earlier base commit (Offline-Vortest)
_PROBE_REQUEST = "Suche nach dem Text compute_total mit dem Werkzeug suche."
_PROBE_TOOL = "suche"
_HTTP_TIMEOUT = 10.0  # seconds for /health and /props
_ENTRY = re.compile(r"- (\w+): (.*)")
_RESOLVER_HEAD = re.compile(r'\{"resolver": (?:null|"(\w+)")')  # how CodeGraph.to_json begins
_AIDER_RANKING = "RepoMap.get_ranked_tags"  # K1 from aider's own ranking (Ruling 23)
_PAGERANK = "pagerank_scores"  # PageRank on the Straßennetz, for a task without aider's ranking (Ruling 32)
_CODE_ROOT = Path(__file__).resolve().parent  # inside the liniennetz checkout
_CODE_PATHS = (":(top)src", ":(top)pyproject.toml", ":(top)uv.lock")  # the measurement code, as git pathspecs
OUTAGES = "outages.jsonl"  # in a run folder, next to the condition folders: one record per outage (Ruling 68)
ENGINE_ERROR = "engine_error"


@dataclass(frozen=True)
class TaskContext:
    """What a run of one task needs: its work tree, Straßennetz, labels and the maps of the map conditions."""

    root: Path
    graph: CodeGraph
    labels: TaskLabels
    maps: dict[str, StationMap]


# --- runs ---------------------------------------------------------------------------------------------------------


def evaluate_run(result: RunResult, labels: TaskLabels, root: Path, graph: CodeGraph,
                 station_map: StationMap | None = None) -> dict:
    """Record of a run for the report: canonical answer, Acc@1/5/10 and Datei-Acc@5 against labels.fixes, costs.

    station_map is the map the run saw (None in K0): a bare station id in the answer names its station's function
    (Ruling 59). A status other than ok gives False for every Acc.
    """
    answer = canonical_list(list(result.answer), str(root.resolve()), graph, station_map=station_map)
    fixes = set(labels.fixes)
    ok = result.status == "ok"
    return {"instance_id": result.instance_id, "condition": result.condition, "status": result.status,
            "answer": answer, "acc1": ok and acc_at_k(answer, fixes, 1), "acc5": ok and acc_at_k(answer, fixes, 5),
            "acc10": ok and acc_at_k(answer, fixes, 10), "facc5": ok and file_acc_at_k(answer, fixes, 5),
            "tokens": result.prompt_tokens + result.completion_tokens, "steps": result.steps,
            "seconds": result.seconds, "map_calls": result.map_calls}


def run_condition(condition: str, tasks: list[Task], ctx: dict[str, TaskContext], llm: LLMClient, outdir: Path,
                  count: TokenCounter, limit: int | None = None, workers: int = 1,
                  marker: Callable[[], str | None] | None = None, settings: Mapping[str, Any] | None = None,
                  redo_changed: bool = True, max_outages: int | None = None) -> list[dict]:
    """Evaluated records of condition on the first limit tasks (all without limit), in the order of tasks.

    Logs go to outdir/<condition>/<instance_id>.jsonl. The start event of a run names the liniennetz code it ran with
    (code_version), the SHA-256 of its map text (Ruling 35) and the entries of settings, such as the tool protocol,
    the reasoning effort, the token counter and the server's model path (Ruling 71). A log of these tasks is kept only
    if it is finished and its run used the current prompt (prompt_sha256 of its start event equals prompt_hash()) and,
    with redo_changed (dev), also the current map text and settings; any other is deleted first, so after an abort, a
    prompt change or a change of map or settings the task starts afresh, while a kept log gives its result without a
    new run. A setting that is None (unknown, such as the model path after a failed GET /props) in the current
    settings or in the log's start event is no change; a log whose start event lacks the setting still differs.
    Without redo_changed (test and the reserves, where a finished run is never repeated and the freeze keeps maps and
    settings) only the prompt counts. ServerDown deletes the log of its task, is recorded in outdir/OUTAGES and
    passes on, naming the task, the condition and the how-manieth outage of the two it is; with workers > 1 (threads)
    the tasks not yet started are cancelled. With max_outages, a task that has had that many outages under condition
    gets a log with status engine_error instead of a run, which counts as a miss (Ruling 68). With marker, marker() is
    read before and after each run: two values that are not None and differ mean that the engine restarted during the
    task, which counts as ServerDown.
    """
    folder = outdir / condition
    chosen = tasks if limit is None else tasks[:limit]
    prompt, meta = prompt_hash(), {**code_version(), **(settings or {})}
    outages = _Outages(outdir / OUTAGES, max_outages)
    for task in chosen:
        log = folder / f"{task.instance_id}.jsonl"
        wanted: dict[str, Any] = {"prompt_sha256": prompt}
        if redo_changed:
            context = ctx[task.instance_id]
            wanted |= {"map_sha256": map_sha256(_map_of(condition, context), context.graph), **(settings or {})}
        if log.exists() and not (RunLogger.finished(log) and _started_with(log, wanted, set(settings or {}))):
            log.unlink()

    def one(task: Task) -> dict:
        return _run_one(condition, task, ctx[task.instance_id], llm, folder / f"{task.instance_id}.jsonl", count,
                        marker, meta, outages)

    if workers <= 1:
        return [one(task) for task in chosen]
    pool = ThreadPoolExecutor(max_workers=workers)
    try:
        futures = [pool.submit(one, task) for task in chosen]
        return [future.result() for future in futures]
    finally:
        pool.shutdown(wait=True, cancel_futures=True)


def _started_with(log: Path, wanted: Mapping[str, Any], unknowable: Collection[str] = ()) -> bool:
    """Whether the start event of log has each entry of wanted. A key of unknowable counts as equal when its value is
    None in wanted or recorded as None in the start event (Ruling 71: "when known")."""
    start = logged_start(log)

    def same(key: str, value: Any) -> bool:
        if key in unknowable and (value is None or (key in start and start[key] is None)):
            return True
        return start.get(key) == value

    return all(same(key, value) for key, value in wanted.items())


def _map_of(condition: str, context: TaskContext) -> StationMap | None:
    return None if condition == MAPLESS else context.maps[condition]


class _Outages:
    """The outages per task and condition that path records (Ruling 68); limit is max_outages of run_condition."""

    def __init__(self, path: Path, limit: int | None) -> None:
        self._path, self._limit, self._lock = path, limit, threading.Lock()
        records = read_jsonl(path) if path.exists() else []
        self._counts = Counter((record["instance_id"], record["condition"]) for record in records)

    def count(self, iid: str, condition: str) -> int:
        return self._counts[iid, condition]

    def exhausted(self, iid: str, condition: str) -> bool:
        return self._limit is not None and self.count(iid, condition) >= self._limit

    def record(self, iid: str, condition: str, error: ServerDown) -> int:
        """Appends the outage of task iid under condition; returns how many it has had now."""
        with self._lock:
            append_jsonl(self._path, {"instance_id": iid, "condition": condition, "error": str(error)})
            self._counts[iid, condition] += 1
            return self._counts[iid, condition]


def forget_outages(outdir: Path, logs: Collection[Path]) -> None:
    """Deletes the outages recorded in outdir/OUTAGES for the task and condition of each of logs."""
    path = outdir / OUTAGES
    if path.exists():
        pairs = {(log.stem, log.parent.name) for log in logs}
        write_jsonl(path, [record for record in read_jsonl(path)
                           if (record["instance_id"], record["condition"]) not in pairs])


def _run_one(condition: str, task: Task, context: TaskContext, llm: LLMClient, log: Path, count: TokenCounter,
             marker: Callable[[], str | None] | None, meta: dict[str, Any], outages: _Outages) -> dict:
    m = _map_of(condition, context)
    iid = task.instance_id
    if RunLogger.finished(log):
        result = logged_result(log)
    elif outages.exhausted(iid, condition):
        outages_so_far = outages.count(iid, condition)
        result = _log_engine_error(task, condition, map_sha256(m, context.graph), log, meta, outages_so_far)
    else:
        box = Toolbox(context.root, context.graph, m, None if m is None else PositionTracker(context.graph, m))
        map_text = None if m is None else m.to_text(context.graph)
        before = marker() if marker else None
        try:
            result = run_task(task, box, map_text, llm, RunLogger(log), RunConfig(condition), count, meta)
            after = marker() if marker else None
            if before is not None and after is not None and before != after:
                raise ServerDown("Engine während der Aufgabe neu gestartet")
        except ServerDown as error:
            log.unlink(missing_ok=True)
            n = outages.record(iid, condition, error)
            raise ServerDown(f"Aufgabe {iid}, Bedingung {condition} ({n}. Ausfall): {error}") from error
    return evaluate_run(result, context.labels, context.root, context.graph, m)


def _log_engine_error(task: Task, condition: str, map_digest: str | None, log: Path, meta: dict[str, Any],
                      outages: int) -> RunResult:
    """Log of a run that does not start because its task took the engine down outages times (Ruling 68): the start
    event that run_task would write, an engine_error event and a result with status engine_error."""
    logger = RunLogger(log)
    logger.event("start", instance_id=task.instance_id, condition=condition, prompt_sha256=prompt_hash(),
                 map_sha256=map_digest, **meta)
    logger.event(ENGINE_ERROR, outages=outages)
    result = RunResult(task.instance_id, condition, (), ENGINE_ERROR, 0, 0, 0, 0, 0.0)
    logger.event("result", **result.to_json())
    return result


def code_version(root: Path = _CODE_ROOT) -> dict[str, Any]:
    """git_commit (HEAD) and git_dirty (git status shows changes to the measurement code: src/, pyproject.toml or
    uv.lock, untracked files included) of the git checkout at root, by default the one this code lies in; both None
    outside a git checkout. Changes elsewhere, such as notes under docs/, leave git_dirty False.

    Read once per process and root: the code that runs is the code imported at the start, even if the checkout
    changes during a long run.
    """
    commit, dirty = _git_state(root.resolve())
    return {"git_commit": commit, "git_dirty": dirty}


@functools.cache
def _git_state(root: Path) -> tuple[str | None, bool | None]:
    try:
        head = subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"], capture_output=True, text=True)
        status = subprocess.run(["git", "-C", str(root), "--no-optional-locks", "status", "--porcelain", "--",
                                 *_CODE_PATHS], capture_output=True, text=True)
    except OSError:  # git is not installed
        return None, None
    if head.returncode != 0 or status.returncode != 0:
        return None, None
    return head.stdout.strip(), bool(status.stdout.strip())


def logged_result(log: Path) -> RunResult:
    """Result of a finished log: its last complete event of kind result."""
    for line in reversed(log.read_text(encoding="utf-8", errors="replace").splitlines()):
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue  # a cut-off line
        if isinstance(event, dict) and event.get("kind") == "result":
            return RunResult.from_json(event)
    raise ValueError(f"{log} enthält kein Ergebnis.")


def logged_start(log: Path) -> dict[str, Any]:
    """The start event that opens log (run_task writes it first); {} without one."""
    with log.open(encoding="utf-8", errors="replace") as f:
        first = f.readline()
    try:
        event = json.loads(first)
    except json.JSONDecodeError:
        return {}
    return event if isinstance(event, dict) and event.get("kind") == "start" else {}


def logged_prompt(log: Path) -> str | None:
    """prompt_sha256 of the start event that opens log; None without one."""
    return logged_start(log).get("prompt_sha256")


def map_sha256(m: StationMap | None, graph: CodeGraph) -> str | None:
    """SHA-256 of the text of m on graph, as the start event of a run with m names it; None without a map."""
    return None if m is None else hashlib.sha256(m.to_text(graph).encode("utf-8")).hexdigest()


def run_map(wd: Workdir, condition: str, iid: str, graph: CodeGraph, log: Path) -> StationMap | None:
    """The map of condition that the run of log on task iid saw: the map file while its text on graph has the
    map_sha256 of the log's start event (Ruling 59); None for K0, without a map file and after the map changed."""
    if condition == MAPLESS or not (path := wd.map_file(condition, iid)).exists():
        return None
    m = StationMap.from_json(read_json(path))
    return m if map_sha256(m, graph) == logged_start(log).get("map_sha256") else None


def stale_logs(logs: Iterable[Path], prompt: str) -> list[Path]:
    """The finished logs among logs whose run used another prompt than the one with hash prompt."""
    return [log for log in logs if log.exists() and logged_prompt(log) != prompt and RunLogger.finished(log)]


def round_robin(tasks: list[Task]) -> list[Task]:
    """tasks in turns over the repos: the first task of each repo, repos alphabetically, then the second, …

    Within a repo the tasks go by instance_id, so the first n tasks spread evenly over the repos.
    """
    by_repo: dict[str, list[Task]] = {}
    for task in sorted(tasks, key=lambda t: (t.repo, t.instance_id)):
        by_repo.setdefault(task.repo, []).append(task)
    queues = list(by_repo.values())
    return [queue[i] for i in range(max(map(len, queues), default=0)) for queue in queues if i < len(queue)]


def load_context(wd: Workdir, cache: Path, task: Task, kinds: Iterable[str]) -> TaskContext:
    """Context of task from the work directory, with the maps of kinds; checks the work tree out if needed."""
    iid = task.instance_id
    return TaskContext(root=checkout(github_url(task.repo), task.base_commit, cache), graph=wd.graph(iid),
                       labels=wd.labels(iid), maps={kind: wd.map(kind, iid) for kind in kinds})


# --- server -------------------------------------------------------------------------------------------------------


def probe_tools(llm: LLMClient, n: int = 20, errors: list[str] | None = None) -> tuple[int, int]:
    """Valid and total answers to n times the fixed request to call suche, with only suche's schema offered.

    Valid is exactly one call of suche whose arguments are a JSON object with the key text. As in the agent loop, a
    failed call (such as an HTTP 400 or 500 of a server that cannot handle the tool format) is no crash but an
    invalid answer, whose error text is appended to errors if given; ServerDown passes on.
    """
    tools = [_tool_schema(_PROBE_TOOL)]
    messages = [{"role": "user", "content": _PROBE_REQUEST}]
    valid = 0
    for _ in range(n):
        try:
            reply = llm.chat(messages, tools=tools)
        except ServerDown:
            raise
        except Exception as error:
            if errors is not None:
                errors.append(f"{type(error).__name__}: {error}")
            continue
        if _valid_probe(reply):
            valid += 1
    return valid, n


def _tool_schema(name: str) -> dict:
    box = Toolbox(Path("."), CodeGraph({}, {}), None, None)
    return next(schema for schema in box.schemas() if schema["function"]["name"] == name)


def _valid_probe(reply: LLMReply) -> bool:
    if len(reply.tool_calls) != 1 or reply.tool_calls[0].name != _PROBE_TOOL:
        return False
    try:
        arguments = json.loads(reply.tool_calls[0].arguments)
    except (TypeError, json.JSONDecodeError):
        return False
    return isinstance(arguments, dict) and "text" in arguments


class Meter:
    """LLMClient that passes each call on to llm and sums the seconds and tokens of the calls."""

    def __init__(self, llm: LLMClient) -> None:
        self._llm = llm
        self.seconds = 0.0
        self.prompt_tokens = self.completion_tokens = 0

    def chat(self, messages: list[dict], tools: list[dict] | None = None, max_tokens: int = 1024,
             tool_choice: str | None = None) -> LLMReply:
        start = time.perf_counter()
        reply = self._llm.chat(messages, tools=tools, max_tokens=max_tokens, **tool_choice_kwargs(tool_choice))
        self.seconds += time.perf_counter() - start
        self.prompt_tokens += reply.prompt_tokens
        self.completion_tokens += reply.completion_tokens
        return reply


def make_client(server: str, tool_protocol: str = "native", reasoning_effort: str | None = "off") -> LLMClient:
    """Client of the server (without /v1); with the text protocol wrapped in TextToolAdapter."""
    client = OpenAIClient(f"{server}/v1", reasoning_effort=reasoning_effort)
    return TextToolAdapter(client) if tool_protocol == "text" else client


def check_health(server: str) -> None:
    """Raises ServerDown unless GET /health answers 200 and does not report the engine as not loaded."""
    url = f"{server}/health"
    try:
        with urllib.request.urlopen(url, timeout=_HTTP_TIMEOUT) as response:
            status, body = response.status, response.read()
    except urllib.error.HTTPError as error:
        error.close()
        raise ServerDown(f"GET {url}: HTTP {error.code}") from error
    except OSError as error:
        raise ServerDown(f"GET {url}: {error}") from error
    if status != 200:
        raise ServerDown(f"GET {url}: HTTP {status}")
    try:
        health = json.loads(body)
    except ValueError:
        return  # a server without a JSON health answer
    if isinstance(health, dict) and health.get("loaded") is False:
        # With the JSON body: without it Strata answers /load with HTTP 415 (rig-6).
        raise ServerDown(f"Engine nicht geladen: `curl -s -X POST -H 'Content-Type: application/json' -d '{{}}' "
                         f"{server}/load`")


def server_props(server: str) -> dict[str, Any]:
    """JSON object of GET /props; {} if the server has none."""
    try:
        with urllib.request.urlopen(f"{server}/props", timeout=_HTTP_TIMEOUT) as response:
            props = json.load(response)
    except urllib.error.HTTPError as error:
        error.close()
        return {}
    except (OSError, ValueError):
        return {}
    return props if isinstance(props, dict) else {}


# --- agreement and preregistration ----------------------------------------------------------------------------------


def agreement(a: list[dict], b: list[dict]) -> float:
    """Share of the common instance ids on which both runs agree in Acc@5 and in the first five answers.

    Raises ValueError without common instance ids.
    """
    first = {record["instance_id"]: record for record in a}
    second = {record["instance_id"]: record for record in b}
    if not (common := first.keys() & second.keys()):
        raise ValueError("Keine gemeinsamen Aufgaben; die Übereinstimmung ist nicht definiert.")
    same = sum(first[i]["acc5"] == second[i]["acc5"] and first[i]["answer"][:5] == second[i]["answer"][:5]
               for i in common)
    return same / len(common)


def preregistration_text(meta: dict[str, str]) -> str:
    """Markdown of the preregistration: a heading, the entries "- key: value" sorted by key, then the G0 rule."""
    rule = [
        f"Primärmetrik ist Acc@5 auf Funktionsebene. Δ ist K4 − K1 in Prozentpunkten auf denselben Aufgaben, mit "
        f"gepaartem {round(CI_LEVEL * 100)}-%-Bootstrap-Intervall.",
        "",
        f"- weiter: Δ ≥ {G0_FULL:g}, Intervall über 0 und K4 vor K3.",
        f"- weiter-angepasst: {G0_REDUCED:g} ≤ Δ < {G0_FULL:g}, Intervall über 0 und K4 vor K3; oder Δ auf "
        f"schweren Fällen ≥ {G0_HARD:g}, Intervall über 0 und K4 vor K3.",
        f"- stopp: Δ < {G0_STOP:g} und Δ auf schweren Fällen < 10.",
        "- grauzone: sonst. Dann laufen K1, K3 und K4 auf Reserve A, und G0 wird einmal mit allen Daten neu "
        "entschieden; bleibt es Grauzone, gilt stopp.",
        "",
        "Mit primary: hard entscheidet G0 mit denselben Schwellen nur auf den schweren Fällen.",
    ]
    entries = [f"- {key}: {meta[key]}" for key in sorted(meta)]
    return "\n".join(["# Vorregistrierung Liniennetz Phase 0", "", *entries, "", "## Entscheidungsregel G0", "",
                      *rule]) + "\n"


def read_preregistration(path: Path) -> dict[str, str]:
    """Entries of a file that preregistration_text wrote."""
    entries: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("## "):
            break
        if match := _ENTRY.fullmatch(line):
            entries[match[1]] = match[2]
    return entries


def sha256_file(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def sha256_path(path: Path) -> str:
    """SHA-256 of a file; of a directory, sha256_listing of all its files."""
    if not path.is_dir():
        return sha256_file(path)
    return sha256_listing(path, (Path(folder, name) for folder, _, names in os.walk(path) for name in names))


def sha256_listing(base: Path, files: Iterable[Path]) -> str:
    """SHA-256 of the lines "<path relative to base>  <SHA-256>" of files.

    The lines are sorted by path, paths are POSIX, and each line ends with "\\n". So a file that moves changes it, as
    one that changes does.
    """
    names = sorted(path.relative_to(base).as_posix() for path in files)
    listing = "".join(f"{name}  {sha256_file(base / name)}\n" for name in names)
    return hashlib.sha256(listing.encode("utf-8")).hexdigest()


def maps_sha256(wd: Workdir, split: str, kind: str) -> str | None:
    """sha256_listing of the maps of kind of the tasks of split, relative to the work directory; None without any.

    The freeze records it for the frozen splits, and run on them compares it (Ruling 40).
    """
    files = [path for task in wd.tasks(split) if (path := wd.map_file(kind, task.instance_id)).exists()]
    return sha256_listing(wd.root, files) if files else None


def answer_key_sha256(wd: Workdir, split: str) -> dict[str, str]:
    """SHA-256 of the answer key of the tasks of split (Ruling 63): of their fix functions in fixes.jsonl (fixes), of
    their graph files (graphs) and of their label and pool-label files (labels), each over what there is.

    The freeze records them for the frozen splits, and run and report on them compare them.
    """
    return {"fixes": split_fixes_sha256(wd, split), "graphs": graphs_sha256(wd, split),
            "labels": labels_sha256(wd, split)}


def split_fixes_sha256(wd: Workdir, split: str) -> str:
    """fixes_sha256 of the fix functions that fixes.jsonl gives the tasks of split."""
    fixes = wd.fixes() if wd.fixes_file.exists() else {}
    return fixes_sha256({task.instance_id: fixes[task.instance_id] for task in wd.tasks(split)
                         if task.instance_id in fixes})


def graphs_sha256(wd: Workdir, split: str) -> str:
    """sha256_listing of the graph files of the tasks of split, relative to the work directory."""
    return sha256_listing(wd.root, _existing(wd.graph_file(task.instance_id) for task in wd.tasks(split)))


def labels_sha256(wd: Workdir, split: str) -> str:
    """sha256_listing of the label and pool-label files of the tasks of split, relative to the work directory."""
    files = (path for task in wd.tasks(split)
             for path in (wd.labels_file(task.instance_id), wd.pool_labels_file(task.instance_id)))
    return sha256_listing(wd.root, _existing(files))


def _existing(paths: Iterable[Path]) -> list[Path]:
    return [path for path in paths if path.exists()]


def named_sha256(paths: list[Path]) -> str:
    """"<name>=<sha256_path>" per path, sorted by name, joined by ", "."""
    named = sorted((path.resolve().name, sha256_path(path)) for path in paths)
    return ", ".join(f"{name}={digest}" for name, digest in named)


# --- work directory ------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Workdir:
    """Files of the runbook below root, by default data/phase0."""

    root: Path

    def tasks_file(self, split: str) -> Path:
        return self.root / f"{split}.jsonl"

    def tasks(self, split: str) -> list[Task]:
        return load_tasks_jsonl(self.tasks_file(split))

    @property
    def fixes_file(self) -> Path:
        return self.root / "fixes.jsonl"

    def fixes(self) -> dict[str, list[str]]:
        return {record["instance_id"]: record["fixes"] for record in read_jsonl(self.fixes_file)}

    @property
    def pool_file(self) -> Path:
        return self.root / "pool.jsonl"

    def graph_file(self, iid: str) -> Path:
        return self.root / "graphs" / f"{iid}.json"

    def graph(self, iid: str) -> CodeGraph:
        return CodeGraph.from_json(read_json(self.graph_file(iid)))

    @property
    def graph_stats_file(self) -> Path:
        return self.root / "graphs" / "stats.jsonl"

    def labels_file(self, iid: str) -> Path:
        return self.root / "labels" / f"{iid}.json"

    def labels(self, iid: str) -> TaskLabels:
        return TaskLabels.from_json(read_json(self.labels_file(iid)))

    def pool_labels_file(self, iid: str) -> Path:
        return self.root / "labels" / f"{iid}.pool.jsonl"

    def pool_labels(self, iid: str) -> list[TaskLabels]:
        return [TaskLabels.from_json(record) for record in read_jsonl(self.pool_labels_file(iid))]

    def map_file(self, kind: str, iid: str) -> Path:
        return self.root / "maps" / kind / f"{iid}.json"

    def map(self, kind: str, iid: str) -> StationMap:
        return StationMap.from_json(read_json(self.map_file(kind, iid)))

    def build_file(self, kind: str) -> Path:
        return self.root / "maps" / kind / "build.jsonl"

    def summaries_file(self, repo: str) -> Path:
        return self.root / "maps" / "K3" / "summaries" / f"{_slug(repo)}.json"

    def summary_parts_file(self, repo: str) -> Path:
        """The summaries of a K3 build that has not summed up all files yet, one record per file (Ruling 58)."""
        return self.root / "maps" / "K3" / "summaries" / f"{_slug(repo)}.parts.jsonl"

    def selection_file(self, repo: str, commit: str) -> Path:
        return self.root / "maps" / "K3" / "selections" / f"{_slug(repo)}@{commit[:12]}.json"

    def runs(self, split: str) -> Path:
        return self.root / "runs" / split

    def run_stamp_file(self, split: str) -> Path:
        """SHA-256 of the preregistration under which the logs of a frozen split were made."""
        return self.runs(split) / "preregistration.sha256"

    @property
    def preregistration_file(self) -> Path:
        return self.root / "preregistration.md"


def _slug(repo: str) -> str:
    return repo.replace("/", "__")


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, data: Any) -> None:
    """Writes data via a temporary file, so path never exists half written."""
    _write_text(path, json.dumps(data))


def read_jsonl(path: Path) -> list[Any]:
    """Records of a JSONL file; lines cut off by an aborted append_jsonl are left out."""
    records = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            records.append(json.loads(line))
        except json.JSONDecodeError:
            continue  # blank or cut off
    return records


def write_jsonl(path: Path, records: list[Any]) -> None:
    _write_text(path, "".join(json.dumps(record) + "\n" for record in records))


def append_jsonl(path: Path, record: Any) -> None:
    """Appends one line under an exclusive lock, so processes of a pool may write to the same file.

    A line cut off by an aborted earlier append first gets its line break, so that it spoils no other record.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        if size := f.seek(0, os.SEEK_END):
            f.seek(size - 1)
            if f.read(1) != b"\n":
                f.write(b"\n")
        f.write(json.dumps(record).encode() + b"\n")


def _write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(path.name + ".partial")
    partial.write_text(text, encoding="utf-8")
    os.replace(partial, path)


# --- builders, one task each ---------------------------------------------------------------------------------------


def graph_resolver(path: Path) -> str | None:
    """The resolver that the graph file at path names (Ruling 65), read from its first bytes without parsing the
    graph; None for a file written before the graphs named their resolver."""
    with path.open(encoding="utf-8") as f:
        match = _RESOLVER_HEAD.match(f.read(64))
    return match[1] if match else None


def task_fixes(task: Task, cache: Path) -> set[str]:
    """Fix functions of task: its patch read against the touched Python files at its base commit.

    Raises CommitNotFound for a base commit the remote does not have, and RuntimeError if git fails otherwise (the
    remote out of reach, a broken mirror), so a task never looks as if it had fewer fix functions or none.
    """
    url = github_url(task.repo)
    commit_time(url, task.base_commit, cache)  # clones the mirror and fetches the commit, or raises
    sources = {path: text for path in sorted(touched_files(task.patch)) if path.endswith(".py")
               if (text := show_file(url, task.base_commit, path, cache)) is not None}
    return fix_functions(task.patch, sources)


def build_task_graph(task: Task, wd: Workdir, cache: Path, resolver: str) -> None:
    """Saves the Straßennetz of task and appends its build stats to graphs/stats.jsonl.

    The stats hold the seconds of build_graph, nodes, edges, skipped files, the call sites at which Jedi raised
    (jedi_errors, Ruling 62), and the Python files the patch changes (changed_py) and how many of them parse
    (parsed_py). They are written before the graph, so a saved graph always has its stats; the graph names its
    resolver itself (Ruling 65).
    """
    root = checkout(github_url(task.repo), task.base_commit, cache)
    start = time.perf_counter()
    graph = build_graph(root, resolver)
    seconds = time.perf_counter() - start
    skipped = set(graph.skipped_files)
    changed = [path for path in sorted(touched_files(task.patch)) if path.endswith(".py") and (root / path).is_file()]
    append_jsonl(wd.graph_stats_file, {
        "instance_id": task.instance_id, "resolver": resolver, "seconds": round(seconds, 3), "nodes": len(graph.nodes),
        "edges": sum(map(len, graph.edges.values())), "skipped": len(skipped), "jedi_errors": graph.jedi_errors,
        "changed_py": len(changed),
        "parsed_py": sum(path not in skipped for path in changed)})
    write_json(wd.graph_file(task.instance_id), graph.to_json())


def label_target(task: Task, pool: list[Task], fixes: dict[str, list[str]], wd: Workdir) -> None:
    """Saves the labels of task and of each pool task, all in task's Straßennetz.

    pool holds the tasks that may feed task's ideal map (those of its repo with fix functions); fixes maps their
    instance ids, task's included, to their fix functions. The pool labels are written first, so saved labels of
    task always have their pool. The labels of task also hold what they were built from (Ruling 63): the SHA-256 of
    the graph file (graph_sha256) and of fixes (fixes_sha256), which labels_current compares.
    """
    graph_file = wd.graph_file(task.instance_id)
    graph_sha256 = sha256_file(graph_file)
    graph = CodeGraph.from_json(read_json(graph_file))
    pool_labels = [label_task(p.instance_id, p.repo, p.problem_statement, set(fixes[p.instance_id]), graph)
                   for p in pool]
    target = label_task(task.instance_id, task.repo, task.problem_statement, set(fixes[task.instance_id]), graph)
    write_jsonl(wd.pool_labels_file(task.instance_id), [labels.to_json() for labels in pool_labels])
    write_json(wd.labels_file(task.instance_id),
               {**target.to_json(), "graph_sha256": graph_sha256, "fixes_sha256": fixes_sha256(fixes)})


def labels_current(wd: Workdir, iid: str, fixes: dict[str, list[str]]) -> bool:
    """Whether the saved labels of task iid were built from its graph file as it is now and from fixes, the fix
    functions of the task and of its pool as fixes.jsonl gives them now (Ruling 63); False without labels."""
    path = wd.labels_file(iid)
    if not path.exists():
        return False
    saved = read_json(path)
    return (saved.get("graph_sha256") == sha256_file(wd.graph_file(iid))
            and saved.get("fixes_sha256") == fixes_sha256(fixes))


def fixes_sha256(fixes: dict[str, list[str]]) -> str:
    """SHA-256 of fix functions per instance id, independent of the order of either."""
    canonical = json.dumps({iid: sorted(functions) for iid, functions in sorted(fixes.items())})
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def build_map_file(kind: str, task: Task, wd: Workdir, cache: Path, server: str) -> None:
    """Saves the K1, K4 or K4s map of task with its tokens, and appends its build record to maps/<kind>/build.jsonl.

    The map text is cut to the budget with the server's token counter. A K1 map also names its source, the aider
    version and the ranking behind it (Rulings 23 and 32); its build record also the error that left it to PageRank.
    """
    count = llama_token_counter(server)
    iid = task.instance_id
    graph = wd.graph(iid)
    start = time.perf_counter()
    if kind == "K1":
        scores, info = k1_scores(checkout(github_url(task.repo), task.base_commit, cache), graph)
    elif kind in ("K4", "K4s"):
        scores, info = oracle_scores(wd.labels(iid), wd.pool_labels(iid), strict=kind == "K4s"), {}
    else:
        raise ValueError(f"Kartenart {kind} wird hier nicht gebaut; erlaubt sind K1, K4 und K4s.")
    m = build_map(kind, scores, graph, count)
    seconds = time.perf_counter() - start
    tokens = count(m.to_text(graph))
    append_jsonl(wd.build_file(kind), {"step": "map", "instance_id": iid, "seconds": round(seconds, 3),
                                       "stations": len(m.stations), "tokens": tokens, **info})
    saved = {key: info[key] for key in ("source", "aider_version", "ranking") if key in info}
    write_json(wd.map_file(kind, iid), {**m.to_json(), "tokens": tokens, **saved})


def k1_scores(root: Path, graph: CodeGraph) -> tuple[dict[str, float], dict[str, Any]]:
    """Scores of aider's own repo-map ranking of the work tree at root (Ruling 23), and their info.

    The ranking runs once. If it fails, or names no non-test function of graph, PageRank stands in for this task
    (Ruling 32). info holds source (aider or pagerank), aider_version (None if the ranking failed), ranking (the
    method behind the scores) and error (why PageRank stands in, else None).
    """
    try:
        ranking = run_aider_ranking(root)
    except (RuntimeError, OSError) as failure:  # OSError: aider or its interpreter is missing
        version, error = None, str(failure)
    else:
        if scores := ranking_scores(ranking.tags, graph):
            return scores, {"source": "aider", "aider_version": ranking.version, "ranking": _AIDER_RANKING,
                            "error": None}
        version, error = ranking.version, "Aiders Rangfolge nennt keine Nicht-Test-Funktion des Straßennetzes."
    return pagerank_scores(graph), {"source": "pagerank", "aider_version": version, "ranking": _PAGERANK,
                                    "error": error}


def build_k3_maps(tasks: list[Task], wd: Workdir, cache: Path, llm: LLMClient, count: TokenCounter,
                  progress: Callable[[str], None] | None = None) -> int:
    """Saves the K3 maps of tasks that have none, repo by repo; returns how many it built.

    Per repo the model sums up the files once, at the middle commit of the base commits of the repo's tasks, and
    picks stations once per time bucket of these commits (bucket_commits), at the bucket's reference commit. A task
    gets the stations of its bucket, projected onto its graph; if less than MIN_SURVIVAL of them survive (none of an
    empty pick, Ruling 28), the model picks anew for this task from the same summaries. Summaries and picks are saved,
    each summary at once (Ruling 58), so a new start reuses them; to build anew, delete them with the maps (maps
    --force does). progress gets a line per summed-up file and per map.
    """
    report = progress or (lambda line: None)
    todo = {task.instance_id for task in tasks if not wd.map_file("K3", task.instance_id).exists()}
    built = 0
    for repo in sorted({task.repo for task in tasks if task.instance_id in todo}):
        repo_tasks = sorted((task for task in tasks if task.repo == repo), key=lambda task: task.instance_id)
        builder = _K3Repo(repo, repo_tasks, wd, cache, llm, count, report)
        for task in (task for task in repo_tasks if task.instance_id in todo):
            builder.build(task)
            built += 1
            report(f"maps K3: {built}/{len(todo)} ({task.instance_id})")
    return built


class _K3Repo:
    """K3 maps of the tasks of one repo; see build_k3_maps."""

    def __init__(self, repo: str, tasks: list[Task], wd: Workdir, cache: Path, llm: LLMClient,
                 count: TokenCounter, report: Callable[[str], None]) -> None:
        self._repo, self._wd, self._cache, self._llm, self._count = repo, wd, cache, llm, count
        self._report = report
        self._url = github_url(repo)
        self._task_at = {task.base_commit: task for task in tasks}  # one task per commit, for that commit's graph
        times = {commit: commit_time(self._url, commit, cache) for commit in sorted(self._task_at)}
        self._reference = bucket_commits(times)
        self._middle = next(iter(bucket_commits(times, 1).values()))  # one bucket: its reference is the middle
        self._summaries: dict[str, str] | None = None
        self._picks: dict[str, dict[str, float]] = {}

    def build(self, task: Task) -> None:
        scores = self._pick(self._reference[task.base_commit])
        graph = self._wd.graph(task.instance_id)
        start = time.perf_counter()
        kept = survival(scores, graph)
        record: dict[str, Any] = {"step": "map", "instance_id": task.instance_id, "survival": kept,
                                  "reselected": kept < MIN_SURVIVAL}
        if kept < MIN_SURVIVAL:
            root = checkout(self._url, task.base_commit, self._cache)
            scores, stats = llm_scores(root, graph, self._llm, self._count, self._summary())
            record["llm"] = asdict(stats)
        m = build_map("K3", scores, graph, self._count)
        tokens = self._count(m.to_text(graph))
        record |= {"seconds": round(time.perf_counter() - start, 3), "stations": len(m.stations), "tokens": tokens}
        append_jsonl(self._wd.build_file("K3"), record)
        write_json(self._wd.map_file("K3", task.instance_id), {**m.to_json(), "tokens": tokens})

    def _summary(self) -> dict[str, str]:
        if self._summaries is None:
            path = self._wd.summaries_file(self._repo)
            saved = read_json(path) if path.exists() else None
            if saved is not None and saved["commit"] == self._middle:
                self._summaries = saved["summaries"]
            else:
                self._summaries = self._summarize(path)
        return self._summaries

    def _summarize(self, path: Path) -> dict[str, str]:
        """Summaries at the middle commit, saved to path; those of an earlier start that stopped come from the parts
        file, and each new one goes there at once, until all are saved."""
        root, graph = self._tree(self._middle)
        parts = self._wd.summary_parts_file(self._repo)
        records = read_jsonl(parts) if parts.exists() else []
        done = {record["path"]: record["summary"] for record in records if record["commit"] == self._middle}
        total, summed = len(summary_paths(graph)), len(done)

        def keep(file: str, summary: str) -> None:
            nonlocal summed
            append_jsonl(parts, {"commit": self._middle, "path": file, "summary": summary})
            summed += 1
            self._report(f"K3 {self._repo}: Datei {summed}/{total} zusammengefasst")

        meter, start = Meter(self._llm), time.perf_counter()
        summaries = summarize_files(root, graph, meter, self._count, done=done, on_summary=keep)
        stats = LLMMapStats(time.perf_counter() - start, meter.prompt_tokens, meter.completion_tokens,
                            len(summaries))
        self._save("summaries", self._middle, path, stats, {"summaries": summaries})
        parts.unlink(missing_ok=True)
        return summaries

    def _pick(self, reference: str) -> dict[str, float]:
        if reference not in self._picks:
            path = self._wd.selection_file(self._repo, reference)
            if path.exists():
                self._picks[reference] = read_json(path)["scores"]
            else:
                root, graph = self._tree(reference)
                scores, stats = llm_scores(root, graph, self._llm, self._count, self._summary())
                self._save("selection", reference, path, stats, {"scores": scores})
                self._picks[reference] = scores
        return self._picks[reference]

    def _save(self, step: str, commit: str, path: Path, stats: LLMMapStats, data: dict[str, Any]) -> None:
        head = {"repo": self._repo, "commit": commit, **asdict(stats)}
        append_jsonl(self._wd.build_file("K3"), {"step": step, **head})
        write_json(path, {**head, **data})

    def _tree(self, commit: str) -> tuple[Path, CodeGraph]:
        return checkout(self._url, commit, self._cache), self._wd.graph(self._task_at[commit].instance_id)


def coverage_of_task(task: Task, wd: Workdir, count: TokenCounter, earlier: set[str]) -> dict[str, dict[str, Any]]:
    """How the saved maps of task cover its fix functions, and the K4 map fed only by the pool tasks in earlier.

    Per map kind: covered (whether the map covers every fix function, as oracle.coverage), fixes (their number) and
    covered_fixes (how many of them it covers, Ruling 34). Map kinds without a saved map are left out; the K4 map from
    earlier tasks is built here, under the same budget. The fix functions' balls are searched once for all maps.
    """
    iid = task.instance_id
    graph, target = wd.graph(iid), wd.labels(iid)
    maps = {kind: wd.map(kind, iid) for kind in MAP_KINDS if wd.map_file(kind, iid).exists()}
    maps[PAST_MAP] = build_map("K4", oracle_scores(target, wd.pool_labels(iid), allowed_ids=earlier), graph, count)
    fixes = set(target.fixes)
    balls = fix_balls(graph, fixes)
    found = {kind: covered_by(m, balls) for kind, m in maps.items()}
    return {kind: {"covered": covered == fixes, "fixes": len(fixes), "covered_fixes": len(covered)}
            for kind, covered in found.items()}
