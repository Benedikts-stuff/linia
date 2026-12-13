import pytest
from liniennetz.graph.build import build_graph
from liniennetz.maps.aider_map import aider_scores, pagerank_scores, parse_aider_map
from tests.helpers import FIX, FIXDIR

SAMPLE = (FIXDIR / "aider_sample.txt").read_text()

def test_parse_keeps_order_and_qualnames():
    assert parse_aider_map(SAMPLE) == [
        "shop/pricing.py::apply_discount", "shop/pricing.py::compute_total",
        "shop/service.py::OrderService.place"]

def test_scores_fall_linearly():
    assert aider_scores(SAMPLE, build_graph(FIX)) == pytest.approx({
        "shop/pricing.py::apply_discount": 1.0,
        "shop/pricing.py::compute_total": 2 / 3,
        "shop/service.py::OrderService.place": 1 / 3})

def test_pagerank_covers_non_test_nodes():
    g = build_graph(FIX)
    s = pagerank_scores(g)
    assert set(s) == set(g.non_test_ids()) and all(v > 0 for v in s.values())

# Beyond the plan's tests: Python scopes and file headers as aider 0.86.2 prints them (excerpts of
# its output for a small test repo and for hydra, some shortened), ids outside the graph, the
# direction of PageRank, and run_aider_map with a stand-in for aider (flags, environment, errors,
# work tree, parallel calls), plus once with the real aider if it is installed (controller ruling).

import ast
import os
import shutil
import subprocess
import sys
import time
import types
from collections import namedtuple
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from liniennetz.config import AIDER_VERSION
from liniennetz.graph.model import CodeGraph
from liniennetz.maps import aider_map, aider_rank
from liniennetz.maps.aider_map import (AiderRanking, RankedTag, aider_version, ranking_scores, run_aider_map,
                                       run_aider_ranking)
from tests.helpers import graph_of

def test_blocks_at_module_level_end_the_class_before_them():
    # Functions in if and try blocks at module level are module functions, as in the Straßennetz.
    text = """pkg/core.py:
⋮
│class Base:
│    def run(self):
⋮
│if sys.version_info >= (3, 8):
│    def compat_function():
│        return helper()
│else:
│    def compat_function():
⋮
│try:
│    import json
│
│    def loader():
│        return json.loads(helper())
│except ImportError:
│    def loader():
⋮
"""
    assert parse_aider_map(text) == [
        "pkg/core.py::Base.run", "pkg/core.py::compat_function", "pkg/core.py::loader"]

def test_multiline_headers_keep_their_scope():
    text = """pkg/core.py:
⋮
│class VeryLongClassNameWithManyBases(
│    Base,
│    dict,
│):
│    def method_after_multiline_header(self):
⋮
│    async def async_method(
│        self, retries: int = 3
│    ) -> None:
│        await self.run()
⋮
│    def last(self):
⋮
"""
    assert parse_aider_map(text) == [
        "pkg/core.py::VeryLongClassNameWithManyBases.method_after_multiline_header",
        "pkg/core.py::VeryLongClassNameWithManyBases.async_method",
        "pkg/core.py::VeryLongClassNameWithManyBases.last"]

def test_functions_and_classes_inside_a_function_get_no_id():
    # The Straßennetz counts them as part of the enclosing function, so they are no nodes.
    text = """pkg/core.py:
⋮
│def helper():
│    def nested_inner():
⋮
│    class LocalClass:
│        def local_method(self):
⋮
│def caller():
⋮
│class Service:
│    def run(
│        self, x
│    ) -> None:
│        def replace(match):
⋮
│    def stop(self):
⋮
"""
    assert parse_aider_map(text) == [
        "pkg/core.py::helper", "pkg/core.py::caller",
        "pkg/core.py::Service.run", "pkg/core.py::Service.stop"]

def test_lines_inside_a_multiline_string_leave_the_scopes_alone():
    # hydra at a SWE-Gym base commit: aider shows the start of a method that builds a bash script.
    text = r'''hydra/_internal/core_plugins/bash_completion.py:
⋮
│class BashCompletion(CompletionPlugin):
│    def install(self) -> None:
│        # Record the old rule for uninstalling
│        script = (
│            f"export _HYDRA_OLD_COMP=$(complete -p {self._get_exec()} 2> /dev/null)\n"
│        )
│        script += """hydra_bash_completion()
│{
│    words=($COMP_LINE)
│    if [ "${words[0]}" == "python" ]; then
│        if (( ${#words[@]} < 2 )); then
⋮
│    @staticmethod
│    def provides() -> str:
⋮
'''
    assert parse_aider_map(text) == [
        "hydra/_internal/core_plugins/bash_completion.py::BashCompletion.install",
        "hydra/_internal/core_plugins/bash_completion.py::BashCompletion.provides"]

def test_only_python_file_headers_open_a_file():
    # Aider cuts lines at 100 characters, so this path has lost its "module_with_long_name.py:".
    # Files without symbols are bare paths; files in other languages have headers of their own.
    cut_path = ("pkg/averyveryveryveryveryverylongdirectoryname/"
                "anotherveryveryveryverylongdirectoryname/module_with_")
    text = f"""Here are summaries of some files present in my git repository.

pkg/a.py:
⋮
│def first():
⋮

{cut_path}
│def long_path_function():
⋮

pkg/stubs.pyi

src/kernels/filter.cpp:
⋮
│class Filter {{
⋮

pkg/b.py:
⋮
│def second():
⋮
"""
    assert parse_aider_map(text) == ["pkg/a.py::first", "pkg/b.py::second"]

def test_scores_drop_ids_outside_the_graph_before_counting():
    # shop/broken.py does not parse, so oops is no node; test functions are nodes and keep their place.
    text = """shop/broken.py:
│def oops(:
⋮

shop/pricing.py:
│def compute_total(items, code=None):
⋮

shop/gone.py:
│def ghost():
⋮

tests/test_api.py:
⋮
│def test_create_order():
⋮

shop/repo.py:
│def save_order(items, total):
⋮
"""
    assert aider_scores(text, build_graph(FIX)) == pytest.approx({
        "shop/pricing.py::compute_total": 1.0,
        "tests/test_api.py::test_create_order": 2 / 3,
        "shop/repo.py::save_order": 1 / 3})

def test_a_map_without_graph_ids_has_no_scores():
    g = build_graph(FIX)
    assert aider_scores("", g) == {}
    assert aider_scores("shop/gone.py:\n│def ghost():\n", g) == {}

def test_pagerank_follows_calls_and_ignores_test_callers():
    s = pagerank_scores(build_graph(FIX))
    # compute_total has two callers; create_order is called only by a test, render_pdf by nobody.
    assert s["shop/pricing.py::compute_total"] > s["shop/api.py::create_order"]
    assert s["shop/api.py::create_order"] == pytest.approx(s["shop/billing.py::render_pdf"])

def test_pagerank_of_a_graph_without_functions_is_empty():
    assert pagerank_scores(CodeGraph({}, {})) == {}

def stand_in_for_aider(monkeypatch, returncode=0, stdout="", stderr=""):
    """Replace the aider process; the stand-in records each call and leaves what aider leaves in a tree."""
    calls = []
    def run(command, **kwargs):
        calls.append((command, kwargs))
        (kwargs["cwd"] / ".aider.tags.cache.v4").mkdir()
        (kwargs["cwd"] / ".aider.tags.cache.v4" / "cache.db").write_text("tags")
        (kwargs["cwd"] / ".aider.chat.history.md").write_text("# aider chat started\n")
        return subprocess.CompletedProcess(command, returncode, stdout, stderr)
    monkeypatch.setattr(aider_map.subprocess, "run", run)
    return calls

def test_run_aider_map_calls_aider_offline_and_leaves_the_tree_unchanged(tmp_path, monkeypatch):
    (tmp_path / ".aiderignore").write_text("docs/\n")  # part of the repo: must stay
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    calls = stand_in_for_aider(monkeypatch, stdout="karte\n")
    assert run_aider_map(tmp_path, 6000) == "karte\n"
    [(command, kwargs)] = calls
    assert command[:4] == ["aider", "--show-repo-map", "--map-tokens", "6000"]
    assert {"--no-gitignore", "--no-check-update", "--no-show-model-warnings", "--no-analytics"} <= set(command)
    # Pinned, or aider picks the model by the API keys and configuration it finds: the model's tokenizer
    # counts the budget, and its context window decides whether aider multiplies it without chat files.
    value_after = dict(zip(command, command[1:]))
    assert value_after["--model"] == "gpt-4o"
    assert value_after["--map-multiplier-no-files"] == "2"
    assert (kwargs["cwd"], kwargs["input"], kwargs["timeout"]) == (tmp_path, "", 600)
    assert kwargs["env"]["OPENAI_API_KEY"] == "dummy"
    # Aider cuts map lines at 100 characters; a narrower console would wrap them into extra lines.
    assert int(kwargs["env"]["COLUMNS"]) >= 100
    # Aider's ranking iterates over sets of strings; a fixed hash seed makes its map (nearly) repeatable.
    assert kwargs["env"]["PYTHONHASHSEED"] == "0"
    assert sorted(p.name for p in tmp_path.iterdir()) == [".aiderignore"]

def test_run_aider_map_keeps_an_api_key_that_is_set(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "from-the-environment")
    calls = stand_in_for_aider(monkeypatch)
    run_aider_map(tmp_path, 3000)
    assert calls[0][1]["env"]["OPENAI_API_KEY"] == "from-the-environment"

def test_run_aider_map_raises_with_stderr_and_still_cleans_up(tmp_path, monkeypatch):
    stand_in_for_aider(monkeypatch, returncode=2, stderr="aider: error: unrecognized arguments: --x")
    with pytest.raises(RuntimeError, match="unrecognized arguments"):
        run_aider_map(tmp_path, 3000)
    assert list(tmp_path.iterdir()) == []

def test_run_aider_map_reports_a_timeout_as_runtime_error(tmp_path, monkeypatch):
    def run(command, **kwargs):
        (kwargs["cwd"] / ".aider.tags.cache.v4").mkdir()
        raise subprocess.TimeoutExpired(command, kwargs["timeout"])
    monkeypatch.setattr(aider_map.subprocess, "run", run)
    with pytest.raises(RuntimeError, match="600 s"):
        run_aider_map(tmp_path, 3000)
    assert list(tmp_path.iterdir()) == []

def test_parallel_calls_on_one_tree_take_turns(tmp_path, monkeypatch):
    # Tasks that share a base commit share a tree, and Task 14 builds K1 maps in parallel.
    active, overlaps = [], []
    def run(command, **kwargs):
        overlaps.extend(active)
        active.append(command)
        (kwargs["cwd"] / ".aider.tags.cache.v4").mkdir()  # fails if another call left its cache
        time.sleep(0.05)
        active.remove(command)
        return subprocess.CompletedProcess(command, 0, "karte", "")
    monkeypatch.setattr(aider_map.subprocess, "run", run)
    with ThreadPoolExecutor(4) as pool:
        assert list(pool.map(lambda _: run_aider_map(tmp_path, 3000), range(4))) == ["karte"] * 4
    assert overlaps == [] and list(tmp_path.iterdir()) == []

needs_aider = pytest.mark.skipif(shutil.which("aider") is None, reason="aider ist nicht installiert")

def minirepo_checkout(tmp_path):
    """A git work tree of the fixture repo, as a checkout is, and git -C <tree> for it."""
    tree = tmp_path / "minirepo"
    shutil.copytree(FIX, tree, ignore=shutil.ignore_patterns("__pycache__"))
    def git(*args):
        return subprocess.run(["git", "-C", str(tree), *args],
                              capture_output=True, text=True, check=True).stdout
    git("init", "-q"); git("add", "-A")
    git("-c", "user.email=t@t", "-c", "user.name=t", "-c", "commit.gpgsign=false", "commit", "-qm", "x")
    return tree, git

@needs_aider
def test_real_aider_maps_a_checkout_and_leaves_it_unchanged(tmp_path, monkeypatch):
    # The cross-check gets the helper's minimal environment: no aider configuration or key of the developer, an empty
    # HOME and litellm's bundled cost map, so that nothing is downloaded (quality-7).
    for name in list(os.environ):
        if name != "PATH":
            monkeypatch.delenv(name)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("LITELLM_LOCAL_MODEL_COST_MAP", "True")
    (tmp_path / "home").mkdir()
    tree, git = minirepo_checkout(tmp_path)
    text = run_aider_map(tree, 1000)
    g = build_graph(tree)
    assert set(aider_scores(text, g)) == set(g.nodes)
    assert git("status", "--porcelain", "--ignored") == ""

@needs_aider
def test_real_aider_ranks_a_checkout_through_the_helper_as_k1_does(tmp_path):
    # quality-7: K1's own path against the real aider, run_aider_ranking -> aider_rank.py -> RepoMap.get_ranked_tags,
    # and the version that maps --kind K1 checks first (Ruling 43).
    tree, git = minirepo_checkout(tmp_path)
    ranking = run_aider_ranking(tree)
    g = build_graph(tree)
    scores = ranking_scores(ranking.tags, g)
    assert aider_version() == ranking.version == AIDER_VERSION
    assert {"shop/pricing.py::compute_total", "shop/pricing.py::apply_discount"} <= set(scores) <= set(g.non_test_ids())
    assert git("status", "--porcelain", "--ignored") == ""

# Ruling 23: K1 scores come from aider's own ranking (RepoMap.get_ranked_tags, run by the helper aider_rank.py under
# aider's interpreter). Its ranked definitions map to the graph node defined at their file and line.

SHAPES = {
    "geo/shapes.py": (
        "class Circle:\n"                 # 1
        "    def area(self):\n"           # 2
        "        return helper()\n"       # 3
        "\n"
        "class Square:\n"                 # 5
        "    @property\n"                 # 6: Square.area starts at its decorator ...
        "    def area(self):\n"           # 7
        "        def side():\n"           # 8: a function inside a function is no node
        "            return 2\n"
        "        return side() ** 2\n"
        "\n"
        "    @area.setter\n"
        "    def area(self, value):\n"    # 13: ... and spans its setter
        "        pass\n"                  # 14
        "\n"
        "def helper():\n"                 # 16
        "    return 1\n"
        "\n"
        "area = Circle.area\n"            # 19: inside no function named area
    ),
    "tests/test_shapes.py": "def test_area():\n    assert helper() == 1\n",
}

def test_ranking_scores_follow_aiders_rank_order_over_non_test_functions(tmp_path):
    ranked = [RankedTag("geo/shapes.py", 19, "area"), RankedTag("geo/shapes.py", 5, "Square"),
              RankedTag("geo/shapes.py", 2, "area"), RankedTag("tests/test_shapes.py", 1, "test_area"),
              RankedTag("geo/shapes.py", 8, "side"), RankedTag("geo/shapes.py", 13, "area"),
              RankedTag("geo/shapes.py", 16, "helper"), RankedTag("geo/shapes.py", 16, "helper"),
              RankedTag("geo/gone.py", 1, "helper")]
    # Kept in rank order: Circle.area, then the method of the same name in Square, named by its setter alone, then
    # helper. Dropped before counting: the alias (no function named area around line 19), the class, the test
    # function, the nested function, the second helper (a repeat), the file outside the graph.
    assert ranking_scores(ranked, graph_of(tmp_path, SHAPES)) == pytest.approx({
        "geo/shapes.py::Circle.area": 1.0, "geo/shapes.py::Square.area": 2 / 3, "geo/shapes.py::helper": 1 / 3})

def test_a_definition_names_the_innermost_function_around_its_line(tmp_path):
    # A name defined twice in a class is one node spanning both definitions, here around the method of B.
    g = graph_of(tmp_path, {"m.py": ("class A:\n"
                                     "    def f(self):\n"          # 2
                                     "        pass\n"
                                     "    class B:\n"
                                     "        def f(self):\n"      # 5
                                     "            pass\n"
                                     "    def f(self, x):\n"       # 7
                                     "        pass\n")})
    assert (g.nodes["m.py::A.f"].start_line, g.nodes["m.py::A.f"].end_line) == (2, 8)
    assert ranking_scores([RankedTag("m.py", 5, "f"), RankedTag("m.py", 7, "f")], g) == {
        "m.py::A.B.f": 1.0, "m.py::A.f": 0.5}

def test_a_ranking_without_functions_has_no_scores(tmp_path):
    g = graph_of(tmp_path, SHAPES)
    assert ranking_scores([], g) == {}
    assert ranking_scores([RankedTag("geo/shapes.py", 1, "Circle"),
                           RankedTag("tests/test_shapes.py", 1, "test_area")], g) == {}

AiderTag = namedtuple("Tag", "rel_fname fname line name kind")  # as aider.repomap defines it; line is 0-based

def test_the_helper_prints_aiders_version_then_one_line_per_ranked_definition(tmp_path, monkeypatch, capsys):
    def ranked_tags(root):
        print("Initial repo scan can be slow in larger repos, but only happens once.")  # aider's own output
        assert root == tmp_path.resolve()
        # get_ranked_tags also lists files without definitions, as 1-tuples, after the definitions.
        return "0.86.2", [AiderTag("pkg/a.py", f"{root}/pkg/a.py", 4, "run", "def"), ("README.md",),
                          AiderTag("pkg/c.py", f"{root}/pkg/c.py", 0, "C", "def")]
    monkeypatch.setattr(aider_rank, "_ranked_tags", ranked_tags)
    assert aider_rank.main(["aider_rank.py", str(tmp_path)]) == 0
    out, err = capsys.readouterr()
    assert out == ('{"aider_version": "0.86.2"}\n{"path": "pkg/a.py", "line": 5, "name": "run"}\n'
                   '{"path": "pkg/c.py", "line": 1, "name": "C"}\n')
    assert "Initial repo scan" in err  # aider's messages stay off the JSON lines

def test_the_helper_prints_only_aiders_version_when_asked(monkeypatch, capsys):
    # Ruling 43: maps --kind K1 checks the version once before it builds any map.
    monkeypatch.setattr(aider_rank, "_version", lambda: "0.86.2")
    assert aider_rank.main(["aider_rank.py", "--version"]) == 0
    assert capsys.readouterr().out == '{"aider_version": "0.86.2"}\n'

def fake_module(name, **attributes):
    module = types.ModuleType(name)
    module.__dict__.update(attributes)
    return module

def test_the_helper_ranks_with_the_inputs_of_show_repo_map(tmp_path, monkeypatch):
    # aider --show-repo-map ranks with no chat files and with the words of the empty message as mentioned names: {""}.
    root = tmp_path.resolve()
    asked = {}

    class GitRepo:
        def __init__(self, io, fnames, git_dname, aider_ignore_file=None):
            self.root = git_dname

        def get_tracked_files(self):
            return ["pkg/b.py", "pkg/a.py", "pkg/b.py"]

        def abs_root_path(self, path):
            return f"{self.root}/{path}"

    class RepoMap:
        def __init__(self, root, io):
            pass

        def get_ranked_tags(self, **inputs):
            asked.update(inputs)
            return []

    for name, attributes in {"aider": {"__version__": "0.86.2"}, "aider.io": {"InputOutput": lambda **_: None},
                             "aider.repo": {"GitRepo": GitRepo}, "aider.repomap": {"RepoMap": RepoMap}}.items():
        monkeypatch.setitem(sys.modules, name, fake_module(name, **attributes))
    assert aider_rank._ranked_tags(root) == ("0.86.2", [])
    assert asked == {"chat_fnames": set(), "other_fnames": [f"{root}/pkg/a.py", f"{root}/pkg/b.py"],
                     "mentioned_fnames": set(), "mentioned_idents": {""}}

def test_the_helper_imports_only_the_standard_library_and_aider():
    # It runs under aider's interpreter, which has neither liniennetz nor its dependencies.
    tree = ast.parse(Path(aider_rank.__file__).read_text(encoding="utf-8"))
    imports = [node for node in ast.walk(tree) if isinstance(node, (ast.Import, ast.ImportFrom))]
    assert all(isinstance(node, ast.Import) or node.level == 0 for node in imports)
    modules = {name.split(".")[0] for node in imports
               for name in ([alias.name for alias in node.names] if isinstance(node, ast.Import) else [node.module])}
    assert "aider" in modules and modules - {"aider"} <= set(sys.stdlib_module_names)

HELPER_OUTPUT = ('{"aider_version": "0.86.2"}\n{"path": "shop/pricing.py", "line": 6, "name": "compute_total"}\n'
                 '{"path": "shop/service.py", "line": 4, "name": "OrderService"}\n')

def aider_on_path(tmp_path, monkeypatch, first_line=None):
    """An aider script on PATH as uv tool installs it; returns the interpreter its first line names."""
    python = tmp_path / "aider-chat" / "bin" / "python"
    folder = tmp_path / "bin"
    folder.mkdir()
    script = folder / "aider"
    script.write_text(f"{first_line or f'#!{python}'}\nfrom aider.main import main\n")
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{folder}{os.pathsep}{os.environ['PATH']}")
    return python

def stand_in_for_the_helper(monkeypatch, returncode=0, stdout=HELPER_OUTPUT, stderr="", error=None):
    """Replace the helper's process; each call records the command, its options and whether HOME was empty."""
    calls = []
    def run(command, **kwargs):
        home = Path(kwargs["env"]["HOME"])
        calls.append((command, kwargs, home.is_dir() and not any(home.iterdir())))
        if error is not None:
            raise error
        return subprocess.CompletedProcess(command, returncode, stdout, stderr)
    monkeypatch.setattr(aider_map.subprocess, "run", run)
    return calls

def test_run_aider_ranking_runs_the_helper_under_aiders_interpreter_offline(tmp_path, monkeypatch):
    tree = tmp_path / "cache" / "trees" / "o__shop@c"
    tree.mkdir(parents=True)
    for name in ("AIDER_MODEL", "OPENAI_API_KEY", "PYTHONPATH", "GIT_DIR"):
        monkeypatch.setenv(name, "aus-der-Umgebung")
    python = aider_on_path(tmp_path, monkeypatch)
    calls = stand_in_for_the_helper(monkeypatch)
    monkeypatch.chdir(tmp_path)
    ranking = run_aider_ranking(Path("cache/trees/o__shop@c"))  # checkout's path under a relative --cache
    assert ranking == AiderRanking("0.86.2", (RankedTag("shop/pricing.py", 6, "compute_total"),
                                              RankedTag("shop/service.py", 4, "OrderService")))
    [(command, kwargs, home_was_empty)] = calls
    # -P: the helper's folder, with modules such as model.py, must not shadow modules that aider imports.
    assert command == [str(python), "-P", aider_rank.__file__, str(tree.resolve())]
    # Only what the helper needs: no aider configuration, no keys, no Python or git settings of the caller. PATH
    # finds git; HOME is an empty folder without ~/.aider.conf.yml or .env; the hash seed fixes aider's set order.
    env = kwargs["env"]
    assert env == {"PATH": os.environ["PATH"], "HOME": env["HOME"], "PYTHONHASHSEED": "0",
                   "LITELLM_LOCAL_MODEL_COST_MAP": "True"}
    assert home_was_empty and str(kwargs["cwd"]) == env["HOME"] and not Path(env["HOME"]).exists()
    assert (kwargs["timeout"], kwargs["capture_output"], kwargs["text"]) == (600, True, True)
    assert list(tree.iterdir()) == []

@pytest.mark.parametrize("outcome, message", [
    ({"returncode": 1, "stderr": "AttributeError: 'RepoMap' object has no attribute 'get_ranked_tags'"},
     "Exit-Code 1.*get_ranked_tags"),
    ({"error": subprocess.TimeoutExpired("python", 600)}, "600 s"),
    ({"stdout": "Initial repo scan\n"}, "nicht lesbar"),
    ({"stdout": ""}, "nicht lesbar"),
    ({"stdout": '{"aider_version": "0.86.2"}\n{"path": "shop/api.py"}\n'}, "nicht lesbar"),
])
def test_run_aider_ranking_raises_runtime_error_when_the_helper_fails(tmp_path, monkeypatch, outcome, message):
    aider_on_path(tmp_path, monkeypatch)
    calls = stand_in_for_the_helper(monkeypatch, **outcome)
    with pytest.raises(RuntimeError, match=message):
        run_aider_ranking(tmp_path)
    assert not Path(calls[0][1]["env"]["HOME"]).exists()

def test_a_failing_helper_reports_the_end_of_its_stderr(tmp_path, monkeypatch):
    # aider's scan message and progress frames come first; the cause is in the last lines.
    aider_on_path(tmp_path, monkeypatch)
    frames = "\n".join(f"Scanning repo: {i}%|" for i in range(100))
    traceback = ["Traceback (most recent call last):", *(f'  File "aider/repomap.py", line {i}' for i in range(20)),
                 "AttributeError: 'RepoMap' object has no attribute 'get_ranked_tags'"]
    stand_in_for_the_helper(monkeypatch, returncode=1, stderr=(
        "Initial repo scan can be slow in larger repos, but only happens once.\n" + frames + "\n\n"
        + "\n".join(traceback) + "\n"))
    with pytest.raises(RuntimeError) as info:
        run_aider_ranking(tmp_path)
    message = str(info.value)
    assert message.endswith("\n".join(traceback[-20:]))
    assert "Initial repo scan" not in message and "Scanning repo" not in message and len(message.splitlines()) == 20

@pytest.mark.parametrize("stdout, number, line", [
    ("Initial repo scan\n", 1, "'Initial repo scan'"),
    ("", 1, "''"),
    ('{"aider_version": "0.86.2"}\n{"path": "shop/api.py"}\n', 2, """'{"path": "shop/api.py"}'"""),
    ('{"aider_version": "0.86.2"}\n' + "x" * 300 + "\n", 2, "'" + "x" * 200 + "…'"),
])
def test_unreadable_helper_output_names_the_line(tmp_path, monkeypatch, stdout, number, line):
    aider_on_path(tmp_path, monkeypatch)
    stand_in_for_the_helper(monkeypatch, stdout=stdout)
    with pytest.raises(RuntimeError, match="nicht lesbar") as info:
        run_aider_ranking(tmp_path)
    assert str(info.value).endswith(f" in Zeile {number}: {line}")

def test_aider_version_asks_the_helper_under_aiders_interpreter(tmp_path, monkeypatch):
    python = aider_on_path(tmp_path, monkeypatch)
    calls = stand_in_for_the_helper(monkeypatch, stdout='{"aider_version": "0.85.1"}\n')
    assert aider_version() == "0.85.1"
    [(command, kwargs, home_was_empty)] = calls
    assert command == [str(python), "-P", aider_rank.__file__, "--version"]
    assert kwargs["env"] == {"PATH": os.environ["PATH"], "HOME": kwargs["env"]["HOME"], "PYTHONHASHSEED": "0",
                             "LITELLM_LOCAL_MODEL_COST_MAP": "True"} and home_was_empty
    stand_in_for_the_helper(monkeypatch, returncode=1, stderr="ModuleNotFoundError: No module named 'aider'")
    with pytest.raises(RuntimeError, match="Aider-Version.*No module named"):
        aider_version()

def test_run_aider_ranking_raises_os_error_without_aider_or_its_interpreter(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path / "leer"))
    with pytest.raises(OSError, match="aider"):
        run_aider_ranking(tmp_path)
    aider_on_path(tmp_path, monkeypatch, first_line="#!/usr/bin/env python3")  # names no interpreter of its own
    with pytest.raises(OSError, match="Interpreter"):
        run_aider_ranking(tmp_path)

def test_run_aider_ranking_raises_os_error_if_aiders_interpreter_is_gone(tmp_path, monkeypatch):
    aider_on_path(tmp_path, monkeypatch)  # its interpreter does not exist; the real subprocess.run starts nothing
    with pytest.raises(OSError):
        run_aider_ranking(tmp_path)
