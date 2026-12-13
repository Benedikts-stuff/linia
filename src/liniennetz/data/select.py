"""Eligible tasks, their split into dev, test and two reserves stratified by repo, and SHA-256 sums."""

from __future__ import annotations

import hashlib
import random
from collections import defaultdict
from dataclasses import dataclass, fields
from pathlib import Path

from liniennetz.config import MAX_FIX_FUNCTIONS, SEED, SPLIT_SIZES
from liniennetz.data.tasks import Task, save_tasks_jsonl

_SPLITS = ("dev", "test", "reserve_a", "reserve_b")  # drawn in this order, each from what is left


@dataclass(frozen=True)
class Selection:
    """The four splits and the tasks excluded beforehand, each sorted by (repo, instance_id)."""

    dev: list[Task]
    test: list[Task]
    reserve_a: list[Task]
    reserve_b: list[Task]
    excluded: list[Task]


def eligible(fixes: set[str]) -> bool:
    """Acc@5 is reachable: at least one and at most MAX_FIX_FUNCTIONS fix functions."""
    return 1 <= len(fixes) <= MAX_FIX_FUNCTIONS


def select_tasks(tasks: list[Task], fixes: dict[str, set[str]], sizes: dict[str, int] = SPLIT_SIZES,
                 seed: int = SEED) -> Selection:
    """Splits the eligible tasks into the four splits; the other tasks are excluded.

    fixes maps each instance_id to its fix functions. The result depends on the tasks and the
    seed, not on the order of tasks.
    """
    excluded = sorted((task for task in tasks if not eligible(fixes[task.instance_id])), key=_order)
    pool = _shuffled_by_repo([task for task in tasks if eligible(fixes[task.instance_id])], seed)
    return Selection(**{name: _draw(pool, sizes[name]) for name in _SPLITS}, excluded=excluded)


def subsample(tasks: list[Task], n: int, seed: int = SEED) -> list[Task]:
    """n of the tasks, stratified by repo as in select_tasks, sorted by (repo, instance_id)."""
    return _draw(_shuffled_by_repo(tasks, seed), n)


def allocate(eligible_by_repo: dict[str, list[Task]], n: int) -> dict[str, int]:
    """How many of n tasks each repo gives.

    Each repo gets n // number of repos; the rest goes one each to the repos with the most tasks
    (ties by name). What a repo lacks goes round-robin, repos alphabetically, to the repos with
    tasks left. Raises ValueError if n is negative or more than all repos have.
    """
    available = {repo: len(eligible_by_repo[repo]) for repo in sorted(eligible_by_repo)}
    if not 0 <= n <= (total := sum(available.values())):
        raise ValueError(f"Kann nicht {n} von {total} verfügbaren Aufgaben ziehen.")
    if not available:
        return {}
    quota, rest = divmod(n, len(available))
    wanted = dict.fromkeys(available, quota)
    for repo in sorted(available, key=lambda repo: (-available[repo], repo))[:rest]:
        wanted[repo] += 1
    counts = {repo: min(wanted[repo], available[repo]) for repo in available}
    missing = n - sum(counts.values())
    while missing:
        for repo in available:
            if missing and counts[repo] < available[repo]:
                counts[repo] += 1
                missing -= 1
    return counts


def write_selection(sel: Selection, outdir: Path) -> None:
    """Each list of sel as <name>.jsonl in outdir, and their SHA256SUMS as sha256sum writes it."""
    outdir.mkdir(parents=True, exist_ok=True)
    for field in fields(sel):
        save_tasks_jsonl(getattr(sel, field.name), outdir / f"{field.name}.jsonl")
    names = sorted(f"{field.name}.jsonl" for field in fields(sel))  # as in sha256sum *.jsonl
    sums = (f"{hashlib.sha256((outdir / name).read_bytes()).hexdigest()}  {name}\n" for name in names)
    (outdir / "SHA256SUMS").write_text("".join(sums), encoding="utf-8", newline="\n")


def _shuffled_by_repo(tasks: list[Task], seed: int) -> dict[str, list[Task]]:
    """Tasks per repo, repos alphabetically, each list sorted by instance_id.

    The lists are then shuffled in this order with a single Random(seed).
    """
    by_repo: dict[str, list[Task]] = defaultdict(list)
    for task in sorted(tasks, key=_order):
        by_repo[task.repo].append(task)
    rng = random.Random(seed)
    for repo_tasks in by_repo.values():
        rng.shuffle(repo_tasks)
    return dict(by_repo)


def _draw(pool: dict[str, list[Task]], n: int) -> list[Task]:
    """Removes n tasks from the front of the pool's lists, as allocate divides them."""
    drawn: list[Task] = []
    for repo, count in allocate(pool, n).items():
        drawn += pool[repo][:count]
        del pool[repo][:count]
    return sorted(drawn, key=_order)


def _order(task: Task) -> tuple[str, str]:
    return task.repo, task.instance_id
