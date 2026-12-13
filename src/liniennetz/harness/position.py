"""Position of the agent on the map: the station nearest to the code it looked at last."""

from __future__ import annotations

from liniennetz.config import POSITION_SNAP_DEPTH
from liniennetz.graph.model import CodeGraph, FunctionNode
from liniennetz.maps.model import StationMap

_NONE = "–"


class PositionTracker:
    """Current and previous station, for the line "Du bist hier: …" under each tool result."""

    def __init__(self, graph: CodeGraph, m: StationMap) -> None:
        """m is a map built on graph."""
        self._graph = graph
        self._map = m
        self._current: str | None = None
        self._previous: str | None = None

    def visit_location(self, path: str, line: int) -> None:
        """Visit the innermost function at path and line; outside functions the position stays."""
        if (node := self._graph.node_at(path, line)) is not None:
            self.visit_node(node.id)

    def visit_node(self, node_id: str) -> None:
        """Move to the node's station, else to the nearest one at most POSITION_SNAP_DEPTH call edges away.

        Edges count in both directions; ties go to the lower sid number. Without a station in reach the
        position stays.
        """
        if (sid := self._nearest_station(node_id)) is not None:
            self.visit_station(sid)

    def visit_station(self, sid: str) -> None:
        """Move to station sid; raises KeyError if the map has none. Staying keeps the previous station."""
        self._map.station(sid)
        if sid != self._current:
            self._previous, self._current = self._current, sid

    def line(self) -> str:
        """The line "Du bist hier: …" that ends each tool result except that of antworte."""
        if self._current is None:
            return f"Du bist hier: noch nirgends · zuvor: {_NONE}"
        node = self._node(self._current)
        previous = _NONE if self._previous is None else f"{self._previous} {self._node(self._previous).qualname}"
        return f"Du bist hier: {self._current} {node.qualname} [{node.path}] · zuvor: {previous}"

    def _node(self, sid: str) -> FunctionNode:
        return self._graph.nodes[self._map.station(sid).node_id]

    def _nearest_station(self, start: str) -> str | None:
        """Breadth-first search over callers and callees, level by level."""
        level, seen = {start}, {start}
        for _ in range(POSITION_SNAP_DEPTH):
            if (sid := self._lowest_sid(level)) is not None:
                return sid
            level = {n for node in level for n in self._graph.callers(node) | self._graph.callees(node)} - seen
            seen |= level
        return self._lowest_sid(level)

    def _lowest_sid(self, nodes: set[str]) -> str | None:
        sids = [station.sid for node in nodes if (station := self._map.by_node(node)) is not None]
        return min(sids, key=_sid_number, default=None)


def _sid_number(sid: str) -> int:
    return int(sid[1:])
