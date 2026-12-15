"""Einstiege of a task: the functions its issue names, and how far they lie from its fix functions."""

from __future__ import annotations

import builtins
import re
from collections import deque
from collections.abc import Callable
from functools import partial

from liniennetz.config import HARD_MIN_DISTANCE
from liniennetz.graph.model import CodeGraph, FunctionNode, innermost

FRAME = r'File "(?P<file>[^"]+)", line (?P<line>\d+), in (?P<func>[A-Za-z_]\w*)'   # -> f"{file}::{func}"
# a frame without ", in <function>" (TorchScript)                          -> f"{file}::", found by its line
BARE_FRAME = r'File "(?P<bfile>[^"]+)", line (?P<bline>\d+)(?!\d|, in )'
TICK = r'`(?P<tick>[A-Za-z_][\w.]*)(?P<tickcall>\([^`]*\))?`'             # -> tick
CALL = r'\b(?P<call>[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*)\('                  # -> call
DOTTED = r'\b(?P<dotted>[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+)\b'               # -> dotted
_MENTION = re.compile("|".join((FRAME, BARE_FRAME, TICK, CALL, DOTTED)))
# the source line a traceback prints below a frame: its calls name what runs there, not what the issue means
_FRAME_SOURCE = re.compile(r'(?P<frame>File "[^"\n]+", line \d+[^\n]*\n)(?![ \t]*File ")[ \t]+[^\n]*')
# "import dask.array as da" and "from pandas import io as pio" in the issue's own code
_IMPORT_AS = re.compile(r'^[ \t]*(?:>>>[ \t]*)?(?:from[ \t]+(?P<pkg>[\w.]+)[ \t]+import[ \t]+(?P<name>\w+)'
                        r'|import[ \t]+(?P<module>[\w.]+))[ \t]+as[ \t]+(?P<alias>\w+)', re.M)
# "from pydantic.alias_generators import to_camel, to_snake" in the issue's own code
_FROM_IMPORT = re.compile(r'^[ \t]*(?:>>>[ \t]*)?from[ \t]+(?P<pkg>[A-Za-z_][\w.]*)[ \t]+import[ \t]+\(?'
                          r'(?P<names>\w+(?:[ \t]*,[ \t]*\w+)*)[ \t]*,?[ \t]*\)?[ \t]*\r?$', re.M)
# the aliases the projects' own docs use; they count only in a repo that has the package (dask, pandas)
_USUAL_ALIASES = {"np": "numpy", "pd": "pandas", "da": "dask.array", "dd": "dask.dataframe", "db": "dask.bag"}
_IMPORT_LINE = re.compile(r'^[ \t]*(?:>>>[ \t]*)?(?:import|from)[ \t]+[\w.]+.*$', re.M)
_BUILTINS = frozenset(dir(builtins))


def extract_mentions(text: str) -> list[str]:
    """Function names in text, in text order without repeats.

    A traceback frame gives "file::function", one without ", in function" "file::"; a name in backticks or
    before "(" and a dotted name such as Class.method give the name as written.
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

    After the second hand check (Jedi graphs, 40 dev labels): a frame without ", in function" (TorchScript)
    names the innermost function holding its line; the source line printed below a frame names nothing; a
    name the issue imports with "from x import name" is read as x.name first; the usual aliases da, dd, db
    and pd count without an import in a repo that has the package; a call of a module path plus a name may
    name a method of that very module if no module-level function fits (`groupby.size()`).
    A frame whose function is no node (nested, renamed, <lambda>) still names nothing: the issue's version
    may number the lines differently than the base commit.
    """
    # text order without repeats; a frame counts once per line, so two frames of one name stay two mentions
    lines = _IMPORT_LINE.sub("", _FRAME_SOURCE.sub(r"\g<frame>", text))
    mentions = dict.fromkeys((_mention(m), m["line"] or m["bline"], bool(m["call"] or m["tickcall"]))
                             for m in _MENTION.finditer(lines))
    aliases = _aliases(text, graph)
    anchors = [a for mention, line, called in mentions if (a := _anchor(mention, line, called, aliases, graph))]
    return list(dict.fromkeys(anchors))


def _anchor(mention: str, line: str | None, called: bool, aliases: dict[str, str], graph: CodeGraph) -> str | None:
    if mention in _BUILTINS:
        return None
    if "::" not in mention:
        head, dot, rest = mention.partition(".")
        if head in aliases:
            full = aliases[head] + dot + rest
            if full.partition(".")[0] not in _roots(graph):
                return None  # np.squeeze after "import numpy as np"
            if found := _fit(full, line, called, graph):
                return found  # else the mention as written, as before the alias rules
    return _fit(mention, line, called, graph)


def _fit(mention: str, line: str | None, called: bool, graph: CodeGraph) -> str | None:
    if mention.endswith("::"):
        return _holding_line(mention[:-2], line, graph)
    for name in _tries(mention):
        fitting = [i for i in _candidates(name, graph) if not graph.nodes[i].is_test]
        if len(fitting) > 1 and line is not None:
            fitting = [i for i in fitting if graph.nodes[i].start_line <= int(line) <= graph.nodes[i].end_line]
        if len(fitting) == 1:
            return fitting[0]
    return _by_module_path(mention, graph, methods=called) if "." in mention and "::" not in mention else None


def _holding_line(file: str, line: str | None, graph: CodeGraph) -> str | None:
    """The innermost non-test function of the file that holds line; None outside all (module code)."""
    if line is None:
        return None
    holding = [n for n in graph.nodes.values() if not n.is_test and _is_path_end(n.path, file)
               and n.start_line <= int(line) <= n.end_line]
    return node.id if (node := innermost(holding)) else None


def _aliases(text: str, graph: CodeGraph) -> dict[str, str]:
    """Head of a mention -> what it stands for: the usual aliases of a package the repo has, then the issue's own
    "from x import name" and "import ... as" lines."""
    roots = _roots(graph)
    usual = {alias: full for alias, full in _USUAL_ALIASES.items() if full.partition(".")[0] in roots}
    imported = {name: f"{m['pkg']}.{name}" for m in _FROM_IMPORT.finditer(text)
                for name in re.split(r"[ \t]*,[ \t]*", m["names"])}
    own = {m["alias"]: m["module"] or f"{m['pkg']}.{m['name']}" for m in _IMPORT_AS.finditer(text)}
    return usual | imported | own


def _roots(graph: CodeGraph) -> set[str]:
    """Top-level packages and modules of the repo, as an import names them."""
    return {_module_parts(node.path)[0] for node in graph.nodes.values()}


def _module_parts(path: str) -> list[str]:
    parts = path.removeprefix("src/").removesuffix(".py").split("/")
    return parts[:-1] if parts[-1] == "__init__" and len(parts) > 1 else parts


def _by_module_path(mention: str, graph: CodeGraph, methods: bool = False) -> str | None:
    """The one non-test module-level function that a dotted mention names as module path plus name.

    The module path may be the module itself or a package above it (dask.array.squeeze lives in
    dask/array/routines.py) and may lack leading parts (core.graph_from_arraylike), but always keeps
    whole parts and at least one. The name after it must be the whole qualname. Longest module first.
    With methods (a call) and only if that finds none, the name may also end the qualname of a method
    whose module path ends in the given one: groupby.size() names DataFrameGroupBy.size of
    modin/pandas/groupby.py if no other size lies in a module called groupby.
    """
    parts = mention.split(".")
    for whole in (True, False)[:1 + methods]:
        for end in range(len(parts) - 1, 0, -1):
            qualname = ".".join(parts[end:])
            for start in range(end):
                module = parts[start:end]
                fitting = [i for i in graph.by_name(qualname) if not graph.nodes[i].is_test
                           and _in_module(graph.nodes[i], qualname, module, whole)]
                if len(fitting) == 1:
                    return fitting[0]
    return None


def _in_module(node: FunctionNode, qualname: str, module: list[str], whole: bool) -> bool:
    parts = _module_parts(node.path)
    if whole:
        return node.qualname == qualname and _has_run(parts, module)
    return "." in node.qualname and parts[-len(module):] == module  # a method; functions had their turn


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
    if match["bfile"] is not None:
        return f"{match['bfile']}::"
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
