import json
import pytest
from liniennetz.graph.build import index_functions, index_source, is_test_path
from liniennetz.graph.model import CodeGraph, FunctionNode
from tests.helpers import FIX

def test_index_finds_functions_and_methods():
    nodes, skipped = index_functions(FIX)
    assert sorted(nodes) == [
        "shop/api.py::create_order",
        "shop/billing.py::build_lines",
        "shop/billing.py::render_pdf",
        "shop/pricing.py::apply_discount",
        "shop/pricing.py::compute_total",
        "shop/repo.py::save_order",
        "shop/service.py::OrderService.place",
        "tests/test_api.py::test_create_order",
    ]
    assert skipped == ["shop/broken.py"]

def test_node_fields():
    nodes, _ = index_functions(FIX)
    n = nodes["shop/pricing.py::compute_total"]
    assert (n.path, n.qualname, n.start_line, n.end_line, n.is_test) == (
        "shop/pricing.py", "compute_total", 6, 8, False)
    assert nodes["tests/test_api.py::test_create_order"].is_test

def test_graph_lookup_and_json_roundtrip():
    nodes, skipped = index_functions(FIX)
    g = CodeGraph(nodes=nodes,
                  edges={"shop/api.py::create_order": {"shop/service.py::OrderService.place"}},
                  skipped_files=skipped)
    g2 = CodeGraph.from_json(json.loads(json.dumps(g.to_json())))
    assert (g2.nodes, g2.edges, g2.skipped_files) == (g.nodes, g.edges, g.skipped_files)
    assert g.node_at("shop/pricing.py", 7).id == "shop/pricing.py::compute_total"
    assert g.node_at("shop/pricing.py", 5) is None
    assert g.by_name("place") == ["shop/service.py::OrderService.place"]
    assert g.callers("shop/service.py::OrderService.place") == {"shop/api.py::create_order"}

# Beyond the plan's tests: walk and test-path rules, files that do not parse (Review Focus 4),
# nesting, lookups, JSON order, defs inside if/try blocks, redefinitions, BOM, missing root.

def write(root, files):
    for rel, content in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content if isinstance(content, bytes) else content.encode("utf-8"))

def test_walk_skips_hidden_and_tool_folders_below_the_root(tmp_path):
    root = tmp_path / ".cache" / "build" / "tests" / "repo"  # folders above the root do not count
    body = "def f():\n    pass\n"
    write(root, {
        "pkg/mod.py": body, "pkg/notes.txt": body, ".git/hooks/hook.py": body, "pkg/.hidden/a.py": body,
        "venv/lib/a.py": body, "env/a.py": body, "build/lib/a.py": body, "dist/a.py": body,
        "web/node_modules/a.py": body, "lib/site-packages/a.py": body, "pkg/__pycache__/a.py": body,
    })
    nodes, skipped = index_functions(root)
    assert list(nodes) == ["pkg/mod.py::f"] and skipped == []
    assert not nodes["pkg/mod.py::f"].is_test

def test_venv_env_build_and_dist_are_skipped_only_at_the_root(tmp_path):
    # Ruling 20: deeper down they are packages, e.g. conan/tools/env and conans/client/build in conan.
    body = "def f():\n    pass\n"
    write(tmp_path, {
        "conan/tools/env/__init__.py": body, "conan/tools/env/environment.py": body,
        "conan/tools/build/flags.py": body, "conans/client/build/cmake.py": body,
        "pkg/venv/a.py": body, "pkg/dist/a.py": body,
        "venv/a.py": body, "env/a.py": body, "build/a.py": body, "dist/a.py": body,
        "conan/tools/node_modules/a.py": body, "conan/lib/site-packages/a.py": body,
        "conan/tools/env/__pycache__/a.py": body, "conan/tools/.hidden/a.py": body,
    })
    nodes, skipped = index_functions(tmp_path)
    assert sorted(nodes) == [
        "conan/tools/build/flags.py::f", "conan/tools/env/__init__.py::f", "conan/tools/env/environment.py::f",
        "conans/client/build/cmake.py::f", "pkg/dist/a.py::f", "pkg/venv/a.py::f"]
    assert skipped == []

def test_is_test_path():
    for path in ("tests/a.py", "pkg/test/a.py", "pkg/tests/sub/a.py", "pkg/test_a.py", "pkg/a_test.py",
                 "conftest.py", "pkg/conftest.py"):
        assert is_test_path(path), path
    for path in ("pkg/a.py", "pkg/testing/a.py", "mytests/a.py", "pkg/latest.py", "pkg/a_tests.py",
                 "pkg/contest.py"):
        assert not is_test_path(path), path

def test_files_that_do_not_parse_are_skipped_and_listed(tmp_path):
    write(tmp_path, {
        "ok.py": "def f():\n    pass\n",
        "py2.py": "def g():\n    print 'x'\n",
        "latin1.py": "def h():\n    return 'Grüße'\n".encode("latin-1"),
        "nul.py": b"def i():\n    pass\n\0",
    })
    nodes, skipped = index_functions(tmp_path)
    assert list(nodes) == ["ok.py::f"]
    assert skipped == ["latin1.py", "nul.py", "py2.py"]

NESTED = '''\
import functools

@functools.lru_cache()
@staticmethod
def cached():
    def helper():
        pass
    class Local:
        def hidden(self):
            pass
    return helper

class Outer:
    class Inner:
        async def run(self):
            pass
'''

def test_decorators_nested_classes_and_nested_functions():
    nodes = index_source("pkg/m.py", NESTED)
    assert nodes == {
        "pkg/m.py::cached": FunctionNode("pkg/m.py::cached", "pkg/m.py", "cached", 3, 11, False),
        "pkg/m.py::Outer.Inner.run": FunctionNode(
            "pkg/m.py::Outer.Inner.run", "pkg/m.py", "Outer.Inner.run", 15, 16, False),
    }

def test_lookups():
    nodes = index_source("m.py", "class A:\n    def run(self):\n        pass\n\n"
                                 "class B:\n    def run(self):\n        pass\n\n"
                                 "def run():\n    pass\n\n"
                                 "def main():\n    pass\n")
    nodes |= index_source("tests/test_m.py", "def test_main():\n    pass\n")
    g = CodeGraph(nodes, {"m.py::main": {"m.py::A.run", "m.py::run"}, "m.py::B.run": {"m.py::run"}})
    assert g.by_name("run") == ["m.py::A.run", "m.py::B.run", "m.py::run"]
    assert g.by_name("A.run") == ["m.py::A.run"]
    assert g.by_name("un") == g.by_name("missing") == []
    assert g.callees("m.py::main") == {"m.py::A.run", "m.py::run"}
    assert g.callers("m.py::run") == {"m.py::main", "m.py::B.run"}
    assert g.callees("m.py::run") == g.callers("m.py::main") == g.callers("unknown") == set()
    g.callers("m.py::run").clear()  # results are copies, the graph stays intact
    assert g.callers("m.py::run") == {"m.py::main", "m.py::B.run"}
    assert g.non_test_ids() == ["m.py::A.run", "m.py::B.run", "m.py::main", "m.py::run"]
    assert g.node_at("m.py", 6).id == "m.py::B.run"
    assert g.node_at("m.py", 4) is g.node_at("other.py", 6) is None

def test_non_test_neighbours_leave_out_test_functions():
    # Ruling 22: the route search and the coverage ball step only between non-test functions.
    nodes = index_source("m.py", "def a():\n    b()\n\ndef b():\n    pass\n\ndef c():\n    pass\n")
    nodes |= index_source("tests/test_m.py", "def test_a():\n    a()\n    c()\n")
    g = CodeGraph(nodes, {"m.py::a": {"m.py::b"}, "tests/test_m.py::test_a": {"m.py::a", "m.py::c"}})
    assert g.non_test_neighbours("m.py::a") == {"m.py::b"}
    assert g.non_test_neighbours("m.py::b") == set()
    assert g.non_test_neighbours("m.py::b", undirected=True) == {"m.py::a"}
    assert g.non_test_neighbours("m.py::a", undirected=True) == {"m.py::b"}  # without its caller test_a
    assert g.non_test_neighbours("m.py::c", undirected=True) == set()
    # A test function has no neighbours, so a search never leaves one either.
    assert g.non_test_neighbours("tests/test_m.py::test_a", undirected=True) == set()
    assert g.non_test_neighbours("unknown", undirected=True) == set()

def test_to_json_sorts_nodes_and_edge_lists():
    nodes, skipped = index_functions(FIX)
    test_id = "tests/test_api.py::test_create_order"
    edges = {test_id: set(nodes) - {test_id},
             "shop/api.py::create_order": {"shop/service.py::OrderService.place"}}
    forward = CodeGraph(nodes, edges, skipped).to_json()
    backward = CodeGraph(dict(reversed(nodes.items())), dict(reversed(edges.items())), skipped).to_json()
    assert json.dumps(forward) == json.dumps(backward)
    assert [n["id"] for n in forward["nodes"]] == sorted(nodes)
    assert list(forward["edges"]) == sorted(edges)
    assert forward["edges"][test_id] == sorted(set(nodes) - {test_id})

COMPOUND = '''\
import sys

if sys.version_info >= (3, 8):
    def modern():
        pass
else:
    def legacy():
        pass

try:
    from fast import speedup
except ImportError:
    def speedup():
        pass

class Box:
    if sys.platform == "win32":
        def path(self):
            pass

    for _name in ("a", "b"):
        def looped(self):
            pass

match sys.platform:
    case "linux":
        def linux_only():
            pass
'''

def test_definitions_inside_compound_statements_keep_their_scope():
    assert list(index_source("c.py", COMPOUND)) == [
        "c.py::modern", "c.py::legacy", "c.py::speedup", "c.py::Box.path", "c.py::Box.looped",
        "c.py::linux_only"]

REDEFINED = '''\
from typing import overload

class Box:
    @property
    def size(self):
        return self._size

    def other(self):
        pass

    @size.setter
    def size(self, value):
        self._size = value

@overload
def parse(x: int) -> int: ...
@overload
def parse(x: str) -> str: ...
def parse(x):
    return x
'''

def test_redefinitions_share_one_node_spanning_all_of_them():
    nodes = index_source("r.py", REDEFINED)
    assert {i: (n.start_line, n.end_line) for i, n in nodes.items()} == {
        "r.py::Box.size": (4, 13), "r.py::Box.other": (8, 9), "r.py::parse": (15, 20)}
    g = CodeGraph(nodes, {})
    assert g.node_at("r.py", 9).id == "r.py::Box.other"  # the innermost node wins
    assert g.node_at("r.py", 13).id == "r.py::Box.size"
    assert g.node_at("r.py", 19).id == "r.py::parse"

def test_utf8_bom_is_no_parse_error(tmp_path):
    write(tmp_path, {"bom.py": "\ufeffdef f():\n    pass\n"})
    assert index_functions(tmp_path) == (
        {"bom.py::f": FunctionNode("bom.py::f", "bom.py", "f", 1, 2, False)}, [])

def test_code_nested_too_deeply_for_ast_is_skipped(tmp_path):
    deep = "x = " + "1 + " * 100_000 + "1\n"
    write(tmp_path, {"deep.py": deep, "ok.py": "def f():\n    pass\n"})
    assert index_functions(tmp_path) == (
        {"ok.py::f": FunctionNode("ok.py::f", "ok.py", "f", 1, 2, False)}, ["deep.py"])
    with pytest.raises(SyntaxError):
        index_source("deep.py", deep)

def test_missing_repo_root_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        index_functions(tmp_path / "missing")

def test_a_file_that_cannot_be_read_is_skipped_and_symlinked_files_are_left_out(tmp_path):
    # Ruling 62: an OSError while reading one file skips that file instead of ending the build; a symlinked *.py file,
    # a broken one included, is no file of the repo's own.
    write(tmp_path, {"ok.py": "def f():\n    pass\n", "locked.py": "def g():\n    pass\n"})
    (tmp_path / "locked.py").chmod(0)
    (tmp_path / "alias.py").symlink_to(tmp_path / "ok.py")
    (tmp_path / "broken.py").symlink_to(tmp_path / "nirgends.py")
    try:
        nodes, skipped = index_functions(tmp_path)
    finally:
        (tmp_path / "locked.py").chmod(0o644)
    assert (list(nodes), skipped) == (["ok.py::f"], ["locked.py"])

def test_the_json_of_a_graph_names_its_resolver_first():
    # Ruling 65: every graph file records its resolver, first, so that it can be read without parsing the graph.
    g = CodeGraph({}, {}, [], resolver="jedi", jedi_errors=3)
    assert list(g.to_json())[:2] == ["resolver", "jedi_errors"]
    again = CodeGraph.from_json(json.loads(json.dumps(g.to_json())))
    assert (again.resolver, again.jedi_errors) == ("jedi", 3)
    old = {key: value for key, value in g.to_json().items() if key not in ("resolver", "jedi_errors")}
    assert (CodeGraph.from_json(old).resolver, CodeGraph.from_json(old).jedi_errors) == (None, 0)
