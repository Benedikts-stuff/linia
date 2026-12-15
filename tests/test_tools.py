import json
import shutil
import pytest
from tests.helpers import make_box

def names(box):
    return [s["function"]["name"] for s in box.schemas()]

def test_schemas_per_condition():
    assert names(make_box(False)) == ["oeffne", "suche", "springe", "antworte"]
    assert names(make_box(True)) == ["oeffne", "suche", "springe", "station", "antworte"]

def test_oeffne_numbers_lines_and_appends_position():
    out, final = make_box().call("oeffne", json.dumps({"datei": "shop/pricing.py", "von": 6, "bis": 8}))
    assert "6: def compute_total(items, code=None):" in out and not final
    assert out.splitlines()[-1] == "Du bist hier: S1 compute_total [shop/pricing.py] · zuvor: –"

def test_position_snaps_to_nearest_station():
    out, _ = make_box().call("oeffne", json.dumps({"datei": "shop/repo.py", "von": 1, "bis": 2}))
    assert out.splitlines()[-1] == "Du bist hier: S3 OrderService.place [shop/service.py] · zuvor: –"

def test_station_shows_code_and_tracks_history():
    box = make_box()
    box.call("station", json.dumps({"id": "S2"}))
    out, _ = box.call("station", json.dumps({"id": "S3"}))
    assert "shop/service.py:5-7" in out
    assert out.splitlines()[-1] == "Du bist hier: S3 OrderService.place [shop/service.py] · zuvor: S2 create_order"
    assert box.map_calls == 2

def test_springe_finds_definition_by_name():
    out, _ = make_box(False).call("springe", json.dumps({"symbol": "save_order"}))
    assert "shop/repo.py::save_order" in out

@pytest.mark.skipif(shutil.which("rg") is None, reason="ripgrep fehlt")
def test_suche_limits_hits():
    out, _ = make_box(False).call("suche", json.dumps({"text": "def "}))
    assert 0 < len(out.splitlines()) <= 20

def test_errors_are_messages_not_exceptions():
    box = make_box()
    assert box.call("fliegen", "{}")[0].startswith("Fehler: unbekanntes Werkzeug")
    assert box.call("oeffne", "{kaputt")[0].startswith("Fehler: Argumente sind kein gültiges JSON")
    assert box.call("station", json.dumps({"id": "S99"}))[0].startswith("Fehler: unbekannte Station")

def test_antworte_ends_the_run():
    box = make_box()
    _, final = box.call("antworte", json.dumps({"funktionen": ["shop/pricing.py::apply_discount"], "begruendung": ["Rabatt"]}))
    assert final and box.final_answer == ["shop/pricing.py::apply_discount"]

# Beyond the plan's tests: the position rules (ties, depth, staying put), the controller rulings
# (robust arguments, the search timeout, a missing ripgrep), and the formats and limits of each tool.

import subprocess
import threading
import time
from pathlib import Path
from types import SimpleNamespace
import jedi.cache
import parso.cache
from liniennetz.config import OPEN_MAX_LINES, POSITION_SNAP_DEPTH, SEARCH_MAX_HITS, STATION_MAX_CODE_LINES
from liniennetz.graph.build import build_graph
from liniennetz.graph.model import CodeGraph, FunctionNode
from liniennetz.harness import tools
from liniennetz.harness.position import PositionTracker
from liniennetz.harness.tools import Toolbox
from liniennetz.maps.model import Station, StationMap, build_map
from tests.helpers import FIX, FIXDIR, words

NOWHERE = "Du bist hier: noch nirgends · zuvor: –"
needs_rg = pytest.mark.skipif(shutil.which("rg") is None, reason="ripgrep fehlt")

def nid(name):
    return f"m.py::{name}"

def tracker_of(calls, stations, tests=()):
    """Tracker on functions in m.py; calls maps a caller to its callees, stations a sid to a function, and the
    functions named in tests are test functions."""
    all_names = sorted({*stations.values(), *calls, *(c for callees in calls.values() for c in callees)})
    nodes = {nid(n): FunctionNode(nid(n), "m.py", n, i, i, n in tests) for i, n in enumerate(all_names, start=1)}
    g = CodeGraph(nodes, {nid(caller): {nid(c) for c in callees} for caller, callees in calls.items()})
    return PositionTracker(g, StationMap("K4", [Station(s, nid(n), 1.0) for s, n in stations.items()], []))

def plain_box(repo, files):
    """Toolbox without a map on a repo of the given files (relative path -> text)."""
    for path, text in files.items():
        (repo / path).parent.mkdir(parents=True, exist_ok=True)
        (repo / path).write_text(text)
    return Toolbox(repo, build_graph(repo), None, None)

def oeffne(box, **args):
    return box.call("oeffne", json.dumps(args))

def suche(box, text):
    return box.call("suche", json.dumps({"text": text}))

def springe(box, symbol):
    return box.call("springe", json.dumps({"symbol": symbol}))

def station(box, given):
    return box.call("station", json.dumps({"id": given}))[0].split("\n")

def antworte(box, **args):
    return box.call("antworte", json.dumps(args))

def window(out):
    """First line, last line and number of lines of an oeffne result."""
    lines = out.splitlines()
    return lines[0], lines[-1], len(lines)

def raising(error):
    def fail(*args):
        raise error
    return fail

def test_position_tie_goes_to_the_lower_sid_number():
    # z has the lowest sid number but the highest name: neither sid text nor node id order picks it
    t = tracker_of({"x": ["a", "b", "c", "z"]}, {"S10": "a", "S11": "b", "S12": "c", "S2": "z"})
    t.visit_node(nid("x"))
    assert t.line() == "Du bist hier: S2 z [m.py] · zuvor: –"

def test_position_snaps_at_most_position_snap_depth_edges_far():
    near = [f"n{i}" for i in range(POSITION_SNAP_DEPTH)] + ["s1"]  # n0 is POSITION_SNAP_DEPTH edges from s1
    far = [f"f{i}" for i in range(POSITION_SNAP_DEPTH + 1)] + ["s2"]
    calls = {a: [b] for chain in (near, far) for a, b in zip(chain, chain[1:])}
    t = tracker_of(calls, {"S1": "s1", "S2": "s2"})
    t.visit_node(nid("f0"))
    assert t.line() == NOWHERE
    t.visit_node(nid("n0"))
    assert t.line() == "Du bist hier: S1 s1 [m.py] · zuvor: –"

def test_position_never_snaps_through_a_test_function():
    # Ruling 44: test_x calls the current function x and the station s, but a path through a test is no way through
    # the code, so x snaps nowhere; a test function that is itself the start snaps to the stations it calls.
    t = tracker_of({"test_x": ["x", "s"]}, {"S1": "s"}, tests={"test_x"})
    t.visit_node(nid("x"))
    assert t.line() == NOWHERE
    t.visit_node(nid("test_x"))
    assert t.line() == "Du bist hier: S1 s [m.py] · zuvor: –"

def test_position_stays_outside_functions_and_on_the_same_station():
    box = make_box()
    box.call("station", json.dumps({"id": "S2"}))
    box.call("station", json.dumps({"id": "S3"}))
    expected = "Du bist hier: S3 OrderService.place [shop/service.py] · zuvor: S2 create_order"
    out, _ = oeffne(box, datei="shop/service.py", von=1, bis=2)  # imports only
    assert out.splitlines() == ["1: from shop.pricing import compute_total", "2: from shop.repo import save_order",
                                expected]
    assert station(box, "S3")[-1] == expected

@pytest.mark.parametrize("datei", ["./shop/pricing.py", "a/shop/pricing.py", "b/shop/pricing.py",
                                   str(FIX / "shop" / "pricing.py")])
def test_oeffne_accepts_path_variants_and_visits_the_file(datei):
    out, _ = oeffne(make_box(), datei=datei, von=6, bis=6)
    assert out.splitlines() == ["6: def compute_total(items, code=None):",
                                "Du bist hier: S1 compute_total [shop/pricing.py] · zuvor: –"]

def test_oeffne_visits_the_first_line_it_shows():
    out, _ = oeffne(make_box(), datei="shop/pricing.py", von=1, bis=8)  # 1: apply_discount, 8: compute_total
    assert out.splitlines()[-1] == "Du bist hier: S4 apply_discount [shop/pricing.py] · zuvor: –"

@pytest.mark.parametrize("datei", ["../patches/discount.diff", str(FIXDIR / "issues" / "discount.md"),
                                   "shop/fehlt.py", "shop"])
def test_oeffne_rejects_missing_files_and_paths_outside_the_repo(datei):
    assert oeffne(make_box(False), datei=datei, von=1, bis=1) == (f"Fehler: Datei nicht gefunden: {datei}", False)

def test_oeffne_follows_no_symlink_out_of_the_repo_and_prefers_a_real_folder_a(tmp_path):
    (tmp_path / "geheim.py").write_text("PASSWORT = 1\n")
    box = plain_box(tmp_path / "repo", {"a/x.py": "print('a')\n", "x.py": "print('oben')\n"})
    (tmp_path / "repo" / "link.py").symlink_to(tmp_path / "geheim.py")
    assert oeffne(box, datei="link.py", von=1, bis=1) == ("Fehler: Datei nicht gefunden: link.py", False)
    assert oeffne(box, datei="a/x.py", von=1, bis=1) == ("1: print('a')", False)

def test_oeffne_line_numbers_may_be_strings_and_default_to_a_full_window(tmp_path):
    n = OPEN_MAX_LINES + 50
    box = plain_box(tmp_path, {"lang.txt": "".join(f"zeile {nr}\n" for nr in range(1, n + 1))})
    assert oeffne(box, datei="lang.txt", von="3", bis=" 4 ") == ("3: zeile 3\n4: zeile 4", False)
    assert window(oeffne(box, datei="lang.txt")[0]) == (
        "1: zeile 1", f"{OPEN_MAX_LINES}: zeile {OPEN_MAX_LINES}", OPEN_MAX_LINES)
    assert window(oeffne(box, datei="lang.txt", von=10)[0]) == (
        "10: zeile 10", f"{OPEN_MAX_LINES + 9}: zeile {OPEN_MAX_LINES + 9}", OPEN_MAX_LINES)
    assert window(oeffne(box, datei="lang.txt", von=0, bis=n + 99)[0]) == (
        "1: zeile 1", f"{OPEN_MAX_LINES}: zeile {OPEN_MAX_LINES}", OPEN_MAX_LINES)
    assert window(oeffne(box, datei="lang.txt", von=n - 1, bis=n + 99)[0]) == (
        f"{n - 1}: zeile {n - 1}", f"{n}: zeile {n}", 2)

def test_oeffne_reports_empty_ranges_and_bad_numbers(tmp_path):
    box = plain_box(tmp_path, {"kurz.py": "a = 1\nb = 2\n"})
    assert oeffne(box, datei="kurz.py", von=3) == (
        f"Fehler: keine Zeilen im Bereich 3-{OPEN_MAX_LINES + 2}; kurz.py hat 2 Zeilen", False)
    assert oeffne(box, datei="kurz.py", von=2, bis=1) == (
        "Fehler: keine Zeilen im Bereich 2-1; kurz.py hat 2 Zeilen", False)
    assert oeffne(box, datei="kurz.py", von="zwei") == ("Fehler: von ist keine Zeilennummer: zwei", False)

def test_oeffne_shows_undecodable_bytes_as_replacement_characters(tmp_path):
    box = plain_box(tmp_path, {})
    (tmp_path / "latin1.py").write_bytes(b"x = '\xe4'\n")
    assert oeffne(box, datei="latin1.py") == ("1: x = '\ufffd'", False)

def test_shown_lines_are_cut_at_500_characters(tmp_path):
    # harness-4: one long line (generated data, JSON) must not blow the context budget or the token count.
    long, edge = "x = '" + "a" * 600 + "'", "y = '" + "b" * 494 + "'"  # 607 and exactly 500 characters
    box = plain_box(tmp_path, {"data.py": f"def f():\n    {long}\n{edge}\n"})
    assert oeffne(box, datei="data.py", von=2) == (f"2:     {long[:496]}…[gekürzt]\n3: {edge}", False)
    assert springe(box, "f")[0].split("\n")[3] == f"2:     {long[:496]}…[gekürzt]"

@needs_rg
def test_suche_gives_the_first_hits_in_path_order_cut_to_200_characters(tmp_path):
    files = {f"f{i:02}.py": f"treffer {i:02}\n" for i in range(SEARCH_MAX_HITS)}
    files["f01.py"] = "treffer 01\r\n"
    files["f03.py"] = "treffer " + "x" * 300 + "\n"
    box = plain_box(tmp_path, files)
    lines = suche(box, "treffer")[0].split("\n")
    last = SEARCH_MAX_HITS - 1
    assert len(lines) == SEARCH_MAX_HITS  # exactly SEARCH_MAX_HITS hits: nothing was cut, no note
    assert (lines[0], lines[1], lines[-1]) == (
        "./f00.py:1:treffer 00", "./f01.py:1:treffer 01", f"./f{last:02}.py:1:treffer {last:02}")
    assert lines[3].startswith("./f03.py:1:treffer xxx") and len(lines[3]) == 200
    assert suche(box, "gibt es nicht") == ("Keine Treffer.", False)

@needs_rg
def test_suche_lists_hits_in_python_files_first_and_names_the_hits_it_cut(tmp_path):
    # Ruling 61: upper-case top-level files and doc folders sort before the package in path order.
    files = {"CHANGES.md": "treffer\n", "NEWS.md": "treffer\ntreffer\n", "docs/api.rst": "treffer\n",
             "pkg/b.py": "treffer\n", "pkg/a.py": "treffer\n", "pkg/notes.txt": "treffer\n"}
    box = plain_box(tmp_path, files)
    assert suche(box, "treffer")[0].split("\n") == [
        "./pkg/a.py:1:treffer", "./pkg/b.py:1:treffer",
        "./CHANGES.md:1:treffer", "./NEWS.md:1:treffer", "./NEWS.md:2:treffer", "./docs/api.rst:1:treffer",
        "./pkg/notes.txt:1:treffer"]
    plain_box(tmp_path, {f"pkg/m{i:02}.py": "treffer\n" for i in range(SEARCH_MAX_HITS)})
    lines = suche(box, "treffer")[0].split("\n")
    assert lines[:3] == ["./pkg/a.py:1:treffer", "./pkg/b.py:1:treffer", "./pkg/m00.py:1:treffer"]
    assert lines[SEARCH_MAX_HITS - 1] == f"./pkg/m{SEARCH_MAX_HITS - 3:02}.py:1:treffer"
    assert lines[SEARCH_MAX_HITS:] == ["… und 7 weitere Treffer; genauer suchen."]  # 2 + 20 .py hits + 5 others

@needs_rg
def test_suche_sees_tracked_files_that_an_ignore_file_matches_but_no_hidden_ones(tmp_path):
    # Ruling 60: graph, maps and springe see such files; .gitignore, .ignore and git's excludes must not hide them.
    files = {".gitignore": "build/\nenv/\n", ".ignore": "vendor/\n", "pkg/build/flags.py": "NEEDLE = 1\n",
             "pkg/env/vars.py": "NEEDLE = 2\n", "vendor/lib.py": "NEEDLE = 3\n", ".hidden/secret.py": "NEEDLE = 4\n"}
    box = plain_box(tmp_path, files)
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    (tmp_path / ".git" / "info").mkdir(exist_ok=True)
    (tmp_path / ".git" / "info" / "exclude").write_text("pkg/\n")
    subprocess.run(["git", "add", "-f", "pkg", "vendor"], cwd=tmp_path, check=True)
    assert suche(box, "NEEDLE") == ("./pkg/build/flags.py:1:NEEDLE = 1\n./pkg/env/vars.py:1:NEEDLE = 2\n"
                                    "./vendor/lib.py:1:NEEDLE = 3", False)

def test_suche_reports_ripgrep_killed_by_a_signal_as_an_error(tmp_path, monkeypatch):
    # An exit code other than 0 (hits) or 1 (none) is a failure, also a negative one without output.
    box = plain_box(tmp_path / "repo", {"m.py": "x = 1\n"})
    fake_rg = tmp_path / "bin" / "rg"
    fake_rg.parent.mkdir()
    fake_rg.write_text("#!/bin/sh\nkill -9 $$\n")
    fake_rg.chmod(0o755)
    monkeypatch.setenv("PATH", str(fake_rg.parent))
    assert suche(box, "x") == ("Fehler: ripgrep endete mit Code -9", False)

@needs_rg
def test_suche_ignores_the_ripgrep_config_of_the_user(tmp_path, monkeypatch):
    (tmp_path / "rgconfig").write_text("--max-count=1\n")
    monkeypatch.setenv("RIPGREP_CONFIG_PATH", str(tmp_path / "rgconfig"))
    box = plain_box(tmp_path / "repo", {"m.py": "treffer 1\ntreffer 2\n"})
    assert suche(box, "treffer") == ("./m.py:1:treffer 1\n./m.py:2:treffer 2", False)

def test_suche_passes_the_first_line_of_an_error_of_ripgrep_on(tmp_path, monkeypatch):
    box = plain_box(tmp_path / "repo", {"m.py": "x = 1\n"})
    fake_rg = tmp_path / "bin" / "rg"
    fake_rg.parent.mkdir()
    fake_rg.write_text("#!/bin/sh\nprintf 'rg: kaputt\\nhint: mehr dazu\\n' >&2\nexit 2\n")
    fake_rg.chmod(0o755)
    monkeypatch.setenv("PATH", str(fake_rg.parent))
    assert suche(box, "x") == ("Fehler: rg: kaputt", False)

@needs_rg
def test_suche_finds_a_text_over_several_lines_word_for_word(tmp_path):
    # Ruling 78: a line break belongs to the literal text, as the schema promises; ripgrep needs --multiline for it.
    box = plain_box(tmp_path, {"m.py": "def f(a,\n      b):\n    pass\n", "n.py": "a.b\naxb\n"})
    assert suche(box, "f(a,\n      b)") == ("./m.py:1:def f(a,\n./m.py:2:      b):", False)
    assert suche(box, "f(a,\nb)") == ("Keine Treffer.", False)
    assert suche(box, "a.b") == ("./n.py:1:a.b", False)  # still no regex

def test_suche_reports_a_timeout_and_a_missing_ripgrep(tmp_path, monkeypatch):
    box = plain_box(tmp_path / "repo", {"m.py": "x = 1\n"})
    fake_rg = tmp_path / "bin" / "rg"
    fake_rg.parent.mkdir()
    fake_rg.write_text("#!/bin/sh\nexec /bin/sleep 10\n")
    fake_rg.chmod(0o755)
    monkeypatch.setenv("PATH", str(fake_rg.parent))
    monkeypatch.setattr(tools, "_SEARCH_TIMEOUT", 0.2)
    started = time.monotonic()
    assert suche(box, "x") == ("Fehler: Suche nach 0.2 s abgebrochen", False)
    assert time.monotonic() - started < 5
    fake_rg.unlink()
    assert suche(box, "x") == ("Fehler: ripgrep (rg) ist nicht installiert", False)

@pytest.mark.parametrize("symbol", ["shop/service.py::OrderService.place", "place", "OrderService.place",
                                    "service.OrderService.place", "shop.service.OrderService.place"])
def test_springe_takes_ids_names_and_dotted_names(symbol):
    assert springe(make_box(False), symbol) == ("\n".join([
        "Treffer: shop/service.py::OrderService.place", "shop/service.py:5-7",
        "5:     def place(self, items, code=None):", "6:         total = compute_total(items, code)",
        "7:         return save_order(items, total)"]), False)

def test_springe_takes_the_dotted_name_of_a_function_in_a_package_init(tmp_path):
    box = plain_box(tmp_path, {"paket/__init__.py": "def hilfe():\n    pass\n"})
    assert springe(box, "paket.hilfe")[0].split("\n")[0] == "Treffer: paket/__init__.py::hilfe"

def test_springe_visits_the_first_hit():
    out, _ = springe(make_box(), "save_order")
    assert out.splitlines()[-1] == "Du bist hier: S3 OrderService.place [shop/service.py] · zuvor: –"

def test_springe_names_five_hits_and_shows_at_most_station_max_code_lines(tmp_path):
    body = "".join(f"    x = {i}\n" for i in range(STATION_MAX_CODE_LINES + 5))
    out, _ = springe(plain_box(tmp_path, {f"k{i}.py": f"def run():\n{body}" for i in range(7)}), "run")
    lines = out.split("\n")
    assert lines[:2] == ["Treffer: k0.py::run, k1.py::run, k2.py::run, k3.py::run, k4.py::run (und 2 weitere)",
                         f"k0.py:1-{STATION_MAX_CODE_LINES + 6}"]
    assert (len(lines), lines[-1]) == (2 + STATION_MAX_CODE_LINES,
                                       f"{STATION_MAX_CODE_LINES}:     x = {STATION_MAX_CODE_LINES - 2}")

def test_springe_lists_other_definitions_in_the_repo_with_jedi():
    box = make_box(False)
    assert springe(box, "OrderService") == (
        "Fundstellen von OrderService:\nshop/service.py:4 class OrderService", False)
    assert springe(box, "json") == ("Keine Definition gefunden: json", False)  # standard library: not in the repo
    assert springe(box, "gibt_es_nicht") == ("Keine Definition gefunden: gibt_es_nicht", False)

def test_a_new_toolbox_empties_the_caches_of_jedi_and_parso(monkeypatch):
    # Ruling 35: what springe's Jedi search finds in a task must not depend on what earlier tasks parsed.
    assert springe(make_box(False), "OrderService")[0].startswith("Fundstellen")  # a class: Jedi searches
    assert parso.cache.parser_cache  # the search parsed modules of the fixture repo
    monkeypatch.setitem(jedi.cache._time_caches, "test", {"key": (float("inf"), "value")})
    make_box(False)
    assert parso.cache.parser_cache == {} and jedi.cache._time_caches["test"] == {}

def test_springe_finds_dotted_class_names_also_from_a_relative_repo_root(monkeypatch):
    monkeypatch.chdir(FIX.parent)
    box = Toolbox(Path("minirepo"), build_graph(Path("minirepo")), None, None)
    assert springe(box, "shop.service.OrderService") == (
        "Fundstellen von shop.service.OrderService:\nshop/service.py:4 class OrderService", False)

JEDI_IN_REPO = SimpleNamespace(module_path=FIX / "shop" / "service.py", line=4, type="class", name="OrderService")
JEDI_OUT_OF_REPO = SimpleNamespace(module_path=Path(json.__file__), line=1, type="module", name="json")

def failing_jedi_project(finds, error):
    """Stand-in for jedi.Project whose search yields finds and then raises error."""
    class Project:
        def __init__(self, path):
            pass

        def search(self, string):
            yield from finds
            raise error
    return Project

def test_springe_sorts_the_finds_of_jedi_before_it_cuts_them(monkeypatch):
    # harness-11: Jedi walks the file system unsorted, and the order must not differ across hosts.
    def find(path, line):
        return SimpleNamespace(module_path=FIX / "shop" / path, line=line, type="function", name="f")
    finds = [find("service.py", 4), find("pricing.py", 12), find("api.py", 9), find("pricing.py", 2),
             find("api.py", 9), find("repo.py", 1), JEDI_OUT_OF_REPO, find("billing.py", 3), find("api.py", 2)]
    monkeypatch.setattr(tools.jedi, "Project", lambda path: SimpleNamespace(search=lambda symbol: iter(finds)))
    assert springe(make_box(False), "f") == ("\n".join([
        "Fundstellen von f:", "shop/api.py:2 function f", "shop/api.py:9 function f", "shop/billing.py:3 function f",
        "shop/pricing.py:2 function f", "shop/pricing.py:12 function f"]), False)

def test_jedi_searches_and_the_cache_clearing_of_a_new_toolbox_take_turns(monkeypatch):
    # With run --workers > 1, a task that starts must not empty parso's cache while the Jedi search of another
    # thread parses: parso iterates over that cache. One lock serves both.
    searching, release = threading.Event(), threading.Event()

    class SlowProject:
        def __init__(self, path):
            pass

        def search(self, string):
            searching.set()
            release.wait(10)
            yield JEDI_IN_REPO

    g = build_graph(FIX)
    box = Toolbox(FIX, g, None, None)
    monkeypatch.setattr(tools.jedi, "Project", SlowProject)
    results = []
    search = threading.Thread(target=lambda: results.append(springe(box, "OrderService")))
    search.start()
    assert searching.wait(10)
    starting = threading.Thread(target=Toolbox, args=(FIX, g, None, None))
    starting.start()
    starting.join(0.2)
    waited = starting.is_alive()  # its cache clearing waits until the search is over
    release.set()
    search.join(10)
    starting.join(10)
    assert waited and results == [("Fundstellen von OrderService:\nshop/service.py:4 class OrderService", False)]

@pytest.mark.parametrize("finds", [[], [JEDI_OUT_OF_REPO]])
@pytest.mark.parametrize("error, text", [(KeyError("OrderService"), "'OrderService'"),  # as for a relative root
                                         (RuntimeError(), "RuntimeError")])
def test_springe_reports_an_error_of_jedi_without_finds_in_the_repo_as_an_error(monkeypatch, finds, error, text):
    monkeypatch.setattr(tools.jedi, "Project", failing_jedi_project(finds, error))
    assert springe(make_box(False), "OrderService") == (f"Fehler: Jedi-Suche fehlgeschlagen: {text}", False)

def test_springe_keeps_the_finds_of_jedi_before_an_error_and_names_the_error_last(monkeypatch):
    monkeypatch.setattr(tools.jedi, "Project",
                        failing_jedi_project([JEDI_IN_REPO, JEDI_OUT_OF_REPO], KeyError("OrderService")))
    assert springe(make_box(), "OrderService") == ("\n".join([
        "Fundstellen von OrderService:", "shop/service.py:4 class OrderService",
        "Fehler: Jedi-Suche fehlgeschlagen: 'OrderService'", NOWHERE]), False)

@pytest.mark.parametrize("given", ["S1", "s1", "1", 1, "◉S1", " S1 ",
                                   # Ruling 59: the labels the tools print, a station id followed by text
                                   "S1 compute_total", "◉S1 compute_total [shop/pricing.py]",
                                   "S1 shop/pricing.py::compute_total"])
def test_station_accepts_id_variants(given):
    box = make_box()
    out, final = box.call("station", json.dumps({"id": given}))
    assert out.startswith("S1 shop/pricing.py::compute_total\nshop/pricing.py:6-8\n") and not final
    assert box.map_calls == 1

@pytest.mark.parametrize("given", ["◉S9", "S9 compute_total", "S1compute_total", "compute_total S1"])
def test_unknown_station_names_the_given_id_and_is_no_map_call(given):
    box = make_box()
    out, final = box.call("station", json.dumps({"id": given}))
    assert out.splitlines()[0] == f"Fehler: unbekannte Station {given}" and not final
    assert box.map_calls == 0

def test_station_shows_its_neighbours_on_each_line_and_its_callers_and_callees():
    box = make_box()
    assert station(box, "S1") == [
        "S1 shop/pricing.py::compute_total", "shop/pricing.py:6-8", "6: def compute_total(items, code=None):",
        '7:     total = sum(item["price"] for item in items)', "8:     return apply_discount(total, code)",
        "L1: Vorgänger S3 OrderService.place, Nachfolger S4 apply_discount",
        "L2: Vorgänger S5 build_lines, Nachfolger S4 apply_discount",
        "Aufrufer: shop/billing.py::build_lines, shop/service.py::OrderService.place",
        "Aufgerufene: shop/pricing.py::apply_discount",
        "Du bist hier: S1 compute_total [shop/pricing.py] · zuvor: –"]
    assert station(box, "S2")[-4:-1] == ["L1: Vorgänger –, Nachfolger S3 OrderService.place",
                                        "Aufrufer: tests/test_api.py::test_create_order",
                                        "Aufgerufene: shop/service.py::OrderService.place"]
    assert station(box, "S4")[-5:-1] == ["L1: Vorgänger S1 compute_total, Nachfolger –",
                                        "L2: Vorgänger S1 compute_total, Nachfolger –",
                                        "Aufrufer: shop/pricing.py::compute_total", "Aufgerufene: –"]

def test_station_names_at_most_ten_callers_and_a_station_off_the_lines(tmp_path):
    source = "def ziel():\n    pass\n" + "".join(f"def c{i:02}():\n    ziel()\n" for i in range(12))
    (tmp_path / "m.py").write_text(source)
    g = build_graph(tmp_path)
    m = build_map("K3", {"m.py::ziel": 1.0}, g, words, budget=10_000)
    box = Toolbox(tmp_path, g, m, PositionTracker(g, m))
    assert station(box, "S1")[-4:-1] == [
        "Linien: –",
        "Aufrufer: m.py::c00, m.py::c01, m.py::c02, m.py::c03, m.py::c04, m.py::c05, m.py::c06, m.py::c07, "
        "m.py::c08, m.py::c09 (und 2 weitere)",
        "Aufgerufene: –"]

def test_antworte_takes_functions_as_a_string_and_reasons_are_optional():
    box = make_box()
    out = antworte(box, funktionen="shop/pricing.py::apply_discount,\n shop/api.py::create_order\n")
    assert out == ("Antwort gespeichert.", True)
    assert (box.final_answer, box.final_reasons) == (
        ["shop/pricing.py::apply_discount", "shop/api.py::create_order"], [])
    antworte(box, funktionen=["b.py::g", "a.py::f"], begruendung="Rabatt, falsch berechnet\nZweitens")
    assert (box.final_answer, box.final_reasons) == (
        ["b.py::g", "a.py::f"], ["Rabatt, falsch berechnet", "Zweitens"])

def test_antworte_without_functions_does_not_end_the_run():
    box = make_box()
    assert antworte(box, begruendung=["x"]) == ("Fehler: fehlendes Argument funktionen", False)
    assert (box.final_answer, box.final_reasons) == (None, None)

@pytest.mark.parametrize("tool, name", [("oeffne", "datei"), ("suche", "text"), ("springe", "symbol"),
                                        ("station", "id")])
def test_missing_or_blank_arguments_are_named(tool, name):
    box = make_box()
    for arguments in ("{}", "", json.dumps({name: "  "}), json.dumps({name: None})):
        assert box.call(tool, arguments) == (f"Fehler: fehlendes Argument {name}\n{NOWHERE}", False)

def test_arguments_must_be_a_json_object():
    assert make_box().call("oeffne", "[1, 2]") == (f"Fehler: Argumente sind kein gültiges JSON\n{NOWHERE}", False)

def test_any_other_exception_becomes_a_message(monkeypatch):
    box = make_box()
    monkeypatch.setattr(tools, "_read_lines", raising(ZeroDivisionError("division by zero")))
    assert oeffne(box, datei="shop/pricing.py") == (f"Fehler: division by zero\n{NOWHERE}", False)
    monkeypatch.setattr(tools, "_read_lines", raising(RuntimeError()))
    assert oeffne(box, datei="shop/pricing.py") == (f"Fehler: RuntimeError\n{NOWHERE}", False)

def test_without_map_there_is_no_station_tool_and_no_position_line():
    box = make_box(False)
    assert box.call("station", json.dumps({"id": "S1"})) == ("Fehler: unbekanntes Werkzeug station", False)
    assert oeffne(box, datei="shop/repo.py") == (
        '1: def save_order(items, total):\n2:     return {"items": items, "total": total}', False)
