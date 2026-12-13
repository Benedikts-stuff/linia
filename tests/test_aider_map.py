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

import shutil
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor

from liniennetz.graph.model import CodeGraph
from liniennetz.maps import aider_map
from liniennetz.maps.aider_map import run_aider_map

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

@pytest.mark.skipif(shutil.which("aider") is None, reason="aider ist nicht installiert")
def test_real_aider_maps_a_checkout_and_leaves_it_unchanged(tmp_path):
    tree = tmp_path / "minirepo"
    shutil.copytree(FIX, tree)
    def git(*args):
        return subprocess.run(["git", "-C", str(tree), *args],
                              capture_output=True, text=True, check=True).stdout
    git("init", "-q"); git("add", "-A")
    git("-c", "user.email=t@t", "-c", "user.name=t", "-c", "commit.gpgsign=false", "commit", "-qm", "x")
    text = run_aider_map(tree, 1000)
    g = build_graph(tree)
    assert set(aider_scores(text, g)) == set(g.nodes)
    assert git("status", "--porcelain", "--ignored") == ""
