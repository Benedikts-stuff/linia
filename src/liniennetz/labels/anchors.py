"""Einstiege of a task: the functions its issue names, and how far they lie from its fix functions."""

from __future__ import annotations

import builtins
import re
from collections import deque
from collections.abc import Callable
from functools import partial

from liniennetz.config import HARD_MIN_DISTANCE
from liniennetz.graph.model import CodeGraph

FRAME = r'File "(?P<file>[^"]+)", line (?P<line>\d+), in (?P<func>[A-Za-z_]\w*)'   # -> f"{file}::{func}"
TICK = r'`(?P<tick>[A-Za-z_][\w.]*)(?:\([^`]*\))?`'                      # -> tick
CALL = r'\b(?P<call>[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*)\('                  # -> call
DOTTED = r'\b(?P<dotted>[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+)\b'               # -> dotted
_MENTION = re.compile("|".join((FRAME, TICK, CALL, DOTTED)))
# "import dask.array as da" and "from pandas import io as pio" in the issue's own code
_IMPORT_AS = re.compile(r'^[ \t]*(?:>>>[ \t]*)?(?:from[ \t]+(?P<pkg>[\w.]+)[ \t]+import[ \t]+(?P<name>\w+)'
                        r'|import[ \t]+(?P<module>[\w.]+))[ \t]+as[ \t]+(?P<alias>\w+)', re.M)
_IMPORT_LINE = re.compile(r'^[ \t]*(?:>>>[ \t]*)?(?:import|from)[ \t]+[\w.]+.*$', re.M)
_BUILTINS = frozenset(dir(builtins))


def extract_mentions(text: str) -> list[str]:
    """Function names in text, in text order without repeats.

    A traceback frame gives "file::function"; a name in backticks or before "(" and a dotted name
    such as Class.method give the name as written.
    """
    return list(dict.fromkeys(_mention(match) for match in _MENTION.finditer(text)))


def find_anchors(text: str, graph: CodeGraph) -> list[str]:
    """Ids of the functions that the mentions in text name, in text order without repeats.

    A mention counts only if exactly one non-test function fits it. A dotted mention without "::" that
    fits none or several is retried with its suffixes of at least two parts, longest first (Ruling 31):
    the first suffix that fits exactly one gives the anchor. So pandas.DataFrame.merge finds
    DataFrame.merge, while df.merge and np.array find nothing.

    After the hand check of 20 dev labels (runbook section 4): a traceback frame that fits several
    functions takes the one whose lines hold the frame's line; a bare name of a Python builtin
    (print, len) names no function of the repo; a dotted mention starts with the issue's own import
    aliases expanded (an alias of a package outside the repo names nothing in it) and, without a fit,
    is read as module path plus module-level name (_by_module_path).
    """
    # text order without repeats; a frame counts once per line, so two frames of one name stay two mentions
    mentions = dict.fromkeys((_mention(m), m["line"]) for m in _MENTION.finditer(_IMPORT_LINE.sub("", text)))
    aliases = _aliases(text)
    anchors = [a for mention, line in mentions if (a := _anchor(mention, line, aliases, graph))]
    return list(dict.fromkeys(anchors))


def _anchor(mention: str, line: str | None, aliases: dict[str, str], graph: CodeGraph) -> str | None:
    if mention in _BUILTINS:
        return None
    if "::" not in mention:
        head, dot, rest = mention.partition(".")
        if dot and head in aliases:
            mention = f"{aliases[head]}.{rest}"
            if mention.partition(".")[0] not in _roots(graph):
                return None  # np.squeeze after "import numpy as np"
    for name in _tries(mention):
        fitting = [i for i in _candidates(name, graph) if not graph.nodes[i].is_test]
        if len(fitting) > 1 and line is not None:
            fitting = [i for i in fitting if graph.nodes[i].start_line <= int(line) <= graph.nodes[i].end_line]
        if len(fitting) == 1:
            return fitting[0]
    return _by_module_path(mention, graph) if "." in mention and "::" not in mention else None


def _aliases(text: str) -> dict[str, str]:
    return {m["alias"]: m["module"] or f"{m['pkg']}.{m['name']}" for m in _IMPORT_AS.finditer(text)}


def _roots(graph: CodeGraph) -> set[str]:
    """Top-level packages and modules of the repo, as an import names them."""
    return {_module_parts(node.path)[0] for node in graph.nodes.values()}


def _module_parts(path: str) -> list[str]:
    parts = path.removeprefix("src/").removesuffix(".py").split("/")
    return parts[:-1] if parts[-1] == "__init__" and len(parts) > 1 else parts


def _by_module_path(mention: str, graph: CodeGraph) -> str | None:
    """The one non-test module-level function that a dotted mention names as module path plus name.

    The module path may be the module itself or a package above it (dask.array.squeeze lives in
    dask/array/routines.py) and may lack leading parts (core.graph_from_arraylike), but always keeps
    whole parts and at least one. The name after it must be the whole qualname. Longest module first.
    """
    parts = mention.split(".")
    for end in range(len(parts) - 1, 0, -1):
        qualname = ".".join(parts[end:])
        for start in range(end):
            module = parts[start:end]
            fitting = [i for i in graph.by_name(qualname) if graph.nodes[i].qualname == qualname
                       and not graph.nodes[i].is_test and _has_run(_module_parts(graph.nodes[i].path), module)]
            if len(fitting) == 1:
                return fitting[0]
    return None


def _has_run(parts: list[str], run: list[str]) -> bool:
    return any(parts[k:k + len(run)] == run for k in range(len(parts) - len(run) + 1))


def distance(graph: CodeGraph, anchors: list[str], fixes: set[str]) -> int | None:
    """Call edges from the anchors to the nearest fix function; None without anchors or connection."""
    return path_distance(nearest_fix_path(graph, anchors, fixes))


def path_distance(path: list[str] | None) -> int | None:
    """Call edges of a path from nearest_fix_path; None without a path."""
    return None if path is None else len(path) - 1


def is_hard(dist: int | None) -> bool:
    return dist is None or dist >= HARD_MIN_DISTANCE


def nearest_fix_path(graph: CodeGraph, anchors: list[str], fixes: set[str]) -> list[str] | None:
    """Shortest path from an anchor to the nearest fix function; None without anchors or connection.

    The search follows calls forward and ignores their direction only if that finds no fix function.
    Both passes step only between non-test functions (CodeGraph.non_test_neighbours, Ruling 22): a
    test that calls an anchor and a fix function does not connect them, and a fix function that is a
    test function is never reached. Ties go by breadth-first order: anchors as given, neighbours
    sorted by id.
    """
    if not any(fix in anchors or (fix in graph.nodes and not graph.nodes[fix].is_test) for fix in fixes):
        return None  # no fix function the search can reach (none in the graph, or only tests): spares the search
    for neighbours in (graph.non_test_neighbours, partial(graph.non_test_neighbours, undirected=True)):
        if (path := _breadth_first(anchors, fixes, neighbours)) is not None:
            return path
    return None


def _mention(match: re.Match[str]) -> str:
    if match["file"] is not None:
        return f"{match['file']}::{match['func']}"
    return match["tick"] or match["call"] or match["dotted"]


def _tries(mention: str) -> list[str]:
    """The mention and, if dotted and without "::", its suffixes of two or more parts, longest first."""
    if "::" in mention:
        return [mention]
    parts = mention.split(".")
    return [mention, *(".".join(parts[i:]) for i in range(1, len(parts) - 1))]


def _candidates(mention: str, graph: CodeGraph) -> list[str]:
    """Ids a mention may mean.

    "file::name" is a node id or else a function called name whose path ends the file path. Other
    mentions go to by_name, which matches whole name parts: Service.place does not fit OrderService.place.
    """
    if "::" not in mention:
        return graph.by_name(mention)
    if mention in graph.nodes:
        return [mention]
    file, _, name = mention.rpartition("::")
    return [i for i in graph.by_name(name) if _is_path_end(graph.nodes[i].path, file)]


def _is_path_end(path: str, file: str) -> bool:
    """Whether the repo path ends the file path of a traceback, which may be absolute or a Windows path.

    A path in a src layout also counts without src/, as the installed package shows it.
    """
    file = file.replace("\\", "/")
    return any(file == end or file.endswith("/" + end) for end in (path, path.removeprefix("src/")))


def _breadth_first(starts: list[str], goals: set[str],
                   neighbours: Callable[[str], set[str]]) -> list[str] | None:
    """Path from a start to the first goal that a breadth-first search reaches."""
    parent: dict[str, str | None] = dict.fromkeys(starts)
    if (start := next((s for s in parent if s in goals), None)) is not None:
        return [start]
    queue = deque(parent)
    while queue:
        node = queue.popleft()
        for nxt in sorted(neighbours(node)):
            if nxt not in parent:
                parent[nxt] = node
                if nxt in goals:  # first goal found is the first one a FIFO queue would reach
                    return _unwind(nxt, parent)
                queue.append(nxt)
    return None


def _unwind(goal: str, parent: dict[str, str | None]) -> list[str]:
    path: list[str] = []
    node: str | None = goal
    while node is not None:
        path.append(node)
        node = parent[node]
    return path[::-1]
