"""Fix-Funktionen: the functions a gold patch changes, as node ids of the repo at its base commit."""

from __future__ import annotations

from collections.abc import Iterator

from unidiff import Hunk, PatchedFile, PatchSet
from unidiff.constants import DEV_NULL

from liniennetz.graph.build import index_source
from liniennetz.graph.model import CodeGraph, FunctionNode


def touched_files(patch: str) -> set[str]:
    """Paths at the base commit of the files the patch changes, renames or deletes.

    New files are left out: they do not exist at the base commit.
    """
    return {path for path, _ in _base_files(patch)}


def fix_functions(patch: str, sources: dict[str, str]) -> set[str]:
    """Node ids of the functions the patch changes; sources maps paths to their text at the base commit.

    Only *.py files that exist at the base commit, have an entry in sources and parse count, as in
    the Straßennetz. A removed line counts for the innermost function containing it. An added line
    counts for the function F of the preceding code line among the hunk's source lines if it is not
    blank, is indented deeper than F's def line, and no added code line since that source line was
    indented at most as deep: a new def, class, decorator or statement at F's level closes F. Code
    lines are neither blank nor comment-only. A comment-only source line opens F only while no F is
    open, so a hunk may start with comments inside F; it never closes or switches F. Blank lines
    neither open nor close F (Rulings 33 and 38).
    """
    fixes: set[str] = set()
    for path, patched_file in _base_files(patch):
        if not path.endswith(".py") or path not in sources:
            continue
        try:
            graph = CodeGraph(index_source(path, sources[path]), {})
        except (SyntaxError, ValueError):  # skipped in the Straßennetz too
            continue
        lines = sources[path].split("\n")
        for hunk in patched_file:
            fixes |= _hunk_fixes(hunk, path, graph, lines)
    return fixes


def _base_files(patch: str) -> Iterator[tuple[str, PatchedFile]]:
    """(path at the base commit, patched file) for each file of the patch that is not new."""
    for patched_file in PatchSet(patch):
        if patched_file.source_file != DEV_NULL:
            yield patched_file.source_file.removeprefix("a/"), patched_file


def _hunk_fixes(hunk: Hunk, path: str, graph: CodeGraph, lines: list[str]) -> set[str]:
    fixes: set[str] = set()
    owner: FunctionNode | None = None  # F; None outside functions and once F is closed
    for line in hunk:
        if line.is_removed or line.is_context:
            node = graph.node_at(path, line.source_line_no)
            if line.is_removed and node is not None:
                fixes.add(node.id)
            # Blank and comment-only lines neither close nor switch a block, as in Python. Such a line
            # after F's last statement lies in no function; lines appended after it still belong to F.
            # A comment only opens F when none is open, as when a hunk starts with comments inside F.
            if _is_code(line.value) or (owner is None and line.value.strip()):
                owner = node
        elif line.is_added and owner is not None and line.value.strip():
            # start_line is the def line or its first decorator, indented alike.
            if _indent(line.value) > _indent(lines[owner.start_line - 1]):
                fixes.add(owner.id)
            elif _is_code(line.value):
                owner = None
    return fixes


def _is_code(text: str) -> bool:
    """Whether a line is neither blank nor comment-only."""
    stripped = text.strip()
    return bool(stripped) and not stripped.startswith("#")


def _indent(text: str) -> int:
    """Width of the leading whitespace, tabs expanded to multiples of 8 as Python does."""
    expanded = text.expandtabs()
    return len(expanded) - len(expanded.lstrip())
