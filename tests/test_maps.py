from liniennetz.graph.build import build_graph
from liniennetz.maps.model import build_map, choose_k
from liniennetz.maps.project import bucket_commits, project_scores, survival
from tests.helpers import FIX, SCORES, words

def test_choose_k():
    assert (choose_k(7), choose_k(2500), choose_k(90_000)) == (30, 50, 200)

def test_build_map_selects_stations_and_lines():
    g = build_graph(FIX)
    m = build_map("K4", SCORES, g, words, budget=10_000)
    assert [s.node_id for s in m.stations] == [
        "shop/pricing.py::compute_total", "shop/api.py::create_order",
        "shop/service.py::OrderService.place", "shop/pricing.py::apply_discount",
        "shop/billing.py::build_lines"]
    assert [s.sid for s in m.stations] == ["S1", "S2", "S3", "S4", "S5"]
    assert [l.stops for l in m.lines] == [("S2", "S3", "S1", "S4"), ("S5", "S1", "S4")]
    assert m.interchanges() == {"S1", "S4"}

def test_text_format():
    g = build_graph(FIX)
    lines = build_map("K4", SCORES, g, words, budget=10_000).to_text(g).splitlines()
    assert lines[0] == "Karte: 5 Stationen, 2 Linien (◉ = Umsteigestation)"
    assert lines[1] == ("L1: S2 create_order [shop/api.py] > S3 OrderService.place [shop/service.py] > "
                        "◉S1 compute_total [shop/pricing.py] > ◉S4 apply_discount [shop/pricing.py]")

def test_budget_drops_lowest_scores_first():
    g = build_graph(FIX)
    m = build_map("K4", SCORES, g, words, budget=25)
    assert words(m.to_text(g)) <= 25
    assert [s.sid for s in m.stations] == ["S1", "S2", "S3", "S4"]

def test_projection_and_survival():
    g = build_graph(FIX)
    scores = {"shop/api.py::create_order": 1.0, "gone.py::x": 1.0, "tests/test_api.py::test_create_order": 1.0}
    assert project_scores(scores, g) == {"shop/api.py::create_order": 1.0}
    assert survival({"shop/api.py::create_order": 1.0, "gone.py::x": 0.5}, g) == 0.5

def test_bucket_commits_maps_to_lower_median():
    assert bucket_commits({"a": 1, "b": 2, "c": 3, "d": 4, "e": 5, "f": 6}, 3) == {
        "a": "a", "b": "a", "c": "c", "d": "c", "e": "e", "f": "e"}

# Beyond the plan's tests: ids outside the graph (controller ruling), the k limit and rank order,
# the line builder's rules one by one, single stations in the text, JSON and lookups, and the edge
# cases of the budget loop, survival and time buckets.

import json
import pytest
from liniennetz.config import MAX_LINES
from liniennetz.graph.model import CodeGraph, FunctionNode
from liniennetz.maps.lines import build_lines, station_edges
from liniennetz.maps.model import Line, Station, StationMap

def nid(name):
    return f"m.py::{name}"

def graph_of(calls, names=()):
    """Graph of functions in m.py; calls maps a caller's name to its callees' names."""
    all_names = sorted({*names, *calls, *(callee for callees in calls.values() for callee in callees)})
    nodes = {nid(n): FunctionNode(nid(n), "m.py", n, i, i, False) for i, n in enumerate(all_names, start=1)}
    return CodeGraph(nodes, {nid(caller): {nid(c) for c in callees} for caller, callees in calls.items()})

def test_build_map_ignores_unknown_and_test_ids():
    g = build_graph(FIX)
    noisy = {"gone.py::x": 2.0, **SCORES, "tests/test_api.py::test_create_order": 3.0}
    assert build_map("K4", noisy, g, words, budget=10_000) == build_map("K4", SCORES, g, words, budget=10_000)

def test_build_map_keeps_the_k_best_and_breaks_ties_by_node_id():
    names = [f"f{i:02}" for i in range(40)]  # 40 functions: k = 30
    scores = {nid(n): 1.0 for n in reversed(names)} | {nid("f39"): 2.0}
    m = build_map("K4", scores, graph_of({}, names), words, budget=10_000)
    assert [s.node_id for s in m.stations] == [nid("f39")] + [nid(n) for n in names[:29]]
    assert [s.sid for s in m.stations] == [f"S{i}" for i in range(1, 31)]

def test_station_edges_stop_at_stations_and_at_depth():
    g = graph_of({"s": ["a1", "b1", "t2"], "a1": ["a2", "s"], "a2": ["a3"], "a3": ["t"],
                  "b1": ["b2"], "b2": ["b3"], "b3": ["b4"], "b4": ["u"], "t2": ["v"]})
    stations = [nid(n) for n in ("s", "t", "t2", "u", "v")]
    assert station_edges(g, stations) == {
        nid("s"): {nid("t"), nid("t2")}, nid("t"): set(), nid("t2"): {nid("v")}, nid("u"): set(), nid("v"): set()}
    assert station_edges(g, stations, depth=5)[nid("s")] == {nid("t"), nid("t2"), nid("u")}

def test_without_entry_the_best_station_is_the_only_entry():
    g = graph_of({"a": ["b"], "b": ["c"], "c": ["a"]})
    stations = [Station("S1", nid("b"), 0.9), Station("S2", nid("a"), 0.5), Station("S3", nid("c"), 0.5)]
    assert build_lines(g, stations) == [Line("L1", ("S1", "S3", "S2"))]

def test_ties_go_to_the_lower_sid_number():
    g = graph_of({"a": ["b", "c"], "d": ["b"]})
    stations = [Station("S10", nid("a"), 1.0), Station("S9", nid("d"), 1.0),
                Station("S100", nid("b"), 0.5), Station("S99", nid("c"), 0.5)]
    assert build_lines(g, stations) == [Line("L1", ("S9", "S100")), Line("L2", ("S10", "S99"))]

def test_at_most_max_lines_lines():
    entries = [f"e{i:02}" for i in range(MAX_LINES + 1)]
    g = graph_of({e: ["hub"] for e in entries})
    stations = [Station(f"S{i}", nid(e), 1.0) for i, e in enumerate(entries, start=1)]
    hub = Station(f"S{len(entries) + 1}", nid("hub"), 0.5)
    lines = build_lines(g, [*stations, hub])
    assert [line.stops for line in lines] == [(s.sid, hub.sid) for s in stations[:MAX_LINES]]
    assert [line.lid for line in lines] == [f"L{i}" for i in range(1, MAX_LINES + 1)]

def test_text_lists_stations_without_a_line_last():
    g = build_graph(FIX)
    alone = {"shop/repo.py::save_order": 1.0, "shop/pricing.py::apply_discount": 0.9}
    assert build_map("K3", alone, g, words, budget=10_000).to_text(g).splitlines() == [
        "Karte: 2 Stationen, 0 Linien (◉ = Umsteigestation)",
        "Einzelstationen: S1 save_order [shop/repo.py], S2 apply_discount [shop/pricing.py]"]
    mixed = {**alone, "shop/billing.py::render_pdf": 0.8, "shop/billing.py::build_lines": 0.7}
    assert build_map("K3", mixed, g, words, budget=10_000).to_text(g).splitlines()[1:] == [
        "L1: S3 render_pdf [shop/billing.py] > S4 build_lines [shop/billing.py] > S2 apply_discount [shop/pricing.py]",
        "Einzelstationen: S1 save_order [shop/repo.py]"]

def test_map_json_round_trip_and_lookups():
    m = build_map("K4", SCORES, build_graph(FIX), words, budget=10_000)
    assert StationMap.from_json(json.loads(json.dumps(m.to_json()))) == m
    assert m.station("S3").node_id == "shop/service.py::OrderService.place"
    assert m.by_node("shop/api.py::create_order").sid == "S2"
    assert m.by_node("shop/repo.py::save_order") is None
    with pytest.raises(KeyError):
        m.station("S99")

def test_budget_below_the_header_gives_a_map_without_stations():
    m = build_map("K4", SCORES, build_graph(FIX), words, budget=1)
    assert (m.stations, m.lines) == ([], [])

def test_survival_without_chosen_ids_is_zero():
    # Ruling 28: an empty selection keeps no station, so K3 picks anew instead of drawing a map without stations.
    g = build_graph(FIX)
    assert survival({}, g) == survival({"shop/api.py::create_order": 0.0}, g) == 0.0

def test_bucket_commits_gives_the_rest_to_the_first_buckets():
    times = {"g": 7, "f": 6, "e": 5, "d": 4, "c": 3, "b": 2, "a": 1}
    assert bucket_commits(times, 3) == {"a": "b", "b": "b", "c": "b", "d": "d", "e": "d", "f": "f", "g": "f"}

def test_bucket_commits_breaks_time_ties_by_commit_and_allows_few_commits():
    assert bucket_commits({"y": 5, "x": 5, "z": 1}, 1) == {"z": "x", "x": "x", "y": "x"}
    assert bucket_commits({"y": 5, "x": 5}, 3) == {"x": "x", "y": "y"}
    assert bucket_commits({}, 3) == {}
