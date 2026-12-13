"""Einstiege of a task: the functions its issue names, and how far they lie from its fix functions."""

from __future__ import annotations

import re
from collections import deque
from collections.abc import Callable
from functools import partial

from liniennetz.config import HARD_MIN_DISTANCE
from liniennetz.graph.model import CodeGraph

FRAME = r'File "(?P<file>[^"]+)", line \d+, in (?P<func>[A-Za-z_]\w*)'   # -> f"{file}::{func}"
TICK = r'`(?P<tick>[A-Za-z_][\w.]*)(?:\([^`]*\))?`'                      # -> tick
CALL = r'\b(?P<call>[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*)\('                  # -> call
DOTTED = r'\b(?P<dotted>[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+)\b'               # -> dotted
_MENTION = re.compile("|".join((FRAME, TICK, CALL, DOTTED)))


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
    """
    anchors: list[str] = []
    for mention in extract_mentions(text):
        for name in _tries(mention):
            fitting = [i for i in _candidates(name, graph) if not graph.nodes[i].is_test]
            if len(fitting) == 1:
                anchors.append(fitting[0])
                break
    return list(dict.fromkeys(anchors))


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
