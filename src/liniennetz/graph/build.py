"""Function index, call sites and imports of a repo, read with Python's ast, and its Straßennetz."""

from __future__ import annotations

import ast
import os
from collections import defaultdict
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path

from liniennetz.graph.model import CodeGraph, FunctionNode, node_id
from liniennetz.graph.resolve import JediResolver, NameResolver

_SKIP_DIRS = frozenset({"node_modules", "site-packages", "__pycache__"})  # at every depth, as dot folders
_ROOT_SKIP_DIRS = frozenset({"venv", "env", "build", "dist"})  # only at the root: deeper, maybe packages
_TEST_DIRS = frozenset({"tests", "test"})
_SOURCE_ROOTS = ("", "src/")  # absolute imports: the repo root and a src layout
_FunctionDef = ast.FunctionDef | ast.AsyncFunctionDef


@dataclass(frozen=True)
class CallSite:
    """Call in a function body. line is 1-based, col the 0-based character column of the called name.

    attribute is True for obj.name(...), whose position is that of name and whose receiver is obj
    if obj is a plain name; a plain-name call name(...) has attribute False and receiver None.
    """

    name: str
    line: int
    col: int
    receiver: str | None
    attribute: bool


def build_graph(repo_root: Path, resolver: str = "name") -> CodeGraph:
    """Straßennetz of the repo: all function nodes and the call edges that resolver finds.

    resolver is "name" (NameResolver) or "jedi" (JediResolver: more precise, much slower). The graph names its
    resolver and, for Jedi, the call sites at which Jedi raised; they stay unresolved (Ruling 62).
    """
    if resolver not in ("name", "jedi"):
        raise ValueError(f"Unbekannter Resolver {resolver!r}; erlaubt sind 'name' und 'jedi'.")
    nodes, skipped = index_functions(repo_root)
    jedi_resolver = JediResolver(repo_root, nodes) if resolver == "jedi" else None
    if jedi_resolver is None:
        resolve = name_resolver(repo_root, nodes, sorted({node.path for node in nodes.values()})).resolve
    else:
        resolve = jedi_resolver.resolve
    edges: dict[str, set[str]] = {}
    for caller, sites in extract_calls(repo_root, nodes).items():
        if callees := {callee for site in sites for callee in resolve(nodes[caller], site)}:
            edges[caller] = callees
    return CodeGraph(nodes, edges, skipped, resolver, jedi_resolver.errors if jedi_resolver else 0)


def extract_calls(repo_root: Path, nodes: dict[str, FunctionNode]) -> dict[str, list[CallSite]]:
    """Call sites in the body of each node, in source order, calls in nested functions included.

    Decorators and default values are not part of the body. Raises like index_source if a file
    does not parse.
    """
    calls: dict[str, list[CallSite]] = {}
    for path in sorted({node.path for node in nodes.values()}):
        source = _read(repo_root, path)
        lines = source.split("\n")
        for qualname, fn in _definitions(_parse(path, source)):
            if (nid := node_id(path, qualname)) in nodes:
                calls.setdefault(nid, []).extend(_call_sites(fn, lines))
    return {nid: sorted(sites, key=lambda site: (site.line, site.col)) for nid, sites in calls.items()}


def module_imports(repo_root: Path, path: str) -> set[str]:
    """Repo files of the modules that the file path imports, anywhere in the file.

    import x.y and from x.y import z give x/y.py or x/y/__init__.py, from x import y also the
    submodule x/y. Relative imports count from the package of path; absolute imports are also
    looked up below src/.
    """
    return _scan_imports(repo_root, path).files


def import_bindings(repo_root: Path, path: str) -> dict[str, set[str]]:
    """Names that the from-imports of the file path bind, anywhere in the file, each with the ids it may stand for.

    from x import y binds y, from x import y as z binds z, both to the id of a module-level function y in a
    repo file of x as module_imports finds it. The ids need not be nodes (y may be a class or a submodule);
    NameResolver keeps only those that are. import x and star imports bind no function here.
    """
    return _scan_imports(repo_root, path).bindings


def outside_names(repo_root: Path, path: str) -> set[str]:
    """Names that the imports of the file path bind only to modules outside the repo (Ruling 64), anywhere in the file.

    import x binds x, import x.y as z binds z, from x import y binds y (or its alias): to a module outside the repo
    if no repo file or folder below the repo root or src/ has the top-level name of x. Relative imports stay in the
    repo, and a name that an import binds to the repo as well (e.g. in try/except ImportError) is left out.
    """
    return _scan_imports(repo_root, path).outside


def name_resolver(repo_root: Path, nodes: dict[str, FunctionNode], paths: Iterable[str]) -> NameResolver:
    """NameResolver over nodes with the imports, import bindings and outside names of the callers' files paths, one
    parse each."""
    scans = {path: _scan_imports(repo_root, path) for path in paths}
    return NameResolver(nodes, {path: scan.files for path, scan in scans.items()},
                        {path: scan.bindings for path, scan in scans.items()},
                        {path: scan.outside for path, scan in scans.items()})


def is_test_path(path: str) -> bool:
    """A folder named tests or test, or a file test_*.py, *_test.py or conftest.py."""
    parts = path.split("/")
    name = parts[-1]
    return (any(part in _TEST_DIRS for part in parts) or name.startswith("test_")
            or name.endswith("_test.py") or name == "conftest.py")


def index_source(path: str, source: str) -> dict[str, FunctionNode]:
    """Module-level functions and methods of one file, keyed by node id, in source order.

    Raises SyntaxError or ValueError if source does not parse.
    """
    is_test = is_test_path(path)
    nodes: dict[str, FunctionNode] = {}
    for qualname, fn in _definitions(_parse(path, source)):
        nid = node_id(path, qualname)
        start, end = min([fn.lineno, *(d.lineno for d in fn.decorator_list)]), fn.end_lineno
        if (earlier := nodes.get(nid)) is not None:  # e.g. @overload stubs or a property setter
            start, end = min(start, earlier.start_line), max(end, earlier.end_line)
        nodes[nid] = FunctionNode(nid, path, qualname, start, end, is_test)
    return nodes


def index_functions(repo_root: Path) -> tuple[dict[str, FunctionNode], list[str]]:
    """Nodes of all *.py files below repo_root and the sorted relative paths of skipped files.

    A file is skipped if it cannot be read (Ruling 62), is not UTF-8 or does not parse.
    """
    nodes: dict[str, FunctionNode] = {}
    skipped: list[str] = []
    for path in _python_files(repo_root):
        try:
            nodes.update(index_source(path, (repo_root / path).read_text(encoding="utf-8")))
        except (OSError, SyntaxError, ValueError):  # ValueError includes UnicodeDecodeError
            skipped.append(path)
    return nodes, skipped


def _parse(path: str, source: str) -> ast.Module:
    try:
        return ast.parse(source.removeprefix("\ufeff"), filename=path)  # Python itself accepts a UTF-8 BOM
    except RecursionError as error:  # e.g. thousands of chained "+" in generated code
        raise SyntaxError(f"{path}: zu tief verschachtelt für ast") from error


def _definitions(node: ast.AST, prefix: str = "") -> Iterator[tuple[str, _FunctionDef]]:
    """(qualname, def) of each function in module or class scope below node, in source order.

    Blocks such as if, try, with, for and match keep the scope, as in Python's __qualname__.
    Function bodies are not entered: nested functions and classes belong to the enclosing function.
    """
    for child in ast.iter_child_nodes(node):
        if isinstance(child, _FunctionDef):
            yield prefix + child.name, child
        elif isinstance(child, ast.ClassDef):
            yield from _definitions(child, f"{prefix}{child.name}.")
        elif isinstance(child, (ast.stmt, ast.excepthandler, ast.match_case)):
            yield from _definitions(child, prefix)


@dataclass(frozen=True)
class _Imports:
    """module_imports (files), import_bindings (bindings) and outside_names (outside) of one file."""

    files: set[str]
    bindings: dict[str, set[str]]
    outside: set[str]


def _scan_imports(repo_root: Path, path: str) -> _Imports:
    package = path.split("/")[:-1]
    absolute_roots = tuple(root for root in _SOURCE_ROOTS if (repo_root / root).is_dir())
    found: set[str] = set()
    bound: dict[str, set[str]] = defaultdict(set)
    outside: set[str] = set()
    inside: set[str] = set()
    for node in ast.walk(_parse(path, _read(repo_root, path))):
        if isinstance(node, ast.Import):
            for alias in node.names:
                parts = alias.name.split(".")
                found |= _module_files(repo_root, parts, absolute_roots)
                in_repo = _in_repo(repo_root, parts[0], absolute_roots)
                (inside if in_repo else outside).add(alias.asname or parts[0])
        elif isinstance(node, ast.ImportFrom) and (base := _import_base(package, node)) is not None:
            roots = absolute_roots if node.level == 0 else ("",)
            modules = _module_files(repo_root, base, roots)
            found |= modules
            package_roots = tuple(root for root in roots if (repo_root / root / "/".join(base)).is_dir())
            in_repo = node.level > 0 or (bool(base) and _in_repo(repo_root, base[0], absolute_roots))
            for alias in node.names:
                if alias.name != "*":
                    found |= _module_files(repo_root, [*base, alias.name], package_roots)
                    if modules:
                        bound[alias.asname or alias.name] |= {node_id(module, alias.name) for module in modules}
                    (inside if in_repo else outside).add(alias.asname or alias.name)
    return _Imports(found, dict(bound), outside - inside)


def _in_repo(repo_root: Path, top: str, roots: tuple[str, ...]) -> bool:
    """Whether the top-level module top is the repo's: a file top.py or a folder top (a namespace package too)."""
    return any((repo_root / f"{root}{top}.py").is_file() or (repo_root / f"{root}{top}").is_dir() for root in roots)


def _read(repo_root: Path, path: str) -> str:
    """Text of a repo file without a UTF-8 BOM, which _parse strips too, so columns match the ast."""
    return (repo_root / path).read_text(encoding="utf-8").removeprefix("\ufeff")


def _call_sites(fn: _FunctionDef, lines: list[str]) -> Iterator[CallSite]:
    for statement in fn.body:
        for node in ast.walk(statement):
            if isinstance(node, ast.Call) and (site := _call_site(node.func, lines)) is not None:
                yield site


def _call_site(func: ast.expr, lines: list[str]) -> CallSite | None:
    """Site of a call of a plain name or an attribute; other callees such as f()() have no name."""
    if isinstance(func, ast.Name):
        return CallSite(func.id, func.lineno, _char_col(lines[func.lineno - 1], func.col_offset), None, False)
    if isinstance(func, ast.Attribute):
        line = func.end_lineno
        col = _char_col(lines[line - 1], func.end_col_offset) - len(func.attr)
        receiver = func.value.id if isinstance(func.value, ast.Name) else None
        return CallSite(func.attr, line, col, receiver, True)
    return None


def _char_col(text: str, byte_col: int) -> int:
    """ast counts columns in UTF-8 bytes, Jedi in characters."""
    return byte_col if text.isascii() else len(text.encode("utf-8")[:byte_col].decode("utf-8"))


def _import_base(package: list[str], node: ast.ImportFrom) -> list[str] | None:
    """Module path parts of a from-import; None if a relative import climbs above the repo root."""
    module = node.module.split(".") if node.module else []
    if node.level == 0:
        return module
    up = node.level - 1
    if up > len(package):
        return None
    return package[: len(package) - up] + module


def _module_files(repo_root: Path, parts: list[str], roots: tuple[str, ...]) -> set[str]:
    if not parts:
        return set()
    stem = "/".join(parts)
    candidates = (f"{root}{stem}{suffix}" for root in roots for suffix in (".py", "/__init__.py"))
    return {candidate for candidate in candidates if (repo_root / candidate).is_file()}


def _python_files(repo_root: Path) -> list[str]:
    """Sorted relative POSIX paths of all *.py files outside hidden and tool folders, symlinks left out.

    Folders starting with "." and those in _SKIP_DIRS are skipped at every depth, those in
    _ROOT_SKIP_DIRS only directly below repo_root (e.g. conan/tools/env is a package). A symlinked
    file, perhaps a broken one, is no file of the repo's own (Ruling 62); os.walk enters no symlinked folder.
    """
    paths: list[str] = []
    for folder, subfolders, files in os.walk(repo_root, onerror=_raise):
        rel = Path(folder).relative_to(repo_root)
        skip = (_SKIP_DIRS | _ROOT_SKIP_DIRS) if not rel.parts else _SKIP_DIRS
        subfolders[:] = [d for d in subfolders if not d.startswith(".") and d not in skip]
        paths += [(rel / f).as_posix() for f in files if f.endswith(".py") and not Path(folder, f).is_symlink()]
    return sorted(paths)


def _raise(error: OSError) -> None:
    raise error  # os.walk would otherwise ignore a missing root and yield an empty index
