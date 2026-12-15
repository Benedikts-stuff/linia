"""Answers of a run as canonical node ids: datei.py::Klasse.methode or datei.py::funktion."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from liniennetz.config import MAX_ANSWER_FUNCTIONS
from liniennetz.graph.model import CodeGraph, node_id

if TYPE_CHECKING:
    from liniennetz.maps.model import StationMap

_PREFIXES = ("/", "./", "a/", "b/")  # removed after the repo root, in this order; a/ and b/ as in a git diff
_LIST_MARKER = re.compile(r"(?:\d+\.|[-*])\s*")  # 1. or - or * before an entry of a list
_STATION_PREFIX = re.compile(r"◉?\s*S\d+\s+(?=\S)")  # station id before a label, as in "S3 Klasse.methode [pfad]"
_BARE_STATION = re.compile(r"◉?S(\d+)")
_LABEL = re.compile(r"([^\[\]]+)\[([^\[\]]+)\]")  # the map's label "qualname [pfad]" after the squeeze


def canonicalize(raw: str, repo_root: str, graph: CodeGraph, station_map: StationMap | None = None) -> str | None:
    """Id of the node of graph that raw names; None if raw names no node or several.

    Backticks go first, then a leading list marker (1., - or *) and a station id followed by text, as in the map's
    labels "S3 Klasse.methode [pfad]" and the station tool's "S3 pfad::Klasse.methode"; then whitespace anywhere. A
    bare station id (S3, ◉S3) names the node of that station of station_map, the map of the run; without a map it
    is unreadable. The label form "qualname[pfad]" reads as pfad::qualname, and a trailing "()" goes. Then the
    prefixes repo_root + "/", /, ./, a/ and b/ go. Path and name are split at ::, else at the last :. Without a
    path the name must match exactly one node of graph.by_name. With a path the id must exist, or the file must
    hold exactly one node with the same last name part, as for a method given without its class; else the longest
    dotted prefix of the name that is a node counts: a nested function names the node around it, as the labels count
    a change in it, and so does any other dotted tail such as an attribute (Ruling 79).
    """
    text = _squeeze(_without(_STATION_PREFIX, _without(_LIST_MARKER, raw.replace("`", "").strip())))
    if (station := _BARE_STATION.fullmatch(text)) and station_map is not None:
        return _station_node(station_map, f"S{int(station[1])}", graph)
    if label := _LABEL.fullmatch(text):
        text = f"{label[2]}::{label[1]}"
    text = text.removesuffix("()")
    for prefix in (_squeeze(repo_root).rstrip("/") + "/", *_PREFIXES):
        text = text.removeprefix(prefix)
    path, _, name = text.partition("::") if "::" in text else text.rpartition(":")
    if not path:
        return _single(graph.by_name(name))
    if (nid := node_id(path, name)) in graph.nodes:
        return nid
    if nid := _single([i for i in graph.by_name(name.rpartition(".")[2]) if graph.nodes[i].path == path]):
        return nid
    parts = name.split(".")
    around = (node_id(path, ".".join(parts[:n])) for n in range(len(parts) - 1, 0, -1))
    return next((nid for nid in around if nid in graph.nodes), None)


def canonical_list(raws: list[str], repo_root: str, graph: CodeGraph, limit: int = MAX_ANSWER_FUNCTIONS,
                   station_map: StationMap | None = None) -> list[str]:
    """Canonical ids of raws in order, without unreadable entries and repeats, at most limit."""
    ids = (canonicalize(raw, repo_root, graph, station_map) for raw in raws)
    return list(dict.fromkeys(i for i in ids if i is not None))[:limit]


def _squeeze(text: str) -> str:
    """text without whitespace and backticks, which no node id contains."""
    return "".join(text.split()).replace("`", "")


def _without(pattern: re.Pattern[str], text: str) -> str:
    """text without the match of pattern at its start, if there is one."""
    return text[match.end():] if (match := pattern.match(text)) else text


def _station_node(station_map: StationMap, sid: str, graph: CodeGraph) -> str | None:
    try:
        nid = station_map.station(sid).node_id
    except KeyError:
        return None
    return nid if nid in graph.nodes else None


def _single(ids: list[str]) -> str | None:
    return ids[0] if len(ids) == 1 else None
