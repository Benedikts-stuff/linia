"""Resolvers that link a call site to function nodes, and a Jedi check of the name graph."""

from __future__ import annotations

import random
from collections import defaultdict
from pathlib import Path
from typing import TYPE_CHECKING

import jedi

from liniennetz.config import AMBIGUOUS_MAX_CANDIDATES
from liniennetz.graph.model import CodeGraph, FunctionNode, node_id

if TYPE_CHECKING:
    from liniennetz.graph.build import CallSite

_FUNCTION_TYPES = frozenset({"function", "property"})


class NameResolver:
    """Links a call by the called name alone: fast, but it guesses between functions of that name."""

    def __init__(self, nodes: dict[str, FunctionNode], imports: dict[str, set[str]]) -> None:
        """imports maps a file to the repo files it imports, as module_imports gives them."""
        self._nodes = nodes
        self._imports = imports
        by_name: dict[str, list[FunctionNode]] = defaultdict(list)
        for node in nodes.values():
            by_name[node.qualname.rpartition(".")[2]].append(node)
        self._by_name = dict(by_name)

    def resolve(self, caller: FunctionNode, site: CallSite) -> set[str]:
        """Ids of the nodes that site may call.

        Rules in order: candidates are the nodes named site.name, test nodes only for a test caller;
        self.name() takes the caller's own method if there is one; otherwise candidates in the same
        file, else in imported files, else all; more than AMBIGUOUS_MAX_CANDIDATES link nothing.
        """
        candidates = [n for n in self._by_name.get(site.name, ()) if _may_call(caller, n)]
        own_class = caller.qualname.rpartition(".")[0]
        if site.receiver == "self" and own_class:
            own = self._nodes.get(node_id(caller.path, f"{own_class}.{site.name}"))
            if own is not None and _may_call(caller, own):
                return {own.id}
        imported = self._imports.get(caller.path, set())
        chosen = ([n for n in candidates if n.path == caller.path]
                  or [n for n in candidates if n.path in imported]
                  or candidates)
        if len(chosen) > AMBIGUOUS_MAX_CANDIDATES:
            return set()
        return {n.id for n in chosen}


class JediResolver:
    """Links a call to the nodes that Jedi's goto finds: slower, but it follows types and imports.

    Only definitions of functions inside the repo count. A nested function belongs to its enclosing
    node; parameters, variables and classes link nothing.
    """

    def __init__(self, repo_root: Path, nodes: dict[str, FunctionNode]) -> None:
        self._root = repo_root.resolve()
        src = self._root / "src"  # src layout: tests import the package from there
        self._project = jedi.Project(self._root, added_sys_path=[src] if src.is_dir() else [])
        self._graph = CodeGraph(nodes, {})
        self._script_path: str | None = None
        self._script: jedi.Script | None = None

    def resolve(self, caller: FunctionNode, site: CallSite) -> set[str]:
        definitions = self._script_for(caller.path).goto(site.line, site.col, follow_imports=True)
        return {node.id for definition in definitions if (node := self._node_of(definition)) is not None}

    def _script_for(self, path: str) -> jedi.Script:
        """One Script per file, kept as long as consecutive calls come from that file."""
        if self._script is None or path != self._script_path:
            self._script = jedi.Script(path=self._root / path, project=self._project)
            self._script_path = path
        return self._script

    def _node_of(self, definition: jedi.api.classes.Name) -> FunctionNode | None:
        """Innermost node whose lines hold the function definition; None outside the repo."""
        module_path = definition.module_path
        if definition.type not in _FUNCTION_TYPES or module_path is None or definition.line is None:
            return None
        if not module_path.is_relative_to(self._root):  # standard library or installed package
            return None
        return self._graph.node_at(module_path.relative_to(self._root).as_posix(), definition.line)


def jedi_precision(repo_root: Path, graph: CodeGraph, sample: int = 100, seed: int = 0) -> float:
    """Share of a random sample of the name graph's edges that Jedi confirms.

    An edge caller -> callee counts if Jedi resolves one of the call sites from which the
    NameResolver drew this edge to callee too. Raises ValueError if the sample is empty.
    """
    from liniennetz.graph.build import extract_calls, module_imports  # build imports this module

    edges = sorted((caller, callee) for caller, callees in graph.edges.items() for callee in callees)
    picked = sorted(random.Random(seed).sample(edges, min(sample, len(edges))))  # grouped by file
    if not picked:
        raise ValueError("Keine Kanten in der Stichprobe; die Jedi-Präzision ist nicht definiert.")
    callers = {caller: graph.nodes[caller] for caller, _ in picked}
    sites = extract_calls(repo_root, callers)
    paths = {node.path for node in callers.values()}
    names = NameResolver(graph.nodes, {path: module_imports(repo_root, path) for path in paths})
    jedi_resolver = JediResolver(repo_root, graph.nodes)
    hits = sum(
        any(callee in jedi_resolver.resolve(callers[caller], site)
            for site in sites.get(caller, []) if callee in names.resolve(callers[caller], site))
        for caller, callee in picked)
    return hits / len(picked)


def _may_call(caller: FunctionNode, callee: FunctionNode) -> bool:
    return caller.is_test or not callee.is_test
