"""Function index of a repo, read with Python's ast."""

from __future__ import annotations

import ast
import os
from collections.abc import Iterator
from pathlib import Path

from liniennetz.graph.model import FunctionNode, node_id

_SKIP_DIRS = frozenset({"venv", "env", "build", "dist", "node_modules", "site-packages", "__pycache__"})
_TEST_DIRS = frozenset({"tests", "test"})
_FunctionDef = ast.FunctionDef | ast.AsyncFunctionDef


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

    A file is skipped if it is not UTF-8 or does not parse.
    """
    nodes: dict[str, FunctionNode] = {}
    skipped: list[str] = []
    for path in _python_files(repo_root):
        try:
            nodes.update(index_source(path, (repo_root / path).read_text(encoding="utf-8")))
        except (SyntaxError, ValueError):  # ValueError includes UnicodeDecodeError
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


def _python_files(repo_root: Path) -> list[str]:
    """Sorted relative POSIX paths of all *.py files outside hidden and tool folders."""
    paths: list[str] = []
    for folder, subfolders, files in os.walk(repo_root, onerror=_raise):
        subfolders[:] = [d for d in subfolders if not d.startswith(".") and d not in _SKIP_DIRS]
        rel = Path(folder).relative_to(repo_root)
        paths += [(rel / f).as_posix() for f in files if f.endswith(".py")]
    return sorted(paths)


def _raise(error: OSError) -> None:
    raise error  # os.walk would otherwise ignore a missing root and yield an empty index
