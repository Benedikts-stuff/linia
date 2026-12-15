from liniennetz.graph.build import build_graph, index_source
from liniennetz.graph.model import CodeGraph
from liniennetz.labels.anchors import (distance, extract_mentions, find_anchors, is_hard, nearest_fix_path,
                                       path_distance)
from liniennetz.labels.routes import label_task, shortest_route
from tests.helpers import FIX, FIXDIR, ROUNDTRIP, graph_of

import json
from liniennetz.labels.routes import TaskLabels

TEXT = ('Calling `create_order` fails.\n'
        '  File "shop/api.py", line 5, in create_order\n'
        'Also OrderService.place(x) misbehaves.')
FIXES = {"shop/pricing.py::apply_discount"}

def test_extract_mentions_in_text_order():
    assert extract_mentions(TEXT) == ["create_order", "shop/api.py::create_order", "OrderService.place"]

def test_find_anchors_maps_and_dedupes():
    assert find_anchors(TEXT, build_graph(FIX)) == [
        "shop/api.py::create_order", "shop/service.py::OrderService.place"]

def test_distance_route_and_hard():
    g = build_graph(FIX)
    assert distance(g, ["shop/api.py::create_order"], FIXES) == 3
    assert shortest_route(g, ["shop/api.py::create_order"], FIXES) == [
        "shop/api.py::create_order", "shop/service.py::OrderService.place",
        "shop/pricing.py::compute_total", "shop/pricing.py::apply_discount"]
    assert is_hard(3) and not is_hard(2) and is_hard(None)

def test_falls_back_to_undirected_distance():
    g = build_graph(FIX)
    assert distance(g, ["shop/pricing.py::apply_discount"], {"shop/pricing.py::compute_total"}) == 1

def test_label_task_from_fixture_issues():
    g = build_graph(FIX)
    lab = label_task("t1", "o/shop", (FIXDIR / "issues" / "discount.md").read_text(), FIXES, g)
    assert (lab.anchors, lab.distance, lab.hard) == (("shop/api.py::create_order",), 3, True)
    vague = label_task("t2", "o/shop", (FIXDIR / "issues" / "vague.md").read_text(), FIXES, g)
    assert (vague.anchors, vague.distance, vague.hard, vague.route) == ((), None, True, ("shop/pricing.py::apply_discount",))

# Beyond the plan's tests: TaskLabels as JSON, traceback paths (absolute, Windows, installed src
# layout), test functions and ambiguous names, and the search rules (forward first, deterministic
# ties, an anchor that is a fix function, no connection, no step through a test function).

def test_task_labels_json_round_trip():
    fixes = {"shop/repo.py::save_order", "shop/pricing.py::apply_discount"}
    lab = label_task("t1", "o/shop", (FIXDIR / "issues" / "discount.md").read_text(), fixes, build_graph(FIX))
    # Of two fix functions the route ends at the nearer one: save_order is two calls away, apply_discount three.
    assert lab.to_json() == {
        "instance_id": "t1", "repo": "o/shop", "anchors": ["shop/api.py::create_order"],
        "fixes": ["shop/pricing.py::apply_discount", "shop/repo.py::save_order"],
        "route": ["shop/api.py::create_order", "shop/service.py::OrderService.place", "shop/repo.py::save_order"],
        "distance": 2, "hard": False}
    assert TaskLabels.from_json(json.loads(json.dumps(lab.to_json()))) == lab

def test_traceback_frames_match_by_path_end():
    frames = ('  File "/home/me/venv/lib/python3.11/site-packages/shop/service.py", line 6, in place\n'
              '  File "C:\\Users\\me\\shop\\pricing.py", line 8, in compute_total\n'
              '  File "/home/me/shop/tests/test_api.py", line 4, in test_create_order\n'
              '  File "<stdin>", line 1, in <module>\n')
    assert find_anchors(frames, build_graph(FIX)) == [
        "shop/service.py::OrderService.place", "shop/pricing.py::compute_total"]

def test_frames_of_an_installed_src_layout_match(tmp_path):
    g = graph_of(tmp_path, {"src/pkg/core.py": "def run():\n    pass\n"})
    installed = '  File "/usr/lib/python3/site-packages/pkg/core.py", line 2, in run\n'
    editable = '  File "/home/me/pkg/src/pkg/core.py", line 2, in run\n'
    assert find_anchors(installed, g) == find_anchors(editable, g) == ["src/pkg/core.py::run"]

def test_only_unique_non_test_functions_become_anchors(tmp_path):
    g = graph_of(tmp_path, {
        "pkg/a.py": "class A:\n    def run(self):\n        pass\n\nclass B:\n    def run(self):\n        pass\n",
        "pkg/b.py": "def helper():\n    pass\n",
        "tests/test_b.py": "def helper():\n    pass\n\ndef test_helper():\n    helper()\n"})
    # run has two candidates; the test copy of helper does not make helper ambiguous.
    assert find_anchors("`run` fails, `A.run` too; see helper() and test_helper().", g) == [
        "pkg/a.py::A.run", "pkg/b.py::helper"]
    # Dotted names match whole name parts.
    assert find_anchors("Service.place is slow", build_graph(FIX)) == []

def test_forward_search_comes_before_undirected(tmp_path):
    cycle = graph_of(tmp_path, {"m.py": "def a():\n    b()\n\ndef b():\n    f()\n\ndef f():\n    a()\n"})
    # f calls a, so undirected f is one edge away; forward a -> b -> f still decides.
    assert distance(cycle, ["m.py::a"], {"m.py::f"}) == 2
    assert shortest_route(cycle, ["m.py::a"], {"m.py::f"}) == ["m.py::a", "m.py::b", "m.py::f"]
    assert shortest_route(build_graph(FIX), ["shop/pricing.py::apply_discount"], {"shop/pricing.py::compute_total"}) == [
        "shop/pricing.py::apply_discount", "shop/pricing.py::compute_total"]

def test_ties_follow_anchor_order_then_node_ids():
    g = build_graph(FIX)
    total = {"shop/pricing.py::compute_total"}
    assert shortest_route(g, ["shop/billing.py::render_pdf", "shop/api.py::create_order"], total) == [
        "shop/billing.py::render_pdf", "shop/billing.py::build_lines", "shop/pricing.py::compute_total"]
    assert shortest_route(g, ["shop/api.py::create_order", "shop/billing.py::render_pdf"], total) == [
        "shop/api.py::create_order", "shop/service.py::OrderService.place", "shop/pricing.py::compute_total"]
    both = total | {"shop/repo.py::save_order"}
    assert shortest_route(g, ["shop/service.py::OrderService.place"], both) == [
        "shop/service.py::OrderService.place", "shop/pricing.py::compute_total"]

def test_anchor_on_a_fix_function_and_no_connection(tmp_path):
    g = build_graph(FIX)
    anchors = ["shop/api.py::create_order", "shop/pricing.py::apply_discount"]
    assert distance(g, anchors, FIXES) == 0
    assert shortest_route(g, anchors, FIXES) == ["shop/pricing.py::apply_discount"]
    apart = graph_of(tmp_path, {"m.py": "def a():\n    b()\n\ndef b():\n    pass\n\ndef lone():\n    pass\n"})
    for fixes in ({"m.py::lone"}, {"x.py::gone", "m.py::gone"}):  # unconnected, and not in the graph
        assert distance(apart, ["m.py::a"], fixes) is None
        assert shortest_route(apart, ["m.py::a"], fixes) == sorted(fixes)

def test_a_test_function_never_connects_an_anchor_and_a_fix_function(tmp_path):
    # Ruling 22: test_roundtrip calls export and parse, but neither pass of the search steps through it.
    g = graph_of(tmp_path, ROUNDTRIP)
    lab = label_task("t1", "o/pkg", "Calling `export` writes garbage.", {"pkg/other.py::parse"}, g)
    assert (lab.anchors, lab.distance, lab.hard, lab.route) == (
        ("pkg/api.py::export",), None, True, ("pkg/other.py::parse",))
    assert shortest_route(g, ["pkg/api.py::export"], {"pkg/api.py::render"}) == [
        "pkg/api.py::export", "pkg/api.py::render"]
    # A fix function that is a test function is never reached, although it calls the anchor.
    test_fix = {"tests/test_roundtrip.py::test_roundtrip"}
    assert distance(g, ["pkg/api.py::export"], test_fix) is None
    assert shortest_route(g, ["pkg/api.py::export"], test_fix) == sorted(test_fix)
    # The forward pass does not step through one either, e.g. along an edge from code into a test (Jedi may draw it).
    nodes = index_source("m.py", "def a():\n    pass\n\ndef f():\n    pass\n")
    nodes |= index_source("tests/util.py", "def t():\n    pass\n")
    forward = CodeGraph(nodes, {"m.py::a": {"tests/util.py::t"}, "tests/util.py::t": {"m.py::f"}})
    assert distance(forward, ["m.py::a"], {"m.py::f"}) is None

def test_a_search_for_fix_functions_that_are_all_test_functions_stops_at_once(tmp_path, monkeypatch):
    # Neither pass ever reaches a test function (Ruling 22), so there is nothing to search for.
    g = graph_of(tmp_path, ROUNDTRIP)
    steps = []
    monkeypatch.setattr(CodeGraph, "non_test_neighbours", lambda self, *args, **kwargs: steps.append(args) or set())
    assert nearest_fix_path(g, ["pkg/api.py::export"], {"tests/test_roundtrip.py::test_roundtrip"}) is None
    assert steps == []

def test_path_distance_and_labels_with_anchors_but_no_connection(tmp_path):
    assert (path_distance(None), path_distance(["m.py::a"]), path_distance(["m.py::a", "m.py::b"])) == (None, 0, 1)
    # label_task follows distance and shortest_route: anchors, but none of three fix functions is connected.
    apart = graph_of(tmp_path, {"m.py": "def a():\n    b()\n\ndef b():\n    pass\n\ndef lone():\n    pass\n"})
    fixes = {"m.py::lone", "x.py::gone", "a.py::gone"}
    lab = label_task("t1", "o/m", "`a` fails.", fixes, apart)
    assert (lab.anchors, lab.distance, lab.hard, lab.route) == (
        ("m.py::a",), None, True, ("a.py::gone", "m.py::lone", "x.py::gone"))
    assert lab.route == tuple(shortest_route(apart, ["m.py::a"], fixes))

def test_a_dotted_mention_without_a_fit_is_retried_with_its_suffixes(tmp_path):
    # Ruling 31: suffixes of at least two parts, longest first; the first that fits one non-test function counts.
    g = graph_of(tmp_path, {
        "pandas/core/frame.py": "class DataFrame:\n    def merge(self, right):\n        pass\n",
        "pandas/core/series.py": "class Series:\n    def merge(self, right):\n        pass\n",
        "pandas/core/array.py": "def array(data):\n    pass\n",
        "pandas/tests/test_merge.py": "class DataFrame:\n    def merge(self, right):\n        pass\n"})
    text = ("`pandas.DataFrame.merge` fails, so does df.merge(other) and np.array(x). The `array` helper "
            "works; see `DataFrame.merge`.")
    assert find_anchors(text, g) == ["pandas/core/frame.py::DataFrame.merge", "pandas/core/array.py::array"]
    assert find_anchors("pandas.core.frame.DataFrame.merge(right) fails.", g) == [
        "pandas/core/frame.py::DataFrame.merge"]
    # A dotted name of two parts is never cut down to one: np.array stays without anchor next to array().
    assert find_anchors("np.array(x) breaks.", g) == []
    # A file::name mention keeps its rule.
    assert find_anchors('  File "/x/pandas/core/frame.py", line 2, in merge\n', g) == [
        "pandas/core/frame.py::DataFrame.merge"]

def test_a_traceback_line_picks_one_of_several_functions_of_that_name(tmp_path):
    # Same-named methods in one file: the frame's line number names the one the traceback ran through.
    g = graph_of(tmp_path, {"pkg/layouts.py": "class HBox:\n    def check(self):\n        pass\n\n"
                                               "class VBox:\n    def check(self):\n        pass\n"})
    frame = '  File "C:\\py\\site-packages\\pkg\\layouts.py", line {}, in check\n'
    assert find_anchors(frame.format(7), g) == ["pkg/layouts.py::VBox.check"]
    assert find_anchors(frame.format(2), g) == ["pkg/layouts.py::HBox.check"]
    assert find_anchors(frame.format(4), g) == []  # a line in neither: still ambiguous
    # two frames of the same file and name with different lines are two mentions
    assert find_anchors(frame.format(2) + frame.format(7), g) == ["pkg/layouts.py::HBox.check",
                                                                  "pkg/layouts.py::VBox.check"]


def test_python_builtins_named_in_an_issue_are_no_anchors(tmp_path):
    # print(i) in a reproducer is Python's print, not a stub of that name in the repo.
    g = graph_of(tmp_path, {"pkg/fixtures/ir.py": "def print(*args):\n    pass\n\ndef helper():\n    pass\n"})
    assert find_anchors("for i in x:\n    print(i)\n`len` too, then helper()", g) == ["pkg/fixtures/ir.py::helper"]


def test_module_paths_and_the_issues_own_import_aliases(tmp_path):
    g = graph_of(tmp_path, {
        "dask/array/routines.py": "def squeeze(a):\n    pass\n\ndef array(x):\n    pass\n",
        "dask/array/core.py": "def graph_from_arraylike(a):\n    pass\n\nclass Array:\n    def squeeze(self):\n"
                              "        pass\n",
        "dask/dataframe/core.py": "def squeeze(df):\n    pass\n"})
    # import ... as: da.squeeze is dask.array.squeeze, a module-level function somewhere below dask/array/
    assert find_anchors("import dask.array as da\nda.squeeze(x) is wrong", g) == ["dask/array/routines.py::squeeze"]
    # a module path given by its last parts, without an import
    assert find_anchors("I changed `da.core.graph_from_arraylike`.", g) == ["dask/array/core.py::graph_from_arraylike"]
    # an alias of a package outside the repo names nothing in it, and without an import np is no module of the repo
    assert find_anchors("import numpy as np\nnp.squeeze(x)", g) == []
    assert find_anchors("np.squeeze(x) and np.array(x)", g) == []
    # an instance stays without anchor: df is no module
    assert find_anchors("df.squeeze()", g) == []


def test_a_frame_without_a_function_name_names_the_function_holding_its_line(tmp_path):
    # Second hand check: a TorchScript frame has no ", in name" (MONAI-5486).
    g = graph_of(tmp_path, {"pkg/net.py": "class Net:\n    def forward(self, x):\n        def inner(y):\n"
                                          "            return y\n        return inner(x)\n\nVALUE = 1\n"})
    torchscript = 'Unknown type name \'dict\':\n  File "/venv/site-packages/pkg/net.py", line 5\n        return inner(x)\n'
    assert find_anchors(torchscript, g) == ["pkg/net.py::Net.forward"]
    assert find_anchors('  File "/v/pkg/net.py", line 7\n  File "/v/other.py", line 2\n', g) == []  # module code
    # A frame whose function is no node names nothing, nor does <lambda>: the issue's version may number its lines
    # differently (mypy-9663, hydra-1404 on the RIG).
    assert find_anchors('  File "/v/pkg/net.py", line 4, in inner\n    return y\n', g) == []
    assert find_anchors('  File "/v/pkg/net.py", line 3, in <lambda>\n', g) == []
    assert extract_mentions('File "a.py", line 12\n') == ["a.py::"]


def test_the_source_line_below_a_frame_names_nothing(tmp_path):
    # modin-6267: "result = func(...)" below a frame is the frame's code; func and factorize there are no mentions.
    g = graph_of(tmp_path, {"pkg/ops.py": "def func(df):\n    pass\n\ndef factorize(v):\n    pass\n\n"
                                          "def deploy(f):\n    return f(1)\n"})
    tb = ('Traceback (most recent call last):\n  File "/v/pkg/ops.py", line 8, in deploy\n    result = func(df)\n'
          '  File "/v/pandas/core/categorical.py", line 441, in __init__\n    codes = factorize(values)\n'
          'ValueError: bad\nCalling factorize(x) fails too.')
    assert find_anchors(tb, g) == ["pkg/ops.py::deploy", "pkg/ops.py::factorize"]


def test_names_from_the_issues_from_imports_and_the_usual_aliases(tmp_path):
    g = graph_of(tmp_path, {
        "pydantic/alias_generators.py": "def to_camel(s):\n    pass\n",
        "pydantic/v1/utils.py": "def to_camel(s):\n    pass\n\ndef define(c):\n    pass\n",
        "dask/array/core.py": "def from_array(x):\n    pass\n",
        "dask/dataframe/io/io.py": "def from_array(x):\n    pass\n"})
    # pydantic-8316: two to_camel; the issue's own import says which
    assert find_anchors("`to_camel` breaks", g) == []
    assert find_anchors("from pydantic.alias_generators import to_camel, to_snake\nto_camel('a_b')", g) == [
        "pydantic/alias_generators.py::to_camel"]
    assert find_anchors("```python\r\nfrom pydantic.alias_generators import to_camel\r\n```\r\n`to_camel`", g) == [
        "pydantic/alias_generators.py::to_camel"]  # Windows line ends, as in the issue
    # a name imported from outside the repo names nothing in it
    assert find_anchors("from attrs import define\n@define\nclass A: ...\ndefine(A)", g) == []
    # dask-8903: da.from_array without "import dask.array as da"; the issue's own alias still comes first
    assert find_anchors("`da.from_array` ignores getter", g) == ["dask/array/core.py::from_array"]
    assert find_anchors("dd.from_array(x)", g) == ["dask/dataframe/io/io.py::from_array"]
    assert find_anchors("import dask.dataframe as da\nda.from_array(x)", g) == ["dask/dataframe/io/io.py::from_array"]
    # pd and np are no package of this repo: no alias, so pd.x is read as written
    assert find_anchors("pd.to_camel(x)", g) == []


def test_a_module_path_may_end_in_a_method_if_no_function_fits(tmp_path):
    # modin-6370: `groupby.size()` is DataFrameGroupBy.size of modin/pandas/groupby.py.
    g = graph_of(tmp_path, {
        "modin/pandas/groupby.py": "class DataFrameGroupBy:\n    def size(self):\n        pass\n",
        "modin/pandas/series.py": "class Series:\n    def size(self):\n        pass\n",
        "modin/core/ops.py": "def size(x):\n    pass\n\nclass Op:\n    def size(self):\n        pass\n"})
    assert find_anchors("the high-level `groupby.size()` implementation", g) == [
        "modin/pandas/groupby.py::DataFrameGroupBy.size"]
    assert find_anchors("calls groupby.size(x)", g) == ["modin/pandas/groupby.py::DataFrameGroupBy.size"]
    # only a call: `version.minor` in pandas-56167 is a field name, not Version.minor; and the module path must end
    # at the file: pd.DataFrame (modin.pandas) is no method of modin/pandas/io.py
    assert find_anchors("a name like `groupby.size` or groupby.size", g) == []
    assert find_anchors("x = pandas.size(1)", g) == []
    # a module-level function never gets a second chance this way (conan-10408: files.patch() fits two)
    g2 = graph_of(tmp_path / "c", {"conan/tools/files/patches.py": "def patch(x):\n    pass\n",
                                   "conans/client/tools/files.py": "def patch(x):\n    pass\n"})
    assert find_anchors("files.patch(self)", g2) == []
    # a module-level function still comes first, and two methods in one module fit none
    assert find_anchors("ops.size(x)", g) == ["modin/core/ops.py::size"]
    assert find_anchors("pandas.size(x)", g) == []
