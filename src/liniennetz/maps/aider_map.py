"""Regel-Karte K1 from aider's own repo-map ranking, and PageRank on the Straßennetz as a stand-in for it.

K1 scores come from run_aider_ranking and ranking_scores (Ruling 23). run_aider_map, parse_aider_map and aider_scores
read the map that `aider --show-repo-map` prints, sorted by file path; they stay as the cross-check of the ranking.
That map shows the top of the ranking, plus the first lines of the scopes around it.
"""

from __future__ import annotations

import fcntl
import json
import os
import re
import shutil
import subprocess
import tempfile
from collections import defaultdict
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import networkx as nx

from liniennetz.config import SEED
from liniennetz.graph.model import CodeGraph, FunctionNode, node_id

_AIDER_TIMEOUT = 600  # seconds
_AIDER_FLAGS = (
    # Pinned, or aider picks the model by the API keys and configuration it finds. The model's
    # tokenizer counts the budget, and only with a known context window does aider multiply the
    # budget when no files are in the chat; 2 is aider's default multiplier.
    "--model", "gpt-4o",
    "--map-multiplier-no-files", "2",
    "--no-gitignore",  # do not add .aider* to the repo's .gitignore
    "--no-check-update",
    "--no-show-model-warnings",  # no checks and questions about the model and its key
    "--no-analytics",  # for this run only; --analytics-disable would change aider's settings for good
    "--no-pretty", "--no-fancy-input",  # plain text, no terminal handling on a pipe
    "--chat-history-file", os.devnull,  # both default to files in the repo
    "--input-history-file", os.devnull,
)
_CONSOLE_COLUMNS = "10000"  # aider cuts map lines at 100 characters; a narrower console wraps them
_RANKING_HELPER = Path(__file__).with_name("aider_rank.py")

_CODE, _OMITTED = "│", "⋮"
_DEF = re.compile(r"(?:async\s+)?def\s+(\w+)")
_CLASS = re.compile(r"class\s+(\w+)")
_BLOCK = re.compile(r"(?:if|elif|else|try|except|finally|with|for|while|match|case|async)\b")


@dataclass(frozen=True)
class RankedTag:
    """A definition in aider's ranking: its file (relative POSIX path), the 1-based line of its name, its name."""

    path: str
    line: int
    name: str


@dataclass(frozen=True)
class AiderRanking:
    """Aider's version and its ranked definitions, best first."""

    version: str
    tags: tuple[RankedTag, ...]


def run_aider_ranking(repo_root: Path) -> AiderRanking:
    """Aider's own repo-map ranking of the git work tree at repo_root, as the helper aider_rank.py prints it.

    The helper runs under the interpreter of the aider on PATH (the first line of its script), with -P so that the
    helper's folder shadows no module, and with a minimal environment: PATH (for git), an empty temporary HOME, a
    fixed PYTHONHASHSEED (aider's ranking iterates over sets of strings, so the seed makes it nearly repeatable) and
    litellm's bundled model cost map. So no configuration, key or .env file of the caller reaches aider, nothing is
    downloaded, no model is called and nothing is written into the work tree. Raises OSError if aider or its
    interpreter is missing, and RuntimeError with the helper's stderr if it fails, runs longer than 600 seconds or
    prints something unreadable.
    """
    command = [_aider_python(), "-P", str(_RANKING_HELPER), str(repo_root.resolve())]
    with tempfile.TemporaryDirectory(prefix="liniennetz-aider-") as home:
        env = {"PATH": os.environ.get("PATH", os.defpath), "HOME": home, "PYTHONHASHSEED": str(SEED),
               "LITELLM_LOCAL_MODEL_COST_MAP": "True"}
        try:
            result = subprocess.run(command, cwd=home, capture_output=True, text=True, timeout=_AIDER_TIMEOUT,
                                    env=env)
        except subprocess.TimeoutExpired as error:
            raise RuntimeError(f"Aider-Rangfolge für {repo_root} nach {_AIDER_TIMEOUT} s abgebrochen") from error
    if result.returncode != 0:
        raise RuntimeError(f"Aider-Rangfolge für {repo_root} fehlgeschlagen (Exit-Code {result.returncode}): "
                           f"{result.stderr.strip()}")
    return _parse_ranking(result.stdout)


def ranking_scores(tags: Iterable[RankedTag], graph: CodeGraph) -> dict[str, float]:
    """Score 1 - i/n of the i-th of the n non-test nodes that aider's ranked definitions name (from i = 0).

    A definition names the node of its file whose qualname ends in its name and whose lines include its line, the
    innermost if several. Definitions without such a node (classes, functions inside functions, other names) are
    dropped, and so are test nodes and nodes named again; the others keep their rank order.
    """
    index: dict[tuple[str, str], list[FunctionNode]] = defaultdict(list)
    for node in graph.nodes.values():
        index[node.path, node.qualname.rpartition(".")[2]].append(node)
    ids: dict[str, None] = {}
    for tag in tags:
        hits = [node for node in index.get((tag.path, tag.name), ()) if node.start_line <= tag.line <= node.end_line]
        named = max(hits, key=lambda node: (node.start_line, -node.end_line), default=None)
        if named is not None and not named.is_test:
            ids.setdefault(named.id)
    return {nid: 1 - i / len(ids) for i, nid in enumerate(ids)}


def run_aider_map(repo_root: Path, map_tokens: int) -> str:
    """What `aider --show-repo-map --map-tokens <map_tokens>` prints for the git work tree at repo_root.

    repo_root is the top of the work tree, where aider puts its files. The model is pinned to gpt-4o,
    whose tokenizer counts the budget; with no files in the chat, aider multiplies map_tokens by 2, so
    the map holds about twice map_tokens tokens. Aider stops before any model call, so a placeholder
    OPENAI_API_KEY is set if there is none. Its ranking iterates over sets of strings, so a fixed
    PYTHONHASHSEED makes the map nearly repeatable. The work tree stays as it was: the .aider* entries
    aider creates in repo_root (its tags cache) are removed again, and calls on the same tree take
    turns. Raises RuntimeError with aider's stderr if aider fails, and also if it runs longer than 600
    seconds.
    """
    command = ["aider", "--show-repo-map", "--map-tokens", str(map_tokens), *_AIDER_FLAGS]
    env = {**os.environ, "COLUMNS": _CONSOLE_COLUMNS, "PYTHONHASHSEED": str(SEED)}
    if not env.get("OPENAI_API_KEY"):
        env["OPENAI_API_KEY"] = "dummy"
    with _one_at_a_time(repo_root):
        before = _aider_entries(repo_root)
        try:
            result = subprocess.run(command, cwd=repo_root, input="", capture_output=True, text=True,
                                    timeout=_AIDER_TIMEOUT, env=env)
        except subprocess.TimeoutExpired as error:
            raise RuntimeError(f"aider --show-repo-map in {repo_root} nach {_AIDER_TIMEOUT} s "
                               "abgebrochen") from error
        finally:
            for name in _aider_entries(repo_root) - before:
                _remove(repo_root / name)
    if result.returncode != 0:
        raise RuntimeError(f"aider --show-repo-map in {repo_root} fehlgeschlagen "
                           f"(Exit-Code {result.returncode}): {result.stderr.strip()}")
    return result.stdout


def parse_aider_map(text: str) -> list[str]:
    """Ids of the functions in aider's repo map, in the order of the text, each once.

    A line "path.py:" opens a Python file; any other non-blank line that is neither code ("│…") nor an
    omission ("⋮…") closes it, e.g. the header of another language or a path aider cut at 100 characters.
    Code lines are read as Python scopes by their indentation: a def or class line, and a line that
    starts a block such as if or try, closes the scopes at its indentation or deeper; a def or class
    line then opens one. Other code lines, such as the rest of a multi-line header or the content of a
    multi-line string, leave the scopes alone. Functions and classes inside a function get no id,
    because the Straßennetz counts them as part of the enclosing function.
    """
    ids: dict[str, None] = {}
    path: str | None = None
    scopes: list[tuple[int, bool, str]] = []  # (indentation, is a function, name), innermost last
    for line in text.splitlines():
        if line.startswith(_CODE):
            code = line[len(_CODE):]
            stripped = code.lstrip()
            match = _DEF.match(stripped) or _CLASS.match(stripped)
            if path is None or not (match or _BLOCK.match(stripped)):
                continue
            indent = len(code) - len(stripped)
            while scopes and scopes[-1][0] >= indent:
                scopes.pop()
            if match:
                is_function, name = match.re is _DEF, match[1]
                if is_function and not any(function for _, function, _ in scopes):
                    classes = [scope_name for *_, scope_name in scopes]
                    ids[node_id(path, ".".join([*classes, name]))] = None
                scopes.append((indent, is_function, name))
        elif not line.startswith(_OMITTED) and line.strip():
            path = line.removesuffix(":") if line.endswith(".py:") else None
            scopes = []
    return list(ids)


def aider_scores(text: str, graph: CodeGraph) -> dict[str, float]:
    """Score 1 - i/n of the i-th of the n ids in aider's map that are nodes of graph (from i = 0).

    Ids that are not nodes of graph are dropped before counting; test functions are nodes and count.
    """
    ids = [nid for nid in parse_aider_map(text) if nid in graph.nodes]
    return {nid: 1 - i / len(ids) for i, nid in enumerate(ids)}


def pagerank_scores(graph: CodeGraph) -> dict[str, float]:
    """PageRank of each non-test node on the calls between non-test nodes (callers pass rank to callees).

    Nodes and edges go in sorted, so the same graph always gives the same scores.
    """
    nodes = graph.non_test_ids()
    non_test = set(nodes)
    calls = nx.DiGraph()
    calls.add_nodes_from(nodes)
    calls.add_edges_from((caller, callee) for caller in nodes
                         for callee in sorted(graph.callees(caller)) if callee in non_test)
    return nx.pagerank(calls)


def _aider_python() -> str:
    """The interpreter that the first line (#!) of the aider script on PATH names.

    Raises FileNotFoundError without an aider, or if that line names no interpreter by an absolute path alone.
    """
    script = shutil.which("aider")
    if script is None:
        raise FileNotFoundError("aider ist nicht installiert (nicht im PATH).")
    with open(script, "rb") as f:
        first = f.readline().decode("utf-8", "replace").strip()
    python = first.removeprefix("#!").strip()
    if not first.startswith("#!") or not os.path.isabs(python) or len(python.split()) != 1:
        raise FileNotFoundError(f"Interpreter von aider nicht gefunden: {script} beginnt mit {first!r}.")
    return python


def _parse_ranking(stdout: str) -> AiderRanking:
    """The helper's lines: aider's version, then one ranked definition each."""
    try:
        head, *rows = (json.loads(line) for line in stdout.splitlines())
        tags = tuple(RankedTag(row["path"], row["line"], row["name"]) for row in rows)
        return AiderRanking(head["aider_version"], tags)
    except (ValueError, KeyError, TypeError) as error:
        raise RuntimeError(f"Ausgabe der Aider-Rangfolge nicht lesbar: {error!r}") from error


@contextmanager
def _one_at_a_time(repo_root: Path) -> Iterator[None]:
    """Exclusive flock on the directory repo_root, for threads and processes alike."""
    fd = os.open(repo_root, os.O_RDONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)  # releases the lock


def _aider_entries(repo_root: Path) -> set[str]:
    return {entry.name for entry in repo_root.glob(".aider*")}


def _remove(path: Path) -> None:
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    else:
        path.unlink()
