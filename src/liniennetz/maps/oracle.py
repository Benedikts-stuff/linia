"""Ideal-Karten K4 and K4s from the routes of other tasks, and coverage for the Offline-Vortest."""

from __future__ import annotations

from collections import Counter

from liniennetz.config import COVERAGE_RADIUS
from liniennetz.graph.model import CodeGraph
from liniennetz.labels.routes import TaskLabels
from liniennetz.maps.model import StationMap


def oracle_scores(target: TaskLabels, pool: list[TaskLabels], strict: bool = False,
                  allowed_ids: set[str] | None = None) -> dict[str, float]:
    """Score of each node on the routes of the pool tasks that may feed target's map.

    These are the tasks of target's repo, other than target, that share no fix function with it
    (leave-one-function-out) and, if allowed_ids is given, whose id is in it. A node's count is the
    number of those tasks whose route passes it; its score is the count divided by the highest count.
    With strict (K4s), target's fix functions get no count, so the highest count is taken without them.
    Without a counted node, e.g. for the earliest task when allowed_ids holds only earlier ones, the
    scores are empty.
    """
    removed = target.fixes if strict else frozenset()
    counts: Counter[str] = Counter()
    for task in pool:
        if _may_feed(task, target, allowed_ids):
            counts.update(set(task.route) - removed)
    if not counts:
        return {}
    top = max(counts.values())
    return {node: n / top for node, n in counts.items()}


def coverage(m: StationMap, graph: CodeGraph, fixes: set[str], radius: int = COVERAGE_RADIUS) -> bool:
    """Whether the map covers every fix function (see covered_fixes)."""
    return covered_fixes(m, graph, fixes, radius) == set(fixes)


def covered_fixes(m: StationMap, graph: CodeGraph, fixes: set[str],
                  radius: int = COVERAGE_RADIUS) -> set[str]:
    """The fix functions that lie at most radius call edges from a station, ignoring call direction.

    graph is the graph the map was built on. The search steps only between non-test functions
    (CodeGraph.non_test_neighbours, Ruling 22): a test that calls a station and a fix function does
    not connect them. A fix function that is a test function or not a node of graph is never covered.
    """
    return covered_by(m, fix_balls(graph, fixes, radius))


def fix_balls(graph: CodeGraph, fixes: set[str], radius: int = COVERAGE_RADIUS) -> dict[str, set[str]]:
    """Per fix function the nodes that covered_fixes searches for a station; the same for every map on graph."""
    return {fix: _ball(graph, fix, radius) for fix in fixes}


def covered_by(m: StationMap, balls: dict[str, set[str]]) -> set[str]:
    """The fix functions whose ball (fix_balls) holds a station of m."""
    stations = {s.node_id for s in m.stations}
    return {fix for fix, ball in balls.items() if not ball.isdisjoint(stations)}


def _may_feed(task: TaskLabels, target: TaskLabels, allowed_ids: set[str] | None) -> bool:
    return (task.repo == target.repo and task.instance_id != target.instance_id
            and task.fixes.isdisjoint(target.fixes)
            and (allowed_ids is None or task.instance_id in allowed_ids))


def _ball(graph: CodeGraph, start: str, radius: int) -> set[str]:
    """Nodes at most radius call edges from start, ignoring call direction; steps skip test functions."""
    ball, frontier = {start}, {start}
    for _ in range(radius):
        frontier = {n for node in frontier for n in graph.non_test_neighbours(node, undirected=True)} - ball
        ball |= frontier
    return ball
