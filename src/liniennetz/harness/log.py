"""JSONL protocol of a run: one JSON object per event, appended line by line."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


class RunLogger:
    """Appends the events of one run to path, one line {"kind": kind, **data} each; creates missing folders."""

    def __init__(self, path: Path) -> None:
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)

    def event(self, kind: str, **data: Any) -> None:
        line = json.dumps({"kind": kind, **data})  # ASCII escapes write even lone surrogates, unlike UTF-8
        with self.path.open("a", encoding="utf-8") as f:
            f.write(line + "\n")

    @staticmethod
    def finished(path: Path) -> bool:
        """Whether the log at path holds an event of kind "result"; a cut-off line counts as no event."""
        try:
            with path.open(encoding="utf-8", errors="replace") as f:
                return any(_kind(line) == "result" for line in f)
        except FileNotFoundError:
            return False


def _kind(line: str) -> Any:
    """Kind of the event on line; None for a line that is no JSON object."""
    try:
        event = json.loads(line)
    except json.JSONDecodeError:
        return None
    return event.get("kind") if isinstance(event, dict) else None
