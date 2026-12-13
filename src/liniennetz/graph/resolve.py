"""Resolvers that link a call site to function nodes, and a Jedi check of the name graph."""

from __future__ import annotations

import builtins
import random
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

import jedi

from liniennetz.config import AMBIGUOUS_MAX_CANDIDATES
from liniennetz.graph.model import CodeGraph, FunctionNode, node_id

if TYPE_CHECKING:
    from liniennetz.graph.build import CallSite

_FUNCTION_TYPES = frozenset({"function", "property"})
_BUILTIN_NAMES = frozenset(dir(builtins))
_CONTAINER_TYPES = (list, dict, set, frozenset, str, bytes, tuple)
# Method names of the builtin containers and strings, such as append, get or split (Ruling 64).
_CONTAINER_METHODS = frozenset(name for kind in _CONTAINER_TYPES for name in dir(kind)
                               if callable(getattr(kind, name)))
_OWN_RECEIVERS = frozenset({"self", "cls"})


class NameResolver:
    """Links a call by the called name alone: fast, but it guesses between functions of that name."""

    def __init__(self, nodes: dict[str, FunctionNode], imports: dict[str, set[str]],
                 bindings: dict[str, dict[str, set[str]]], outside: dict[str, set[str]] | None = None) -> None:
        """imports maps a file to the repo files it imports, bindings a file to the names its from-imports bind,
        outside a file to the names its imports bind only to modules outside the repo, as module_imports,
        import_bindings and outside_names give them."""
        self._nodes = nodes
        self._imports = imports
        self._bindings = bindings
        self._outside = outside or {}
        by_name: dict[str, list[FunctionNode]] = defaultdict(list)
        for node in nodes.values():
            by_name[node.qualname.rpartition(".")[2]].append(node)
        self._by_name = dict(by_name)

    def resolve(self, caller: FunctionNode, site: CallSite) -> set[str]:
        """Ids of the nodes that site may call.

        Rules in order: candidates are the nodes named site.name, test nodes only for a test caller,
        and for a plain-name call name(...) only module-level functions, since a bare name never
        resolves to class scope; self.name() takes the caller's own method if there is one; otherwise
        candidates in the same file, else in imported files, else all. A plain-name call of a builtin
        name such as range(...) takes the candidate in the same file, else the functions that a
        from-import of the caller's file binds to the name, else nothing: Python looks the name up in
        the module before the builtins (Ruling 37). For attribute calls (Ruling 64): a receiver bound in the
        caller's file only to an import from outside the repo, such as OmegaConf or np, links nothing; a method name
        of the builtin containers and strings, such as append or get, on a receiver other than self or cls takes
        only candidates in the same file. More than AMBIGUOUS_MAX_CANDIDATES link nothing.
        """
        candidates = [n for n in self._by_name.get(site.name, ())
                      if _may_call(caller, n) and (site.attribute or "." not in n.qualname)]
        own_class = caller.qualname.rpartition(".")[0]
        if site.receiver == "self" and own_class:
            own = self._nodes.get(node_id(caller.path, f"{own_class}.{site.name}"))
            if own is not None and _may_call(caller, own):
                return {own.id}
        if site.attribute and site.receiver in self._outside.get(caller.path, ()):
            return set()
        same_file = [n for n in candidates if n.path == caller.path]
        if not site.attribute and site.name in _BUILTIN_NAMES:
            chosen = same_file or self._bound(caller, site.name)
        elif site.attribute and site.name in _CONTAINER_METHODS and site.receiver not in _OWN_RECEIVERS:
            chosen = same_file
        else:
            imported = self._imports.get(caller.path, set())
            chosen = same_file or [n for n in candidates if n.path in imported] or candidates
        if len(chosen) > AMBIGUOUS_MAX_CANDIDATES:
            return set()
        return {n.id for n in chosen}

    def _bound(self, caller: FunctionNode, name: str) -> list[FunctionNode]:
        """Nodes that the from-imports of caller's file bind to name, if caller may call them."""
        ids = self._bindings.get(caller.path, {}).get(name, ())
        return [node for i in sorted(ids) if (node := self._nodes.get(i)) is not None and _may_call(caller, node)]


class JediResolver:
    """Links a call to the nodes that Jedi's goto finds: slower, but it follows types and imports.

    Only definitions of functions inside the repo count. A nested function belongs to its enclosing
    node; parameters, variables and classes link nothing. A call site at which Jedi raises stays unresolved and is
    counted in errors (Ruling 62).
    """

    def __init__(self, repo_root: Path, nodes: dict[str, FunctionNode]) -> None:
        self._root = repo_root.resolve()
        src = self._root / "src"  # src layout: tests import the package from there
        self._project = jedi.Project(self._root, added_sys_path=[src] if src.is_dir() else [])
        self._graph = CodeGraph(nodes, {})
        self._script_path: str | None = None
        self._script: jedi.Script | None = None
        self.errors = 0

    def resolve(self, caller: FunctionNode, site: CallSite) -> set[str]:
        return self.nodes_of(self.goto(caller, site))

    def goto(self, caller: FunctionNode, site: CallSite) -> list[jedi.api.classes.Name]:
        """All definitions that Jedi's goto finds for site, in or outside the repo, of any type.

        If Jedi raises (on pandas, e.g. "lambda is not named" or a KeyError of its process-wide state), none: the
        error is counted, and the file gets a fresh Script for its next call site.
        """
        try:
            return self._script_for(caller.path).goto(site.line, site.col, follow_imports=True)
        except Exception:
            self.errors += 1
            self._script = self._script_path = None
            return []

    def nodes_of(self, definitions: list[jedi.api.classes.Name]) -> set[str]:
        """Ids of the nodes that hold the function definitions among definitions. Jedi infers a definition's type
        lazily, so reading it can raise too: such a definition links nothing, and the call counts one error."""
        found, failed = set(), False
        for definition in definitions:
            try:
                node = self._node_of(definition)
            except Exception:
                failed = True
                continue
            if node is not None:
                found.add(node.id)
        self.errors += failed
        return found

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


@dataclass(frozen=True)
class EdgeCheck:
    """Jedi's verdict on a sample of the name graph's edges, as numbers of edges.

    confirmed: Jedi resolves a call site behind the edge to the callee; contradicted: not confirmed, but
    Jedi finds a definition at these sites (in or outside the repo, e.g. a builtin); unresolved: Jedi
    finds no definition at all.
    """

    confirmed: int
    contradicted: int
    unresolved: int

    @property
    def sample(self) -> int:
        return self.confirmed + self.contradicted + self.unresolved

    @property
    def resolved(self) -> int:
        """Edges that Jedi resolves: confirmed or contradicted."""
        return self.confirmed + self.contradicted

    @property
    def precision(self) -> float:
        """The plan's Jedi precision: the confirmed share of the sample."""
        return self.confirmed / self.sample

    @property
    def resolved_precision(self) -> float | None:
        """Confirmed share of the edges Jedi resolves; None without any."""
        return self.confirmed / self.resolved if self.resolved else None


def jedi_edge_check(repo_root: Path, graph: CodeGraph, sample: int = 100, seed: int = 0) -> EdgeCheck:
    """Jedi's verdict on a random sample of the name graph's edges, drawn with seed.

    An edge caller -> callee is checked at the call sites from which the NameResolver drew it; an edge
    it draws from none (e.g. in a Jedi graph) counts as unresolved. Raises ValueError if the sample is
    empty.
    """
    from liniennetz.graph.build import extract_calls, name_resolver  # build imports this module

    edges = sorted((caller, callee) for caller, callees in graph.edges.items() for callee in callees)
    picked = sorted(random.Random(seed).sample(edges, min(sample, len(edges))))  # grouped by file
    if not picked:
        raise ValueError("Keine Kanten in der Stichprobe; die Jedi-Präzision ist nicht definiert.")
    callers = {caller: graph.nodes[caller] for caller, _ in picked}
    sites = extract_calls(repo_root, callers)
    names = name_resolver(repo_root, graph.nodes, sorted({node.path for node in callers.values()}))
    jedi_resolver = JediResolver(repo_root, graph.nodes)
    outcomes = Counter(_edge_outcome(names, jedi_resolver, callers[caller], callee, sites.get(caller, []))
                       for caller, callee in picked)
    return EdgeCheck(outcomes["confirmed"], outcomes["contradicted"], outcomes["unresolved"])


def jedi_precision(repo_root: Path, graph: CodeGraph, sample: int = 100, seed: int = 0) -> float:
    """Share of a random sample of the name graph's edges that Jedi confirms (EdgeCheck.precision).

    An edge caller -> callee counts if Jedi resolves one of the call sites from which the
    NameResolver drew this edge to callee too. Raises ValueError if the sample is empty.
    """
    return jedi_edge_check(repo_root, graph, sample, seed).precision


def _edge_outcome(names: NameResolver, jedi_resolver: JediResolver, caller: FunctionNode, callee: str,
                  sites: list[CallSite]) -> str:
    """confirmed, contradicted or unresolved (see EdgeCheck) for the edge caller -> callee."""
    found = False
    for site in sites:
        if callee in names.resolve(caller, site):
            definitions = jedi_resolver.goto(caller, site)
            if callee in jedi_resolver.nodes_of(definitions):
                return "confirmed"
            found = found or bool(definitions)
    return "contradicted" if found else "unresolved"


def _may_call(caller: FunctionNode, callee: FunctionNode) -> bool:
    return caller.is_test or not callee.is_test
