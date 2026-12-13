from __future__ import annotations

import json
from dataclasses import asdict, dataclass, fields
from pathlib import Path

from liniennetz import config


@dataclass(frozen=True)
class Task:
    """One SWE-Gym task: repo at base_commit, issue text and gold patch."""

    instance_id: str
    repo: str
    base_commit: str
    problem_statement: str
    patch: str


def save_tasks_jsonl(tasks: list[Task], path: Path) -> None:
    """Write one JSON object per line, ASCII-escaped with "\\n" endings.

    The same tasks give the same bytes on every platform, so SHA-256 sums can be re-checked.
    """
    with path.open("w", encoding="utf-8", newline="\n") as f:
        for task in tasks:
            f.write(json.dumps(asdict(task)) + "\n")


def load_tasks_jsonl(path: Path) -> list[Task]:
    with path.open(encoding="utf-8") as f:
        return [Task(**json.loads(line)) for line in f]


def load_swe_gym(split: str = "train") -> list[Task]:
    """All tasks of one SWE-Gym split from Hugging Face at SWE_GYM_REVISION; other dataset columns are dropped."""
    import datasets  # slow import (pyarrow, pandas), only needed here

    names = [field.name for field in fields(Task)]
    rows = datasets.load_dataset(config.SWE_GYM_DATASET, split=split, revision=config.SWE_GYM_REVISION)
    return [Task(**{name: row[name] for name in names}) for row in rows]
