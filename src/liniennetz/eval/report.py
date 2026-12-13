"""Markdown report of the runs: result tables, Acc@5 per repo, the G0 block and the metadata."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from liniennetz.config import CI_LEVEL, CONDITIONS
from liniennetz.eval.gate import G0Result, hit_counts
from liniennetz.eval.stats import mcnemar_exact

_COLUMNS = ("Bedingung", "n", "Acc@1", "Acc@5", "Acc@10", "Datei-Acc@5", "Tokens (Mittel)", "Schritte (Mittel)",
            "Sekunden (Mittel)", "Kartennutzung")
_SHARES = ("acc1", "acc5", "acc10", "facc5")  # record keys of the four Acc columns
_MEANS = (("tokens", ".0f"), ("steps", ".1f"), ("seconds", ".1f"))  # record key and format of the mean columns
_MCNEMAR_PAIRS = (("K4", "K1"), ("K4", "K3"))
_PAIRED = (("K4s", "K4"), ("K0", "K1"))  # conditions on a subsample of test, against their partner (Ruling 67)
_PROVISIONAL = "vorläufig: nicht jede Aufgabe hat fertige Läufe von K1, K3 und K4"
_INTERVAL = f"{round(CI_LEVEL * 100)}-%-Intervall"
_LEGEND = "Acc@k, Datei-Acc@5 und Kartennutzung in Prozent; Tokens, Schritte und Sekunden gemittelt über die Läufe."
_NONE = "–"
_EMPTY = "keine Angaben"

_Records = Mapping[str, list[dict[str, Any]]]


@dataclass(frozen=True)
class G0Basis:
    """The tasks G0 rests on (Ruling 67): tasks of total, the tasks of the reported splits (with hard_only, the hard
    ones); per condition K1, K3 and K4 how many of these lack a finished run; and whether the verdict is provisional,
    on a frozen split while runs are missing."""

    tasks: int
    total: int
    missing: dict[str, int]
    provisional: bool
    hard_only: bool = False


def build_report(records: dict[str, list[dict]], hard: dict[str, bool], g0: G0Result | None,
                 repo_of: dict[str, str] | None = None, meta: dict[str, str] | None = None,
                 basis: G0Basis | None = None) -> str:
    """Markdown report of the evaluated runs of each condition.

    Sections in this order: the result table on all tasks, the same table on the hard tasks (hard maps each
    instance id to whether it is hard), Acc@5 per repo (repo_of maps instance ids to repos), the G0 block, and the
    metadata sorted by key. The G0 block has the verdict (marked provisional as basis says), the tasks it rests on,
    the differences with two decimals and their hits, the exact McNemar p-values of K4 against K1 and against K3,
    and the paired lines K4s − K4 and K0 − K1, each pair on its common tasks. Shares are in percent with one
    decimal, conditions in the order of CONDITIONS; a section without data says so. Raises ValueError if hard or a
    given repo_of lacks a task of records.
    """
    _require(records, hard, "Die Angabe schwer")
    if repo_of is not None:
        _require(records, repo_of, "Das Repo")
    order = _conditions(records)
    hard_records = {c: [run for run in records[c] if hard[run["instance_id"]]] for c in order}
    sections = [
        "# Bericht", _LEGEND,
        "## Alle Aufgaben", _results(records, order),
        "## Schwere Fälle", _results(hard_records, order),
        "## Acc@5 nach Repo", _EMPTY if repo_of is None else _by_repo(records, order, repo_of),
        "## G0", _g0_block(g0, records, basis),
        "## Metadaten", _metadata(meta),
    ]
    return "\n\n".join(sections) + "\n"


def _results(records: _Records, order: list[str]) -> str:
    return _table(_COLUMNS, [_result_row(c, records[c]) for c in order])


def _result_row(condition: str, runs: list[dict[str, Any]]) -> list[str]:
    if not runs:
        return [condition, "0", *[_NONE] * (len(_COLUMNS) - 2)]
    shares = [_percent([run[key] for run in runs]) for key in _SHARES]
    means = [format(_mean([run[key] for run in runs]), spec) for key, spec in _MEANS]
    return [condition, str(len(runs)), *shares, *means, _percent([run["map_calls"] > 0 for run in runs])]


def _by_repo(records: _Records, order: list[str], repo_of: dict[str, str]) -> str:
    """Acc@5 table with a row per repo and a column per condition; a cell shows the share and the runs."""
    hits: dict[str, dict[str, list[bool]]] = defaultdict(lambda: defaultdict(list))
    for condition in order:
        for run in records[condition]:
            hits[repo_of[run["instance_id"]]][condition].append(run["acc5"])
    rows = [[repo, *(_share_and_count(hits[repo][c]) for c in order)] for repo in sorted(hits)]
    return _table(["Repo", *order], rows)


def _g0_block(g0: G0Result | None, records: _Records, basis: G0Basis | None) -> str:
    if g0 is None:
        lines = ["- Urteil: keines berechnet"]
    else:
        mark = f" ({_PROVISIONAL})" if basis is not None and basis.provisional else ""
        lines = [f"- Urteil: **{g0.verdict}**{mark}", f"- Begründung: {g0.reason}"]
    if basis is not None:
        lines.append(_basis_line(basis))
    if g0 is not None:
        hard = _points(g0.diff_hard, g0.hard_hits, ("K4", "K1"), g0.hard_tasks)
        lines += [f"- K4 − K1: {_points(g0.diff_all, g0.hits, ('K4', 'K1'), g0.tasks)}, {_INTERVAL} "
                  f"{_bounds(g0.ci_all)}",
                  f"- K4 − K1 auf schweren Fällen: {hard}, {_INTERVAL} {_bounds(g0.ci_hard)}",
                  f"- K4 − K3: {_points(g0.diff_vs_llm, g0.hits, ('K4', 'K3'), g0.tasks)}"]
    lines += [line for a, b in _MCNEMAR_PAIRS if (line := _mcnemar(records, a, b)) is not None]
    lines += [line for a, b in _PAIRED if (line := _paired(records, a, b)) is not None]
    return "\n".join(lines)


def _basis_line(basis: G0Basis) -> str:
    scope = " (nur schwere Fälle)" if basis.hard_only else ""
    missing = ", ".join(f"{condition} {n}" for condition, n in basis.missing.items())
    return f"- Grundlage: auf {basis.tasks} von {basis.total} Aufgaben{scope}; ohne fertigen Lauf: {missing}"


def _points(diff: float, hits: Mapping[str, int], pair: tuple[str, str], tasks: int) -> str:
    return f"{diff:+.2f} Punkte {hit_counts({c: hits[c] for c in pair}, tasks)}"


def _common_hits(records: _Records, a: str, b: str) -> tuple[list[bool], list[bool]]:
    """Acc@5 of a and of b on their common tasks, in the order of the instance ids."""
    hits_a = {run["instance_id"]: run["acc5"] for run in records.get(a, ())}
    hits_b = {run["instance_id"]: run["acc5"] for run in records.get(b, ())}
    common = sorted(hits_a.keys() & hits_b.keys())
    return [hits_a[i] for i in common], [hits_b[i] for i in common]


def _mcnemar(records: _Records, a: str, b: str) -> str | None:
    """Line with the exact McNemar p-value for Acc@5 of a against b on their common tasks; None without any."""
    hits_a, hits_b = _common_hits(records, a, b)
    if not hits_a:
        return None
    p = mcnemar_exact(hits_a, hits_b)
    return f"- McNemar exakt, {a} gegen {b} (Acc@5, {len(hits_a)} gepaarte Aufgaben): p = {p:.3g}"


def _paired(records: _Records, a: str, b: str) -> str | None:
    """Line with the Acc@5 difference a − b on their common tasks, its hits and the exact McNemar p-value; None
    without common tasks."""
    hits_a, hits_b = _common_hits(records, a, b)
    if not hits_a:
        return None
    hits = {a: sum(map(bool, hits_a)), b: sum(map(bool, hits_b))}
    diff = 100 * (hits[a] - hits[b]) / len(hits_a)  # from sums, as in paired_bootstrap
    p = mcnemar_exact(hits_a, hits_b)
    return f"- {a} − {b}: {_points(diff, hits, (a, b), len(hits_a))}, McNemar exakt p = {p:.3g}"


def _metadata(meta: dict[str, str] | None) -> str:
    return "\n".join(f"- {key}: {meta[key]}" for key in sorted(meta)) if meta else _EMPTY


def _require(records: _Records, mapping: Mapping[str, Any], what: str) -> None:
    """ValueError if mapping lacks the instance id of a record; nothing may drop out of the report silently."""
    ids = {run["instance_id"] for runs in records.values() for run in runs}
    if missing := sorted(ids - mapping.keys()):
        raise ValueError(f"{what} fehlt bei {len(missing)} von {len(ids)} Aufgaben, etwa bei {missing[0]}.")


def _conditions(records: _Records) -> list[str]:
    """Conditions of records in the order of CONDITIONS, others after them in alphabetical order."""
    return [c for c in CONDITIONS if c in records] + sorted(c for c in records if c not in CONDITIONS)


def _table(header: Sequence[str], rows: Iterable[Sequence[str]]) -> str:
    align = ["---", *["---:"] * (len(header) - 1)]
    return "\n".join("| " + " | ".join(cells) + " |" for cells in [header, align, *rows])


def _share_and_count(flags: list[bool]) -> str:
    return f"{_percent(flags)} ({len(flags)})" if flags else _NONE


def _percent(flags: list[bool]) -> str:
    return f"{100 * sum(map(bool, flags)) / len(flags):.1f}"


def _mean(values: list[float]) -> float:
    return sum(values) / len(values)


def _bounds(ci: tuple[float, float]) -> str:
    return f"[{ci[0]:.2f}, {ci[1]:.2f}]"
