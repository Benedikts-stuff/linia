from liniennetz.graph.build import build_graph
from liniennetz.labels.anchors import distance, extract_mentions, find_anchors, is_hard
from liniennetz.labels.routes import label_task, shortest_route
from tests.helpers import FIX, FIXDIR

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
# ties, an anchor that is a fix function, no connection).

def graph_of(root, files):
    for rel, content in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    return build_graph(root)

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
