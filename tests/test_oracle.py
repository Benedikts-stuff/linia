from liniennetz.graph.build import build_graph
from liniennetz.labels.routes import TaskLabels
from liniennetz.maps.model import build_map
from liniennetz.maps.oracle import coverage, covered_fixes, oracle_scores
from tests.helpers import FIX, ROUNDTRIP, graph_of, words

def lab(tid, fixes, route, repo="o/r"):
    return TaskLabels(tid, repo, (), frozenset(fixes), tuple(route), None, True)

def test_tasks_sharing_a_fix_function_are_left_out():
    target = lab("t", {"shop/pricing.py::apply_discount"}, [])
    a = lab("a", {"shop/pricing.py::compute_total"},
            ["shop/api.py::create_order", "shop/service.py::OrderService.place", "shop/pricing.py::compute_total"])
    b = lab("b", {"shop/pricing.py::apply_discount"}, ["shop/api.py::create_order", "shop/pricing.py::apply_discount"])
    other_repo = lab("c", {"shop/repo.py::save_order"}, ["shop/repo.py::save_order"], repo="o/other")
    assert oracle_scores(target, [target, a, b, other_repo]) == {
        "shop/api.py::create_order": 1.0,
        "shop/service.py::OrderService.place": 1.0,
        "shop/pricing.py::compute_total": 1.0}

def test_each_task_counts_once_per_node():
    target = lab("t", {"x.py::z"}, [])
    a = lab("a", {"shop/pricing.py::compute_total"},
            ["shop/api.py::create_order", "shop/api.py::create_order", "shop/pricing.py::compute_total"])
    b = lab("b", {"shop/repo.py::save_order"}, ["shop/api.py::create_order", "shop/repo.py::save_order"])
    s = oracle_scores(target, [a, b])
    assert (s["shop/api.py::create_order"], s["shop/pricing.py::compute_total"], s["shop/repo.py::save_order"]) == (1.0, 0.5, 0.5)

def test_strict_removes_the_targets_fix_functions():
    target = lab("t", {"shop/pricing.py::compute_total"}, [])
    a = lab("a", {"shop/repo.py::save_order"},
            ["shop/api.py::create_order", "shop/pricing.py::compute_total", "shop/repo.py::save_order"])
    s = oracle_scores(target, [a], strict=True)
    assert "shop/pricing.py::compute_total" not in s and s["shop/api.py::create_order"] == 1.0

def test_allowed_ids_restrict_the_pool():
    target = lab("t", {"x.py::z"}, [])
    a = lab("a", {"shop/repo.py::save_order"}, ["shop/repo.py::save_order"])
    b = lab("b", {"shop/api.py::create_order"}, ["shop/api.py::create_order"])
    assert oracle_scores(target, [a, b], allowed_ids={"a"}) == {"shop/repo.py::save_order": 1.0}

def test_coverage_radius():
    g = build_graph(FIX)
    m = build_map("K4", {"shop/api.py::create_order": 1.0}, g, words, budget=10_000)
    assert coverage(m, g, {"shop/service.py::OrderService.place"})
    assert not coverage(m, g, {"shop/pricing.py::apply_discount"})

# Beyond the plan's tests: each pool rule on its own (the target's id; allowed_ids that are empty or
# name left-out tasks), scaling after the strict removal, no counted node, and coverage at the radius
# against call direction, with several fix functions, at radius 0, without stations, for a fix
# function outside the graph and without steps through test functions.

def test_a_pool_entry_with_the_targets_id_is_left_out():
    target = lab("t", {"x.py::z"}, [])
    same_id = lab("t", {"shop/repo.py::save_order"}, ["shop/repo.py::save_order"])
    a = lab("a", {"shop/api.py::create_order"}, ["shop/api.py::create_order"])
    assert oracle_scores(target, [same_id, a]) == {"shop/api.py::create_order": 1.0}

def test_allowed_ids_never_bring_back_left_out_tasks():
    target = lab("t", {"shop/pricing.py::apply_discount"}, ["shop/pricing.py::apply_discount"])
    sharing = lab("b", {"shop/pricing.py::apply_discount"}, ["shop/api.py::create_order"])
    other_repo = lab("c", {"shop/repo.py::save_order"}, ["shop/repo.py::save_order"], repo="o/other")
    a = lab("a", {"shop/billing.py::build_lines"}, ["shop/billing.py::build_lines"])
    assert oracle_scores(target, [target, sharing, other_repo, a], allowed_ids={"t", "b", "c", "a"}) == {
        "shop/billing.py::build_lines": 1.0}

def test_empty_allowed_ids_leave_no_task():
    # The earliest task of a repo has no earlier tasks: its past map must not fall back to the whole pool.
    target = lab("t", {"x.py::z"}, [])
    a = lab("a", {"shop/repo.py::save_order"}, ["shop/repo.py::save_order"])
    assert oracle_scores(target, [a], allowed_ids=set()) == {}

def test_strict_scales_without_the_targets_fix_functions():
    target = lab("t", {"shop/pricing.py::compute_total"}, [])
    a = lab("a", {"shop/repo.py::save_order"}, ["shop/pricing.py::compute_total", "shop/repo.py::save_order"])
    b = lab("b", {"shop/billing.py::build_lines"}, ["shop/billing.py::build_lines", "shop/pricing.py::compute_total"])
    # K4 keeps the target's fix function where other routes pass it; K4s removes it before scaling.
    assert oracle_scores(target, [a, b]) == {
        "shop/pricing.py::compute_total": 1.0, "shop/repo.py::save_order": 0.5, "shop/billing.py::build_lines": 0.5}
    assert oracle_scores(target, [a, b], strict=True) == {
        "shop/repo.py::save_order": 1.0, "shop/billing.py::build_lines": 1.0}

def test_without_a_counted_node_there_are_no_scores():
    target = lab("t", {"shop/pricing.py::compute_total"}, [])
    only_the_fix = lab("a", {"shop/repo.py::save_order"}, ["shop/pricing.py::compute_total"])
    assert oracle_scores(target, []) == {}
    assert oracle_scores(target, [only_the_fix], strict=True) == {}

def test_coverage_reaches_the_radius_against_call_direction():
    g = build_graph(FIX)
    m = build_map("K4", {"shop/billing.py::build_lines": 1.0}, g, words, budget=10_000)
    # build_lines -> compute_total <- OrderService.place: two edges, the second against call direction.
    assert coverage(m, g, {"shop/service.py::OrderService.place"})
    # create_order calls OrderService.place: three edges.
    assert not coverage(m, g, {"shop/api.py::create_order"})
    assert coverage(m, g, {"shop/api.py::create_order"}, radius=3)

def test_coverage_needs_every_fix_function():
    g = build_graph(FIX)
    m = build_map("K4", {"shop/api.py::create_order": 1.0}, g, words, budget=10_000)
    assert coverage(m, g, {"shop/service.py::OrderService.place", "shop/pricing.py::compute_total"})
    assert not coverage(m, g, {"shop/service.py::OrderService.place", "shop/pricing.py::apply_discount"})

def test_covered_fixes_names_each_covered_fix_function():
    # Ruling 34: the share of fix functions comes next to the share of tasks.
    g = build_graph(FIX)
    m = build_map("K4", {"shop/api.py::create_order": 1.0}, g, words, budget=10_000)
    fixes = {"shop/service.py::OrderService.place", "shop/pricing.py::apply_discount", "shop/broken.py::oops"}
    assert covered_fixes(m, g, fixes) == {"shop/service.py::OrderService.place"}
    assert covered_fixes(m, g, fixes, radius=3) == {
        "shop/service.py::OrderService.place", "shop/pricing.py::apply_discount"}

def test_a_station_covers_itself_at_radius_zero():
    g = build_graph(FIX)
    m = build_map("K4", {"shop/api.py::create_order": 1.0}, g, words, budget=10_000)
    assert coverage(m, g, {"shop/api.py::create_order"}, radius=0)
    assert not coverage(m, g, {"shop/service.py::OrderService.place"}, radius=0)

def test_no_stations_or_a_fix_function_outside_the_graph_are_not_covered():
    g = build_graph(FIX)
    assert not coverage(build_map("K4", {}, g, words, budget=10_000), g, {"shop/api.py::create_order"})
    m = build_map("K4", {"shop/api.py::create_order": 1.0}, g, words, budget=10_000)
    # shop/broken.py does not parse, so oops is no node of the graph.
    assert not coverage(m, g, {"shop/broken.py::oops"}, radius=10)

def test_a_test_function_never_connects_a_station_and_a_fix_function(tmp_path):
    # Ruling 22: test_roundtrip calls the station export and parse, but the ball never steps through it.
    g = graph_of(tmp_path, ROUNDTRIP)
    m = build_map("K4", {"pkg/api.py::export": 1.0}, g, words, budget=10_000)
    assert coverage(m, g, {"pkg/api.py::render"})
    assert not coverage(m, g, {"pkg/other.py::parse"})
    # A fix function that is a test function is never covered, although it calls the station.
    assert not coverage(m, g, {"tests/test_roundtrip.py::test_roundtrip"})
