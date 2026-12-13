"""Decision point G0: does the ideal map (K4) find the fix functions clearly more often than Aider's map (K1)?"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from liniennetz.config import CI_LEVEL, G0_FULL, G0_HARD, G0_REDUCED, G0_STOP
from liniennetz.eval.stats import paired_bootstrap

_INTERVAL = f"{round(CI_LEVEL * 100)}-%-Intervall"
_LLM_AHEAD = "LLM-Karte vorn: Mischform prüfen"  # under every verdict: it names the first fallback path
_LLM_TIED = "K4 nicht vor K3: Mischform prüfen"  # a tie blocks weiter too (Ruling 29); the note only if K4 beats K1
# (Ruling 42)


@dataclass(frozen=True)
class G0Result:
    """Verdict weiter, weiter-angepasst, grauzone or stopp, and the Acc@5 differences it rests on.

    Differences are in percentage points: K4 − K1 on all tasks (diff_all) and on the hard ones (diff_hard),
    each with the bounds of its paired CI_LEVEL interval, and K4 − K3 on all tasks (diff_vs_llm). reason names
    the criterion that decided and asks for the Mischform check if the LLM map is ahead of K4, or if it ties with
    K4 while K4 beats K1. The hits behind the differences: of K4, K1 and K3 on all tasks (tasks of them), of K4 and
    K1 on the hard ones (hard_tasks of them).
    """

    verdict: str
    diff_all: float
    ci_all: tuple[float, float]
    diff_hard: float
    ci_hard: tuple[float, float]
    diff_vs_llm: float
    reason: str
    tasks: int
    hits: dict[str, int]
    hard_tasks: int
    hard_hits: dict[str, int]


def g0_decision(k4: list[bool], k1: list[bool], k3: list[bool], hard: list[bool]) -> G0Result:
    """G0 from the Acc@5 hits of K4, K1 and K3 on the same tasks; hard[i] marks task i as hard.

    Raises ValueError if the four lists differ in length or no task is hard.
    """
    if not len(k4) == len(k1) == len(k3) == len(hard):
        raise ValueError(f"G0 braucht vier gleich lange Listen, nicht {len(k4)}, {len(k1)}, {len(k3)} und "
                         f"{len(hard)}.")
    if not any(hard):
        raise ValueError("G0 braucht mindestens eine schwere Aufgabe.")
    diff_all, low_all, high_all = paired_bootstrap(k4, k1)
    diff_hard, low_hard, high_hard = paired_bootstrap(_where(k4, hard), _where(k1, hard))
    ci_all, ci_hard = (low_all, high_all), (low_hard, high_hard)
    tasks, hard_tasks = len(k4), _count(hard)
    hits = {"K4": _count(k4), "K1": _count(k1), "K3": _count(k3)}
    hard_hits = {"K4": _count(_where(k4, hard)), "K1": _count(_where(k1, hard))}
    diff_vs_llm = 100 * (hits["K4"] - hits["K3"]) / tasks  # from sums, as in paired_bootstrap
    all_k1 = f"{diff_all:+.2f} Punkte {hit_counts(_pick(hits, 'K4', 'K1'), tasks)}"
    hard_k1 = f"{diff_hard:+.2f} Punkte {hit_counts(hard_hits, hard_tasks)}"
    ahead_of_llm = f"K4 vor K3 um {diff_vs_llm:.2f} Punkte {hit_counts(_pick(hits, 'K4', 'K3'), tasks)}"
    ahead = diff_vs_llm > 0
    if ahead and ci_all[0] > 0 and diff_all >= G0_FULL:
        verdict = "weiter"
        reason = f"K4 − K1 = {all_k1} ≥ {G0_FULL:g}, {_above_zero(ci_all)}, {ahead_of_llm}"
    elif ahead and ci_all[0] > 0 and diff_all >= G0_REDUCED:
        verdict = "weiter-angepasst"
        reason = f"K4 − K1 = {all_k1} ≥ {G0_REDUCED:g} (unter {G0_FULL:g}), {_above_zero(ci_all)}, {ahead_of_llm}"
    elif diff_all < G0_STOP and diff_hard < 10:
        verdict = "stopp"
        reason = f"K4 − K1 = {all_k1} < {G0_STOP:g} und auf schweren Fällen {hard_k1} < 10"
    elif ahead and ci_hard[0] > 0 and diff_hard >= G0_HARD:
        verdict = "weiter-angepasst"
        reason = f"K4 − K1 auf schweren Fällen = {hard_k1} ≥ {G0_HARD:g}, {_above_zero(ci_hard)}, {ahead_of_llm}"
    else:
        verdict = "grauzone"
        reason = "kein Kriterium für weiter, weiter-angepasst oder stopp erfüllt"
    if diff_vs_llm < 0:
        reason = f"{reason}; {_LLM_AHEAD}"
    elif diff_vs_llm == 0 and diff_all > 0:
        reason = f"{reason}; {_LLM_TIED}"
    return G0Result(verdict, diff_all, ci_all, diff_hard, ci_hard, diff_vs_llm, reason, tasks, hits, hard_tasks,
                    hard_hits)


def hit_counts(hits: Mapping[str, int], tasks: int) -> str:
    """The hits behind a difference, as in "(K4 120, K1 109 von 560 Aufgaben)": next to a threshold the rounded
    difference alone could contradict the decision."""
    return f"({', '.join(f'{condition} {n}' for condition, n in hits.items())} von {tasks} Aufgaben)"


def _pick(hits: dict[str, int], *conditions: str) -> dict[str, int]:
    return {condition: hits[condition] for condition in conditions}


def _count(flags: list[bool]) -> int:
    return sum(map(bool, flags))


def _where(values: list[bool], mask: list[bool]) -> list[bool]:
    return [value for value, keep in zip(values, mask) if keep]


def _above_zero(ci: tuple[float, float]) -> str:
    return f"{_INTERVAL} [{ci[0]:.2f}, {ci[1]:.2f}] über 0"
