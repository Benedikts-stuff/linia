"""What the CLI, the runbook checks (rig.checks) and the report share: the refusal, the defaults of the common
options, Jedi's cache folder and the format of tables and shares."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from pathlib import Path

import jedi

DEFAULT_WORK = Path("data/phase0")
DEFAULT_CACHE = Path("cache")
DEFAULT_SERVER = "http://localhost:8080"


class Refused(Exception):
    """A step does not start or stops early; the message says why and what to do."""


def use_jedi_cache(cache: Path) -> None:
    """Jedi's parso pickles go to <cache>/jedi instead of the user's cache, for the rest of this process."""
    jedi.settings.cache_directory = str((cache / "jedi").resolve())


def markdown_table(header: Sequence[str], rows: Iterable[Sequence[str]]) -> str:
    """A Markdown table: the first column aligned left, the others right."""
    align = ["---", *["---:"] * (len(header) - 1)]
    return "\n".join("| " + " | ".join(cells) + " |" for cells in [header, align, *rows])


def percent(part: int, whole: int, sign: bool = True) -> str:
    """part of whole in percent with one decimal, with " %" if sign; "–" for a share of nothing."""
    if not whole:
        return "–"
    return f"{100 * part / whole:.1f}" + (" %" if sign else "")
