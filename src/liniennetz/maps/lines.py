"""Linienbauer v0: station edges along the calls, and lines from the entry stations."""

from __future__ import annotations

from itertools import islice

from liniennetz.config import MAX_LINES, STATION_LINK_DEPTH
from liniennetz.graph.model import CodeGraph
from liniennetz.maps.model import Line, Station

_Rank = dict[str, tuple[float, int]]


def station_edges(graph: CodeGraph, station_nodes: list[str],
                  depth: int = STATION_LINK_DEPTH) -> dict[str, set[str]]:
    """Station nodes that each station node reaches over calls in at most depth steps.

    Every station node is a key. The breadth-first search from a station follows call edges forward
    and does not pass through other stations: reaching one gives an edge to it. No station links to
    itself.
    """
    stations = set(station_nodes)
    return {start: _reached_stations(graph, start, stations, depth) for start in station_nodes}


def build_lines(graph: CodeGraph, stations: list[Station]) -> list[Line]:
    """Lines L1, L2, … from the entry stations, at most MAX_LINES; lines may share stations.

    Entries are the stations without an incoming station edge; if there are none, the best station is
    the only entry. From each entry a path appends the best successor not yet on it, as long as there
    is one, and each path of at least two stations becomes a line. Best means the highest score, then
    the lowest sid number; entries come in that order too.
    """
    sid_of = {s.node_id: s.sid for s in stations}
    edges = station_edges(graph, [s.node_id for s in stations])
    successors = {s.sid: [sid_of[node] for node in edges[s.node_id]] for s in stations}
    rank: _Rank = {s.sid: (-s.score, _sid_number(s.sid)) for s in stations}
    entered = {sid for targets in successors.values() for sid in targets}
    entries = sorted((sid for sid in rank if sid not in entered), key=rank.__getitem__)
    if not entries and rank:
        entries = [min(rank, key=rank.__getitem__)]
    paths = (_follow(entry, successors, rank) for entry in entries)
    long_paths = islice((path for path in paths if len(path) >= 2), MAX_LINES)
    return [Line(f"L{i}", tuple(path)) for i, path in enumerate(long_paths, start=1)]


def _reached_stations(graph: CodeGraph, start: str, stations: set[str], depth: int) -> set[str]:
    reached: set[str] = set()
    seen, frontier = {start}, [start]
    for _ in range(depth):
        next_frontier: list[str] = []
        for node in frontier:
            for callee in graph.edges.get(node, ()):
                if callee in seen:
                    continue
                seen.add(callee)
                if callee in stations:
                    reached.add(callee)
                else:
                    next_frontier.append(callee)
        frontier = next_frontier
    return reached


def _follow(entry: str, successors: dict[str, list[str]], rank: _Rank) -> list[str]:
    path, on_path = [entry], {entry}
    while options := [sid for sid in successors[path[-1]] if sid not in on_path]:
        best = min(options, key=rank.__getitem__)
        path.append(best)
        on_path.add(best)
    return path


def _sid_number(sid: str) -> int:
    return int(sid[1:])
