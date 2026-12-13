"""Answers of a run as canonical node ids: datei.py::Klasse.methode or datei.py::funktion."""

from __future__ import annotations

from liniennetz.config import MAX_ANSWER_FUNCTIONS
from liniennetz.graph.model import CodeGraph, node_id

_PREFIXES = ("./", "a/", "b/")  # removed after the repo root, in this order; a/ and b/ as in a git diff


def canonicalize(raw: str, repo_root: str, graph: CodeGraph) -> str | None:
    """Id of the node of graph that raw names; None if raw names no node or several.

    Whitespace and backticks are removed anywhere, then the prefixes repo_root + "/", ./, a/ and b/. Path and
    name are split at ::, else at the last :. Without a path the name must match exactly one node of
    graph.by_name. With a path the id must exist, or the file must hold exactly one node with the same last
    name part, as for a method given without its class.
    """
    text = _squeeze(raw)
    for prefix in (_squeeze(repo_root).rstrip("/") + "/", *_PREFIXES):
        text = text.removeprefix(prefix)
    path, _, name = text.partition("::") if "::" in text else text.rpartition(":")
    if not path:
        return _single(graph.by_name(name))
    if (nid := node_id(path, name)) in graph.nodes:
        return nid
    return _single([i for i in graph.by_name(name.rpartition(".")[2]) if graph.nodes[i].path == path])


def canonical_list(raws: list[str], repo_root: str, graph: CodeGraph,
                   limit: int = MAX_ANSWER_FUNCTIONS) -> list[str]:
    """Canonical ids of raws in order, without unreadable entries and repeats, at most limit."""
    ids = (canonicalize(raw, repo_root, graph) for raw in raws)
    return list(dict.fromkeys(i for i in ids if i is not None))[:limit]


def _squeeze(text: str) -> str:
    """text without whitespace and backticks, which no node id contains."""
    return "".join(text.split()).replace("`", "")


def _single(ids: list[str]) -> str | None:
    return ids[0] if len(ids) == 1 else None
