"""Projection of station scores onto the graph of a task's commit, and time buckets of commits."""

from __future__ import annotations

from liniennetz.config import N_BUCKETS
from liniennetz.graph.model import CodeGraph


def project_scores(scores: dict[str, float], graph: CodeGraph) -> dict[str, float]:
    """Scores of the ids that are non-test nodes of graph, e.g. stations chosen at another commit."""
    return {nid: score for nid, score in scores.items()
            if (node := graph.nodes.get(nid)) is not None and not node.is_test}


def survival(scores: dict[str, float], graph: CodeGraph) -> float:
    """Share of the ids with a score > 0 that project_scores keeps.

    0.0 without such ids: an empty selection keeps no station, so K3 picks anew for the task (Ruling 28).
    """
    chosen = {nid: score for nid, score in scores.items() if score > 0}
    return len(project_scores(chosen, graph)) / len(chosen) if chosen else 0.0


def bucket_commits(times: dict[str, int], n_buckets: int = N_BUCKETS) -> dict[str, str]:
    """Reference commit of the time bucket of each commit; times maps a commit to its commit time.

    The commits sorted by (time, commit) are cut into n_buckets consecutive groups whose sizes differ
    by at most one, the larger groups first; with fewer commits than buckets, the last groups are
    empty. A group's reference is its element at (len - 1) // 2.
    """
    ordered = sorted(times, key=lambda commit: (times[commit], commit))
    size, rest = divmod(len(ordered), n_buckets)
    refs: dict[str, str] = {}
    start = 0
    for bucket in range(n_buckets):
        end = start + size + (1 if bucket < rest else 0)
        if group := ordered[start:end]:
            refs |= dict.fromkeys(group, group[(len(group) - 1) // 2])
        start = end
    return refs
