"""Station map of a repo: stations, lines and the map text with its token budget."""

from __future__ import annotations

from collections import Counter
from dataclasses import asdict, dataclass
from functools import cached_property
from math import sqrt
from typing import Any

from liniennetz.config import K_MAX, K_MIN, MAP_TOKEN_BUDGET
from liniennetz.graph.model import CodeGraph
from liniennetz.maps.project import project_scores
from liniennetz.tokens import TokenCounter

_INTERCHANGE_MARK = "◉"


@dataclass(frozen=True)
class Station:
    """Function node on a map; sids are S1, S2, … in the order of the scores."""

    sid: str
    node_id: str
    score: float


@dataclass(frozen=True)
class Line:
    """Sids of the stops in call direction; lids are L1, L2, …"""

    lid: str
    stops: tuple[str, ...]


@dataclass
class StationMap:
    """Stations and lines of one map; kind is the condition that chose the stations, e.g. "K4".

    Lookups build their indexes on first use, so do not change stations afterwards.
    """

    kind: str
    stations: list[Station]
    lines: list[Line]

    def interchanges(self) -> set[str]:
        """Sids of the stations on at least two lines."""
        line_counts = Counter(sid for line in self.lines for sid in set(line.stops))
        return {sid for sid, n in line_counts.items() if n >= 2}

    def station(self, sid: str) -> Station:
        """Raises KeyError for an unknown sid."""
        return self._by_sid[sid]

    def by_node(self, node_id: str) -> Station | None:
        return self._by_node.get(node_id)

    def to_text(self, graph: CodeGraph) -> str:
        """Header, one row per line, then the stations without a line.

        graph is the graph the map was built on; it gives each station's qualname and path.
        """
        hubs = self.interchanges()

        def label(sid: str) -> str:
            node = graph.nodes[self.station(sid).node_id]
            mark = _INTERCHANGE_MARK if sid in hubs else ""
            return f"{mark}{sid} {node.qualname} [{node.path}]"

        rows = [f"Karte: {len(self.stations)} Stationen, {len(self.lines)} Linien "
                f"({_INTERCHANGE_MARK} = Umsteigestation)"]
        rows += [f"{line.lid}: " + " > ".join(map(label, line.stops)) for line in self.lines]
        on_lines = {sid for line in self.lines for sid in line.stops}
        if singles := [s.sid for s in self.stations if s.sid not in on_lines]:
            rows.append("Einzelstationen: " + ", ".join(map(label, singles)))
        return "\n".join(rows)

    def to_json(self) -> dict[str, Any]:
        return {"kind": self.kind, "stations": [asdict(s) for s in self.stations],
                "lines": [{"lid": line.lid, "stops": list(line.stops)} for line in self.lines]}

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> StationMap:
        return cls(data["kind"], [Station(**s) for s in data["stations"]],
                   [Line(line["lid"], tuple(line["stops"])) for line in data["lines"]])

    @cached_property
    def _by_sid(self) -> dict[str, Station]:
        return {s.sid: s for s in self.stations}

    @cached_property
    def _by_node(self) -> dict[str, Station]:
        return {s.node_id: s for s in self.stations}


def choose_k(n_functions: int) -> int:
    """Number of stations: the square root of the number of functions, rounded, within K_MIN..K_MAX."""
    return min(K_MAX, max(K_MIN, round(sqrt(n_functions))))


def build_map(kind: str, scores: dict[str, float], graph: CodeGraph, count: TokenCounter,
              budget: int = MAP_TOKEN_BUDGET) -> StationMap:
    """Map of the choose_k best non-test nodes with a score > 0, its text cut to budget tokens.

    Ids that are not non-test nodes of graph are ignored. Stations are ranked by (-score, node id).
    While the text is over budget, the last-ranked station goes and the lines are built anew; the
    other stations keep their sids. If even the text without stations is over budget, the map has
    no stations.
    """
    from liniennetz.maps.lines import build_lines  # lines.py imports Station and Line from here

    projected = project_scores(scores, graph)
    ranked = sorted((nid for nid, score in projected.items() if score > 0),
                    key=lambda nid: (-projected[nid], nid))
    k = choose_k(len(graph.non_test_ids()))
    stations = [Station(f"S{i}", nid, projected[nid]) for i, nid in enumerate(ranked[:k], start=1)]
    m = StationMap(kind, stations, build_lines(graph, stations))
    while m.stations and count(m.to_text(graph)) > budget:
        stations = stations[:-1]
        m = StationMap(kind, stations, build_lines(graph, stations))
    return m
