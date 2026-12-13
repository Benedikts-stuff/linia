"""Paired statistics of two conditions on the same tasks: bootstrap interval and exact McNemar test."""

from __future__ import annotations

import numpy as np
from scipy.stats import binomtest

from liniennetz.config import CI_LEVEL, SEED


def paired_bootstrap(a: list[bool], b: list[bool], level: float = CI_LEVEL, n: int = 10_000,
                     seed: int = SEED) -> tuple[float, float, float]:
    """Difference of the hit rates of a and b in percentage points, and the bounds of its interval at level.

    a[i] and b[i] are the hits of both conditions on task i. Each of the n resamples draws tasks with
    replacement, with numpy.random.default_rng(seed), so the pairs stay together; the interval is the
    percentile interval of the resampled differences. Raises ValueError for lists of different length or
    without tasks.
    """
    _check_paired(a, b)
    if not a:
        raise ValueError("Der Bootstrap braucht mindestens eine Aufgabe.")
    per_task = np.asarray(a, dtype=np.int64) - np.asarray(b, dtype=np.int64)  # -1, 0 or 1
    size = len(per_task)
    rng = np.random.default_rng(seed)
    resampled = 100 * per_task[rng.integers(0, size, size=(n, size))].sum(axis=1) / size
    low, high = np.quantile(resampled, [(1 - level) / 2, (1 + level) / 2])
    # From the sums: 190 and 160 hits of 400 give exactly 7.5, 100 * (0.475 - 0.4) gives 7.4999...
    return 100 * int(per_task.sum()) / size, float(low), float(high)


def mcnemar_exact(a: list[bool], b: list[bool]) -> float:
    """Two-sided p-value of the exact McNemar test: a binomial test on the tasks where a and b differ.

    1.0 if they differ on no task. Raises ValueError for lists of different length.
    """
    _check_paired(a, b)
    only_a = sum(1 for x, y in zip(a, b) if x and not y)
    only_b = sum(1 for x, y in zip(a, b) if y and not x)
    if only_a + only_b == 0:
        return 1.0
    return float(binomtest(only_a, only_a + only_b, 0.5).pvalue)


def _check_paired(a: list[bool], b: list[bool]) -> None:
    if len(a) != len(b):
        raise ValueError(f"Gepaarte Listen müssen gleich lang sein, nicht {len(a)} und {len(b)}.")
