"""Straßennetz of one repo at one commit: functions as nodes, calls as edges."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field
from functools import cached_property
from typing import Any


def node_id(path: str, qualname: str) -> str:
    return f"{path}::{qualname}"


def innermost(nodes: Iterable[FunctionNode]) -> FunctionNode | None:
    """The innermost of nodes whose lines all include one line: the latest start, then the earliest end."""
    return max(nodes, key=lambda n: (n.start_line, -n.end_line), default=None)


@dataclass(frozen=True)
class FunctionNode:
    """Module-level function or method; path is relative POSIX, lines are 1-based and inclusive.

    start_line is the first decorator line. A name defined several times in one scope
    (@overload stubs, a property setter) is one node spanning all its definitions.
    """

    id: str
    path: str
    qualname: str
    start_line: int
    end_line: int
    is_test: bool


@dataclass
class CodeGraph:
    """Function nodes and call edges (caller id -> callee ids) of one repo.

    resolver names the resolver that found the edges (name or jedi; None if unknown, as in a graph file written before
    Ruling 65), jedi_errors the call sites at which Jedi raised and that stayed unresolved (Ruling 62). Lookups build
    their indexes on first use, so do not change nodes or edges afterwards.
    """

    nodes: dict[str, FunctionNode]
    edges: dict[str, set[str]]
    skipped_files: list[str] = field(default_factory=list)
    resolver: str | None = None
    jedi_errors: int = 0

    def callees(self, id: str) -> set[str]:
        return set(self.edges.get(id, ()))

    def callers(self, id: str) -> set[str]:
        return set(self._callers.get(id, ()))

    def non_test_neighbours(self, id: str, undirected: bool = False) -> set[str]:
        """Callees of id, with undirected also its callers, that are not test functions.

        A test function has none. The route search and the coverage ball step only along these
        (Ruling 22): a test function that calls two functions never connects them, and a search
        never reaches a test function or leaves one.
        """
        node = self.nodes.get(id)
        if node is None or node.is_test:
            return set()
        found = self.callees(id) | self.callers(id) if undirected else self.callees(id)
        return {i for i in found if not self.nodes[i].is_test}

    def node_at(self, path: str, line: int) -> FunctionNode | None:
        """Innermost node of path whose lines include line."""
        return innermost(n for n in self._nodes_by_path.get(path, ()) if n.start_line <= line <= n.end_line)

    def by_name(self, name: str) -> list[str]:
        """Sorted ids whose qualname is name or ends with "." + name."""
        candidates = self._ids_by_last_name.get(name.rpartition(".")[2], ())
        return sorted(i for i in candidates
                      if (q := self.nodes[i].qualname) == name or q.endswith("." + name))

    def non_test_ids(self) -> list[str]:
        return sorted(i for i, n in self.nodes.items() if not n.is_test)

    def to_json(self) -> dict[str, Any]:
        """Nodes and edge lists sorted, so the same graph always gives the same JSON. The resolver comes first, so
        that graph_resolver reads it from the start of a graph file."""
        return {
            "resolver": self.resolver,
            "jedi_errors": self.jedi_errors,
            "nodes": [asdict(self.nodes[i]) for i in sorted(self.nodes)],
            "edges": {caller: sorted(callees) for caller, callees in sorted(self.edges.items())},
            "skipped_files": list(self.skipped_files),
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> CodeGraph:
        nodes = {n["id"]: FunctionNode(**n) for n in data["nodes"]}
        edges = {caller: set(callees) for caller, callees in data["edges"].items()}
        return cls(nodes, edges, list(data["skipped_files"]), data.get("resolver"), data.get("jedi_errors", 0))

    @cached_property
    def _callers(self) -> dict[str, set[str]]:
        callers: dict[str, set[str]] = defaultdict(set)
        for caller, callees in self.edges.items():
            for callee in callees:
                callers[callee].add(caller)
        return dict(callers)

    @cached_property
    def _nodes_by_path(self) -> dict[str, list[FunctionNode]]:
        by_path: dict[str, list[FunctionNode]] = defaultdict(list)
        for node in self.nodes.values():
            by_path[node.path].append(node)
        return dict(by_path)

    @cached_property
    def _ids_by_last_name(self) -> dict[str, list[str]]:
        by_name: dict[str, list[str]] = defaultdict(list)
        for i, node in self.nodes.items():
            by_name[node.qualname.rpartition(".")[2]].append(i)
        return dict(by_name)
