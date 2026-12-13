"""Decision point G0: does the ideal map (K4) find the fix functions clearly more often than Aider's map (K1)?"""

from __future__ import annotations

from dataclasses import dataclass

from liniennetz.config import CI_LEVEL, G0_FULL, G0_HARD, G0_REDUCED, G0_STOP
from liniennetz.eval.stats import paired_bootstrap

_INTERVAL = f"{round(CI_LEVEL * 100)}-%-Intervall"
_LLM_AHEAD = "LLM-Karte vorn: Mischform prüfen"  # under every verdict: it names the first fallback path
_LLM_TIED = "K4 nicht vor K3: Mischform prüfen"  # a tie blocks weiter too (Ruling 29); only if K4 beats K1 (Ruling 42)


@dataclass(frozen=True)
class G0Result:
    """Verdict weiter, weiter-angepasst, grauzone or stopp, and the Acc@5 differences it rests on.

    Differences are in percentage points: K4 − K1 on all tasks (diff_all) and on the hard ones (diff_hard),
    each with the bounds of its paired CI_LEVEL interval, and K4 − K3 on all tasks (diff_vs_llm). reason names
    the criterion that decided and asks for the Mischform check if the LLM map is ahead of K4, or if it ties with
    K4 while K4 beats K1.
    """

    verdict: str
    diff_all: float
    ci_all: tuple[float, float]
    diff_hard: float
    ci_hard: tuple[float, float]
    diff_vs_llm: float
    reason: str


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
    diff_vs_llm = 100 * (sum(map(bool, k4)) - sum(map(bool, k3))) / len(k4)  # from sums, as in paired_bootstrap
    ahead = diff_vs_llm > 0
    if ahead and ci_all[0] > 0 and diff_all >= G0_FULL:
        verdict = "weiter"
        reason = (f"K4 − K1 = {diff_all:+.1f} Punkte ≥ {G0_FULL:g}, {_above_zero(ci_all)}, "
                  f"{_ahead_of_llm(diff_vs_llm)}")
    elif ahead and ci_all[0] > 0 and diff_all >= G0_REDUCED:
        verdict = "weiter-angepasst"
        reason = (f"K4 − K1 = {diff_all:+.1f} Punkte ≥ {G0_REDUCED:g} (unter {G0_FULL:g}), "
                  f"{_above_zero(ci_all)}, {_ahead_of_llm(diff_vs_llm)}")
    elif diff_all < G0_STOP and diff_hard < 10:
        verdict = "stopp"
        reason = (f"K4 − K1 = {diff_all:+.1f} Punkte < {G0_STOP:g} und auf schweren Fällen "
                  f"{diff_hard:+.1f} Punkte < 10")
    elif ahead and ci_hard[0] > 0 and diff_hard >= G0_HARD:
        verdict = "weiter-angepasst"
        reason = (f"K4 − K1 auf schweren Fällen = {diff_hard:+.1f} Punkte ≥ {G0_HARD:g}, {_above_zero(ci_hard)}, "
                  f"{_ahead_of_llm(diff_vs_llm)}")
    else:
        verdict = "grauzone"
        reason = "kein Kriterium für weiter, weiter-angepasst oder stopp erfüllt"
    if diff_vs_llm < 0:
        reason = f"{reason}; {_LLM_AHEAD}"
    elif diff_vs_llm == 0 and diff_all > 0:
        reason = f"{reason}; {_LLM_TIED}"
    return G0Result(verdict, diff_all, ci_all, diff_hard, ci_hard, diff_vs_llm, reason)


def _where(values: list[bool], mask: list[bool]) -> list[bool]:
    return [value for value, keep in zip(values, mask) if keep]


def _above_zero(ci: tuple[float, float]) -> str:
    return f"{_INTERVAL} [{ci[0]:.1f}, {ci[1]:.1f}] über 0"


def _ahead_of_llm(diff_vs_llm: float) -> str:
    return f"K4 vor K3 um {diff_vs_llm:.1f} Punkte"
