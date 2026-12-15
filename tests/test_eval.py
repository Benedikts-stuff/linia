import pytest
from liniennetz.eval.answer import canonical_list, canonicalize
from liniennetz.eval.gate import g0_decision
from liniennetz.eval.metrics import acc_at_k, file_acc_at_k
from liniennetz.eval.report import build_report
from liniennetz.eval.stats import mcnemar_exact, paired_bootstrap
from liniennetz.graph.build import build_graph
from tests.helpers import FIX

ROOT = "/work/repo"
N = 400
K1 = [i < 160 for i in range(N)]
K3 = [i < 180 for i in range(N)]
HARD = [i % 2 == 0 for i in range(N)]

def verdict(k4, k1=K1, k3=K3, hard=HARD):
    return g0_decision(k4, k1, k3, hard).verdict

def test_canonicalize_variants():
    g = build_graph(FIX)
    assert canonicalize("`./shop/pricing.py::apply_discount`", ROOT, g) == "shop/pricing.py::apply_discount"
    assert canonicalize("a/shop/service.py::OrderService.place", ROOT, g) == "shop/service.py::OrderService.place"
    assert canonicalize("/work/repo/shop/api.py::create_order", ROOT, g) == "shop/api.py::create_order"
    assert canonicalize("shop/service.py::place", ROOT, g) == "shop/service.py::OrderService.place"
    assert canonicalize("apply_discount", ROOT, g) == "shop/pricing.py::apply_discount"
    assert canonicalize("nonsense", ROOT, g) is None

def test_canonical_list_dedupes_and_limits():
    g = build_graph(FIX)
    raws = ["apply_discount", "shop/pricing.py::apply_discount", "nonsense"] + ["create_order"] * 20
    assert canonical_list(raws, ROOT, g) == ["shop/pricing.py::apply_discount", "shop/api.py::create_order"]

def test_acc_at_k():
    assert acc_at_k(["a", "b", "c"], {"b"}, 2) and not acc_at_k(["a", "b", "c"], {"b"}, 1)
    assert not acc_at_k(["a", "b"], {"b", "x"}, 5)
    with pytest.raises(ValueError):
        acc_at_k(["a"], set(), 5)
    assert file_acc_at_k(["f.py::a", "f.py::b", "g.py::c"], {"g.py::z"}, 2)

def test_paired_bootstrap_and_mcnemar():
    a = [True, True, True, False] * 25
    b = [True, False, False, False] * 25
    diff, lo, hi = paired_bootstrap(a, b)
    assert diff == 50.0 and 0 < lo <= diff <= hi
    assert mcnemar_exact(a, b) < 1e-10 and mcnemar_exact(a, a) == 1.0

def test_g0_levels():
    assert verdict([i < 200 for i in range(N)]) == "weiter"
    assert verdict([i < 184 for i in range(N)]) == "weiter-angepasst"
    assert verdict([i < 172 for i in range(N)]) == "grauzone"
    assert verdict([i < 164 for i in range(N)]) == "stopp"

def test_g0_llm_map_ahead_is_grey():
    assert verdict([i < 200 for i in range(N)], k3=[i < 220 for i in range(N)]) == "grauzone"

def test_g0_hard_cases_can_carry_adjusted_targets():
    k1 = [100 <= i < 260 for i in range(N)]
    k4 = [(i < 16) or (104 <= i < 260) for i in range(N)]
    k3 = [200 <= i < 360 for i in range(N)]
    assert verdict(k4, k1=k1, k3=k3, hard=[i < 100 for i in range(N)]) == "weiter-angepasst"

def test_report_has_tables_and_metadata():
    rec = {"instance_id": "t1", "acc1": True, "acc5": True, "acc10": True, "facc5": True,
           "tokens": 1000, "steps": 4, "seconds": 30.0, "map_calls": 2, "status": "ok", "answer": []}
    md = build_report({"K4": [rec]}, {"t1": True}, None, repo_of={"t1": "o/shop"}, meta={"prompt_sha256": "abc"})
    assert ("| Bedingung | n | Acc@1 | Acc@5 | Acc@10 | Datei-Acc@5 | Tokens (Mittel) | "
            "Schritte (Mittel) | Sekunden (Mittel) | Kartennutzung |") in md
    assert "## Acc@5 nach Repo" in md and "## Metadaten" in md and "prompt_sha256: abc" in md

# Beyond the plan's tests: Review Focus 2 (answers in a wrong format are canonicalized, unreadable ones count as
# misses without an abort), exact G0 thresholds, the reason texts, input checks, and the report sections with
# the McNemar p-values of the controller ruling.

from dataclasses import FrozenInstanceError
from liniennetz.eval.gate import G0Result
from liniennetz.eval.metrics import file_of
from liniennetz.graph.model import CodeGraph, FunctionNode

def graph_of(*ids):
    """Graph with one node per id path::qualname and no edges."""
    nodes = {nid: FunctionNode(nid, nid.partition("::")[0], nid.partition("::")[2], 1, 2, False) for nid in ids}
    return CodeGraph(nodes, {})

def run(iid, hit, **changes):
    """Record of one evaluated run as the report reads it; hit sets all four Acc keys."""
    return {"instance_id": iid, "acc1": hit, "acc5": hit, "acc10": hit, "facc5": hit, "tokens": 1000,
            "steps": 4, "seconds": 30.0, "map_calls": 1, "status": "ok", "answer": [], **changes}

def section(md, title):
    """Body of the section ## title, up to the next section."""
    return md.split(f"\n## {title}\n\n", 1)[1].split("\n\n## ", 1)[0].rstrip("\n")

@pytest.mark.parametrize("raw, expected", [
    ("b/shop/pricing.py::apply_discount", "shop/pricing.py::apply_discount"),
    ("shop/pricing.py:apply_discount", "shop/pricing.py::apply_discount"),
    (" shop/pricing.py :: apply_discount\n", "shop/pricing.py::apply_discount"),
    ("`shop/pricing.py`::`apply_discount`", "shop/pricing.py::apply_discount"),
    ("/work/repo/./shop/api.py::create_order", "shop/api.py::create_order"),
    ("OrderService.place", "shop/service.py::OrderService.place"),
    ("shop/service.py::Order.place", "shop/service.py::OrderService.place"),
])
def test_canonicalize_more_formats(raw, expected):
    assert canonicalize(raw, ROOT, build_graph(FIX)) == expected

def test_canonicalize_accepts_a_root_with_trailing_slash():
    assert canonicalize("/work/repo/shop/api.py::create_order", "/work/repo/", build_graph(FIX)) == \
        "shop/api.py::create_order"

@pytest.mark.parametrize("raw", ["", "``", "shop/pricing.py", "shop/pricing.py:7", "shop/api.py::apply_discount",
                                 "/elsewhere/shop/api.py::create_order", "Rabatt in pricing berechnen"])
def test_canonicalize_unreadable_is_none(raw):
    assert canonicalize(raw, ROOT, build_graph(FIX)) is None

def test_canonicalize_needs_a_unique_node():
    g = graph_of("m.py::A.run", "m.py::B.run", "n.py::run", "m.py::A.stop")
    assert canonicalize("run", ROOT, g) is None and canonicalize("m.py::run", ROOT, g) is None
    assert canonicalize("m.py::A.run", ROOT, g) == "m.py::A.run" and canonicalize("A.run", ROOT, g) == "m.py::A.run"
    assert canonicalize("n.py::run", ROOT, g) == "n.py::run"
    assert canonicalize("m.py::stop", ROOT, g) == canonicalize("stop", ROOT, g) == "m.py::A.stop"

def test_canonicalize_reads_a_nested_function_as_the_node_around_it():
    # Ruling 79: nested functions are no nodes; the labels count a change in one for the function around it.
    g = graph_of("m.py::A.run", "m.py::f", "m.py::B.go.inner")
    assert canonicalize("m.py::A.run.helper", ROOT, g) == "m.py::A.run"
    assert canonicalize("m.py::f.inner.deeper", ROOT, g) == "m.py::f"
    assert canonicalize("m.py::B.go.inner.deeper", ROOT, g) == "m.py::B.go.inner"  # the innermost node
    assert canonicalize("m.py::A.helper", ROOT, g) is None  # a class is no node
    assert canonicalize("n.py::f.inner", ROOT, g) is None

def test_canonical_list_cuts_after_dropping_repeats_and_unreadable_entries():
    g = graph_of(*(f"m.py::f{i}" for i in range(12)))
    raws = ["f0", "m.py::f0", "kaputt", ""] + [f"m.py::f{i}" for i in range(1, 12)]
    assert canonical_list(raws, ROOT, g) == [f"m.py::f{i}" for i in range(10)]
    assert canonical_list(raws, ROOT, g, limit=2) == ["m.py::f0", "m.py::f1"]
    assert canonical_list(["kaputt"], ROOT, g) == []

def test_file_level_acc():
    assert file_of("shop/service.py::OrderService.place") == "shop/service.py"
    assert file_acc_at_k(["f.py::a", "f.py::b", "g.py::c"], {"f.py::x", "g.py::y"}, 2)
    assert not file_acc_at_k(["f.py::a", "g.py::c"], {"f.py::a", "h.py::z"}, 5)
    with pytest.raises(ValueError):
        file_acc_at_k(["f.py::a"], set(), 5)

def test_paired_bootstrap_keeps_pairs_and_is_seeded():
    a = [True, False, True, True, False] * 20
    assert paired_bootstrap(a, a) == (0.0, 0.0, 0.0)
    b = [True, False, False, False, True] * 20
    assert paired_bootstrap(a, b) == paired_bootstrap(a, b) and paired_bootstrap(a, b, seed=1)[0] == 20.0

def test_paired_bootstrap_difference_is_exact_at_the_threshold():
    assert paired_bootstrap([i < 190 for i in range(400)], K1)[0] == 7.5
    assert paired_bootstrap([i < 202 for i in range(560)], [i < 160 for i in range(560)])[0] == 7.5

def test_paired_statistics_check_their_input():
    for stat in (paired_bootstrap, mcnemar_exact):
        with pytest.raises(ValueError, match="gleich lang"):
            stat([True, False], [True])
    with pytest.raises(ValueError, match="mindestens eine Aufgabe"):
        paired_bootstrap([], [])

def test_mcnemar_exact_counts_only_discordant_pairs():
    a, b = [True, True, True, False], [False, False, False, False]
    assert mcnemar_exact(a, b) == mcnemar_exact(b, a) == pytest.approx(0.25)
    assert mcnemar_exact(a + [True, False] * 5, b + [True, False] * 5) == pytest.approx(0.25)

def test_g0_weiter_includes_the_threshold():
    res = g0_decision([i < 190 for i in range(N)], K1, K3, HARD)
    assert (res.verdict, res.diff_all) == ("weiter", 7.5)

def test_g0_result_holds_the_differences_and_is_frozen():
    res = g0_decision([i < 200 for i in range(N)], K1, K3, HARD)
    assert (res.diff_all, res.diff_hard, res.diff_vs_llm) == (10.0, 10.0, 5.0)
    assert (res.tasks, res.hits, res.hard_tasks, res.hard_hits) == (
        400, {"K4": 200, "K1": 160, "K3": 180}, 200, {"K4": 100, "K1": 80})
    assert 0 < res.ci_all[0] <= res.diff_all <= res.ci_all[1] and 0 < res.ci_hard[0] <= 10.0 <= res.ci_hard[1]
    with pytest.raises(FrozenInstanceError):
        res.verdict = "stopp"

@pytest.mark.parametrize("hits, k3, start, llm_ahead", [
    (200, K3, "K4 − K1 = +10.00 Punkte (K4 200, K1 160 von 400 Aufgaben) ≥ 7.5, 90-%-Intervall [", False),
    (184, K3, "K4 − K1 = +6.00 Punkte (K4 184, K1 160 von 400 Aufgaben) ≥ 4.5 (unter 7.5), 90-%-Intervall [",
     False),
    (172, K3, "kein Kriterium für weiter, weiter-angepasst oder stopp erfüllt", True),
    (164, K3, "K4 − K1 = +1.00 Punkte (K4 164, K1 160 von 400 Aufgaben) < 2 und auf schweren Fällen +1.00 Punkte "
              "(K4 82, K1 80 von 200 Aufgaben) < 10", True),
    (200, [i < 220 for i in range(N)], "kein Kriterium für weiter, weiter-angepasst oder stopp erfüllt", True),
])
def test_g0_reason_names_the_criterion(hits, k3, start, llm_ahead):
    text = g0_decision([i < hits for i in range(N)], K1, k3, HARD).reason
    assert text.startswith(start) and text.endswith("; LLM-Karte vorn: Mischform prüfen") == llm_ahead

def test_g0_reason_of_the_hard_path():
    k1 = [100 <= i < 260 for i in range(N)]
    k4 = [(i < 16) or (104 <= i < 260) for i in range(N)]
    res = g0_decision(k4, k1, [200 <= i < 360 for i in range(N)], [i < 100 for i in range(N)])
    assert res.reason.startswith("K4 − K1 auf schweren Fällen = +16.00 Punkte (K4 16, K1 0 von 100 Aufgaben) ≥ 15, "
                                 "90-%-Intervall [")
    assert res.reason.endswith("über 0, K4 vor K3 um 3.00 Punkte (K4 172, K3 160 von 400 Aufgaben)")

def test_g0_tie_with_the_llm_map_is_not_ahead():
    # Ruling 29: a tie blocks weiter like an LLM map ahead, and the reason asks for the Mischform check.
    k4 = [i < 200 for i in range(N)]
    res = g0_decision(k4, K1, k4, HARD)
    assert (res.verdict, res.diff_vs_llm) == ("grauzone", 0.0)
    assert res.reason == ("kein Kriterium für weiter, weiter-angepasst oder stopp erfüllt; "
                          "K4 nicht vor K3: Mischform prüfen")

@pytest.mark.parametrize("k4, k3, verdict, note", [
    (K1, K1, "stopp", None),  # a tie with K3, but K4 does not beat K1: no Mischform check
    ([i < 164 for i in range(N)], [i < 164 for i in range(N)], "stopp", "K4 nicht vor K3: Mischform prüfen"),
    ([i < 200 for i in range(N)], [i < 200 for i in range(N)], "grauzone", "K4 nicht vor K3: Mischform prüfen"),
    (K1, K3, "stopp", "LLM-Karte vorn: Mischform prüfen"),  # the LLM map ahead: noted under every verdict
])
def test_g0_names_a_tie_with_the_llm_map_only_when_k4_beats_k1(k4, k3, verdict, note):
    # Ruling 42: the Mischform check after a tie belongs to K4 beating K1; "LLM-Karte vorn" names the first fallback.
    res = g0_decision(k4, K1, k3, HARD)
    assert res.verdict == verdict
    assert ("Mischform" in res.reason) == (note is not None)
    if note is not None:
        assert res.reason.endswith(f"; {note}")

def test_g0_stopp_needs_the_hard_cases_below_10_points():
    k1, hard, k3 = [100 <= i < 260 for i in range(N)], [i < 100 for i in range(N)], [i < 150 for i in range(N)]
    ten = g0_decision([(i < 10) or (110 <= i < 260) for i in range(N)], k1, k3, hard)
    nine = g0_decision([(i < 9) or (109 <= i < 260) for i in range(N)], k1, k3, hard)
    assert (ten.diff_all, ten.diff_hard, ten.verdict) == (0.0, 10.0, "grauzone")
    assert (nine.diff_all, nine.diff_hard, nine.verdict) == (0.0, 9.0, "stopp")

def test_g0_checks_its_input():
    with pytest.raises(ValueError, match="gleich lange"):
        g0_decision(K1, K1, K3, HARD[:-1])
    with pytest.raises(ValueError, match="schwere Aufgabe"):
        g0_decision(K1, K1, K3, [False] * N)

def test_report_rows_in_condition_order_with_shares_and_means():
    k1 = [run("t1", True, tokens=1000, steps=3, seconds=10.0, map_calls=0),
          run("t2", False, tokens=2000, steps=4, seconds=20.0, facc5=True),
          run("t3", False, tokens=4000, steps=4, seconds=31.0, map_calls=2)]
    records = {"K4": [run("t1", True)], "K3": [], "K1": k1, "K0": [run("t1", False, map_calls=0)]}
    md = build_report(records, {"t1": True, "t2": False, "t3": True}, None)
    assert section(md, "Alle Aufgaben").splitlines()[2:] == [
        "| K0 | 1 | 0.0 | 0.0 | 0.0 | 0.0 | 1000 | 4.0 | 30.0 | 0.0 |",
        "| K1 | 3 | 33.3 | 33.3 | 33.3 | 66.7 | 2333 | 3.7 | 20.3 | 66.7 |",
        "| K3 | 0 | – | – | – | – | – | – | – | – |",
        "| K4 | 1 | 100.0 | 100.0 | 100.0 | 100.0 | 1000 | 4.0 | 30.0 | 100.0 |"]
    assert section(md, "Schwere Fälle").splitlines()[3] == \
        "| K1 | 2 | 50.0 | 50.0 | 50.0 | 50.0 | 2500 | 3.5 | 20.5 | 50.0 |"

def test_report_acc5_per_repo():
    records = {"K1": [run("t1", True), run("t2", False), run("t3", False)], "K0": [run("t1", False)]}
    md = build_report(records, {"t1": True, "t2": True, "t3": True}, None,
                      repo_of={"t1": "o/b", "t2": "o/a", "t3": "o/b"})
    assert section(md, "Acc@5 nach Repo") == ("| Repo | K0 | K1 |\n| --- | ---: | ---: |\n"
                                              "| o/a | – | 0.0 (1) |\n| o/b | 0.0 (1) | 50.0 (2) |")

def test_report_g0_block_names_mcnemar_p_values():
    records = {"K4": [run("t1", True), run("t2", True), run("t3", True), run("t4", False)],
               "K1": [run(f"t{i}", False) for i in range(1, 5)],
               "K3": [run("t1", True), run("t2", True), run("t3", True)]}
    g0 = G0Result("weiter", 10.0, (7.5, 12.5), 8.0, (2.0, 14.0), 5.0, "Grund", 40, {"K4": 20, "K1": 16, "K3": 18}, 25,
                  {"K4": 12, "K1": 10})
    md = build_report(records, dict.fromkeys(["t1", "t2", "t3", "t4"], True), g0)
    assert section(md, "G0") == (
        "- Urteil: **weiter**\n- Begründung: Grund\n"
        "- K4 − K1: +10.00 Punkte (K4 20, K1 16 von 40 Aufgaben), 90-%-Intervall [7.50, 12.50]\n"
        "- K4 − K1 auf schweren Fällen: +8.00 Punkte (K4 12, K1 10 von 25 Aufgaben), 90-%-Intervall [2.00, 14.00]\n"
        "- K4 − K3: +5.00 Punkte (K4 20, K3 18 von 40 Aufgaben)\n"
        "- McNemar exakt, K4 gegen K1 (Acc@5, 4 gepaarte Aufgaben): p = 0.25\n"
        "- McNemar exakt, K4 gegen K3 (Acc@5, 3 gepaarte Aufgaben): p = 1")

def test_report_names_mcnemar_only_for_conditions_with_records():
    records = {"K4": [run("t1", True)], "K3": [run("t1", False)]}
    block = section(build_report(records, {"t1": False}, None), "G0")
    assert block.startswith("- Urteil: keines berechnet") and "K4 gegen K3" in block and "K4 gegen K1" not in block

def test_report_sections_in_order_with_sorted_metadata_last():
    md = build_report({"K4": [run("t1", True)]}, {"t1": False}, None,
                      meta={"test_sha256": "c", "git_commit": "a", "prompt_sha256": "b"})
    titles = ["## Alle Aufgaben", "## Schwere Fälle", "## Acc@5 nach Repo", "## G0", "## Metadaten"]
    assert [md.index(t) for t in titles] == sorted(md.index(t) for t in titles)
    assert md.endswith("## Metadaten\n\n- git_commit: a\n- prompt_sha256: b\n- test_sha256: c\n")
    assert section(md, "Acc@5 nach Repo") == "keine Angaben"

def test_report_refuses_records_without_hard_flag_or_repo():
    records = {"K4": [run("t1", True), run("t2", True)]}
    with pytest.raises(ValueError, match="schwer fehlt bei 1 von 2 Aufgaben, etwa bei t2"):
        build_report(records, {"t1": True}, None)
    with pytest.raises(ValueError, match="Repo fehlt bei 1 von 2 Aufgaben, etwa bei t2"):
        build_report(records, {"t1": True, "t2": False}, None, repo_of={"t1": "o/a"})

# Ruling 59: the map's own label forms are readable answers; a bare station id needs the map of the run.

from liniennetz.maps.model import build_map
from tests.helpers import SCORES, words

def fixture_map(g):
    """The K4 map of the fixture: ◉S1 compute_total, S2 create_order, S3 OrderService.place, S4 apply_discount."""
    return build_map("K4", SCORES, g, words, budget=10_000)

@pytest.mark.parametrize("raw, expected", [
    ("OrderService.place [shop/service.py]", "shop/service.py::OrderService.place"),
    ("S3 OrderService.place [shop/service.py]", "shop/service.py::OrderService.place"),
    ("◉S1 compute_total [shop/pricing.py]", "shop/pricing.py::compute_total"),
    ("`◉S1 compute_total [shop/pricing.py]`", "shop/pricing.py::compute_total"),
    ("apply_discount [/work/repo/shop/pricing.py]", "shop/pricing.py::apply_discount"),
    ("S3 shop/service.py::OrderService.place", "shop/service.py::OrderService.place"),
    ("shop/service.py::OrderService.place()", "shop/service.py::OrderService.place"),
    ("compute_total() [shop/pricing.py]", "shop/pricing.py::compute_total"),
    ("apply_discount()", "shop/pricing.py::apply_discount"),
    ("1. shop/pricing.py::apply_discount", "shop/pricing.py::apply_discount"),
    ("- shop/pricing.py::apply_discount", "shop/pricing.py::apply_discount"),
    ("* `shop/pricing.py::apply_discount`", "shop/pricing.py::apply_discount"),
    ("2. S4 apply_discount [shop/pricing.py]", "shop/pricing.py::apply_discount"),
    ("/shop/pricing.py::apply_discount", "shop/pricing.py::apply_discount"),
])
def test_canonicalize_reads_the_labels_of_the_map(raw, expected):
    assert canonicalize(raw, ROOT, build_graph(FIX)) == expected

@pytest.mark.parametrize("raw", ["S3", "◉S1", "S3 nonsense", "apply_discount [shop/api.py]", "[shop/pricing.py]",
                                 "/elsewhere/shop/pricing.py::apply_discount", "1.", "S3()"])
def test_canonicalize_without_a_map_leaves_station_ids_and_wrong_labels_unreadable(raw):
    assert canonicalize(raw, ROOT, build_graph(FIX)) is None

def test_canonicalize_resolves_a_bare_station_id_through_the_map_of_the_run():
    g = build_graph(FIX)
    m = fixture_map(g)
    assert canonicalize("S3", ROOT, g, m) == "shop/service.py::OrderService.place"
    assert canonicalize("◉S1", ROOT, g, m) == canonicalize(" `S1` ", ROOT, g, m) == "shop/pricing.py::compute_total"
    assert canonicalize("1. S4", ROOT, g, m) == "shop/pricing.py::apply_discount"
    assert canonicalize("S9", ROOT, g, m) is None
    raws = ["S1", "shop/pricing.py::compute_total", "S4", "S9"]
    assert canonical_list(raws, ROOT, g, station_map=m) == ["shop/pricing.py::compute_total",
                                                             "shop/pricing.py::apply_discount"]
    assert canonical_list(raws, ROOT, g) == ["shop/pricing.py::compute_total"]

# Ruling 67: differences next to a threshold with two decimals and their hits, the basis of G0, paired lines for the
# conditions on subsamples.

from liniennetz.eval.report import G0Basis

def test_g0_reason_does_not_round_across_a_threshold():
    n, hard = 560, [i % 2 == 0 for i in range(560)]
    low = g0_decision([i < 120 for i in range(n)], [i < 109 for i in range(n)], [i < 100 for i in range(n)], hard)
    assert low.verdict == "stopp"
    assert low.reason == ("K4 − K1 = +1.96 Punkte (K4 120, K1 109 von 560 Aufgaben) < 2 und auf schweren Fällen "
                          "+1.79 Punkte (K4 60, K1 55 von 280 Aufgaben) < 10")
    n = 710
    high = g0_decision([i < 253 for i in range(n)], [i < 200 for i in range(n)], [i < 200 for i in range(n)],
                       [i % 2 == 0 for i in range(n)])
    assert high.verdict == "weiter-angepasst"
    assert high.reason.startswith("K4 − K1 = +7.46 Punkte (K4 253, K1 200 von 710 Aufgaben) ≥ 4.5 (unter 7.5), "
                                  "90-%-Intervall [")

def test_report_g0_block_names_its_basis_and_marks_a_provisional_verdict():
    records = {"K4": [run("t1", True)], "K1": [run("t1", False)], "K3": [run("t1", True)]}
    g0 = g0_decision([True], [False], [True], [True])
    hard = {"t1": True, "t2": True}
    full = section(build_report(records, hard, g0, basis=G0Basis(1, 1, {"K1": 0, "K3": 0, "K4": 0}, False)), "G0")
    assert full.splitlines()[:3] == ["- Urteil: **grauzone**", f"- Begründung: {g0.reason}",
                                     "- Grundlage: auf 1 von 1 Aufgaben; ohne fertigen Lauf: K1 0, K3 0, K4 0"]
    part = G0Basis(1, 2, {"K1": 1, "K3": 1, "K4": 1}, True, hard_only=True)
    lines = section(build_report(records, hard, g0, basis=part), "G0").splitlines()
    assert lines[0] == "- Urteil: **grauzone** (vorläufig: nicht jede Aufgabe hat fertige Läufe von K1, K3 und K4)"
    assert lines[2] == ("- Grundlage: auf 1 von 2 Aufgaben (nur schwere Fälle); ohne fertigen Lauf: K1 1, K3 1, "
                        "K4 1")
    none = section(build_report(records, hard, None, basis=G0Basis(0, 2, {"K1": 2, "K3": 2, "K4": 1}, True)), "G0")
    assert none.splitlines()[:2] == ["- Urteil: keines berechnet",
                                     "- Grundlage: auf 0 von 2 Aufgaben; ohne fertigen Lauf: K1 2, K3 2, K4 1"]

def test_report_pairs_k4s_with_k4_and_k0_with_k1_on_their_common_tasks():
    records = {"K4": [run("t1", True), run("t2", True), run("t3", False)], "K4s": [run("t2", False), run("t3", False)],
               "K1": [run("t1", False), run("t2", True), run("t3", True)], "K0": [run("t1", True), run("t3", True)]}
    block = section(build_report(records, dict.fromkeys(["t1", "t2", "t3"], True), None), "G0")
    assert block.splitlines()[-2:] == [
        "- K4s − K4: -50.00 Punkte (K4s 0, K4 1 von 2 Aufgaben), McNemar exakt p = 1",
        "- K0 − K1: +50.00 Punkte (K0 2, K1 1 von 2 Aufgaben), McNemar exakt p = 1"]
    assert "K4s − K4" not in section(build_report({"K4": [run("t1", True)], "K4s": [run("t2", True)]},
                                                  {"t1": True, "t2": True}, None), "G0")
