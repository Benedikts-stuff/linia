"""Labels of a task: anchors from its issue, its fix functions and the route between them."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from liniennetz.graph.model import CodeGraph
from liniennetz.labels.anchors import find_anchors, is_hard, nearest_fix_path, path_distance


@dataclass(frozen=True)
class TaskLabels:
    """Labels of one task in the Straßennetz of a repo.

    route is the path from an anchor to the nearest fix function that nearest_fix_path finds, so it
    never passes a test function; distance is its number of call edges. Without anchors or a
    connection, route is the sorted fix functions and distance is None.
    """

    instance_id: str
    repo: str
    anchors: tuple[str, ...]
    fixes: frozenset[str]
    route: tuple[str, ...]
    distance: int | None
    hard: bool

    def to_json(self) -> dict[str, Any]:
        """Fix functions sorted, so the same labels always give the same JSON."""
        return {"instance_id": self.instance_id, "repo": self.repo, "anchors": list(self.anchors),
                "fixes": sorted(self.fixes), "route": list(self.route), "distance": self.distance,
                "hard": self.hard}

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> TaskLabels:
        return cls(data["instance_id"], data["repo"], tuple(data["anchors"]), frozenset(data["fixes"]),
                   tuple(data["route"]), data["distance"], data["hard"])


def shortest_route(graph: CodeGraph, anchors: list[str], fixes: set[str]) -> list[str]:
    """Path that distance measures; without anchors or a connection the sorted fix functions."""
    return _route(nearest_fix_path(graph, anchors, fixes), fixes)


def label_task(instance_id: str, repo: str, issue: str, fixes: set[str], graph: CodeGraph) -> TaskLabels:
    anchors = find_anchors(issue, graph)
    path = nearest_fix_path(graph, anchors, fixes)  # one search gives route and distance
    dist = path_distance(path)
    return TaskLabels(instance_id, repo, tuple(anchors), frozenset(fixes), tuple(_route(path, fixes)), dist,
                      is_hard(dist))


def _route(path: list[str] | None, fixes: set[str]) -> list[str]:
    """The path from nearest_fix_path; without one the sorted fix functions."""
    return sorted(fixes) if path is None else path
