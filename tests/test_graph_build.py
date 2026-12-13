import pytest
from liniennetz.graph.build import build_graph
from tests.helpers import FIX

import jedi
from liniennetz.config import AMBIGUOUS_MAX_CANDIDATES
from liniennetz.graph.build import (CallSite, extract_calls, import_bindings, index_functions, module_imports,
                                    outside_names)
from liniennetz.graph.resolve import EdgeCheck, JediResolver, NameResolver, jedi_edge_check, jedi_precision

EXPECTED = [
    ("shop/api.py::create_order", "shop/service.py::OrderService.place"),
    ("shop/billing.py::build_lines", "shop/pricing.py::compute_total"),
    ("shop/billing.py::render_pdf", "shop/billing.py::build_lines"),
    ("shop/pricing.py::compute_total", "shop/pricing.py::apply_discount"),
    ("shop/service.py::OrderService.place", "shop/pricing.py::compute_total"),
    ("shop/service.py::OrderService.place", "shop/repo.py::save_order"),
    ("tests/test_api.py::test_create_order", "shop/api.py::create_order"),
]

def edges(g):
    return sorted((a, b) for a, bs in g.edges.items() for b in bs)

@pytest.mark.parametrize("resolver", ["name", "jedi"])
def test_build_graph_edges(resolver):
    assert edges(build_graph(FIX, resolver=resolver)) == EXPECTED

def test_ambiguous_names_link_nothing(tmp_path):
    pkg = tmp_path / "p"
    pkg.mkdir()
    classes = "".join(f"class C{i}:\n    def run(self):\n        pass\n\n" for i in range(6))
    (pkg / "many.py").write_text(classes + "def main(x):\n    x.run()\n")
    assert build_graph(tmp_path).callees("p/many.py::main") == set()

def test_build_is_deterministic():
    assert build_graph(FIX).to_json() == build_graph(FIX).to_json()

# Beyond the plan's tests: call-site fields, the resolver rules one by one, the ambiguity limit
# (Review Focus 5), relative imports and the src layout (controller ruling), Jedi details,
# jedi_precision.

def write(root, files):
    for rel, content in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")

CALLS = '''\
import os

class Box:
    def size(self):
        return self.measure(os.getcwd())

    @property
    def area(self):
        return width()

    @area.setter
    def area(self, value):
        store(value)

@register(make())
def outer(cb=default()):
    def inner():
        return helper()
    label = "äöü"; first = label.strip()
    second = (cb
        .run())
    return inner(), [x() for x in cb], (lambda: late())()

def quiet():
    return 1
'''

def test_extract_calls_reads_names_receivers_and_character_columns(tmp_path):
    write(tmp_path, {"m.py": CALLS})
    nodes, _ = index_functions(tmp_path)
    # Decorators and default values run outside the body; the property setter shares the getter's node;
    # a lambda called directly has no name; columns count characters, not UTF-8 bytes ("äöü").
    assert extract_calls(tmp_path, nodes) == {
        "m.py::Box.size": [CallSite("measure", 5, 20, "self", True), CallSite("getcwd", 5, 31, "os", True)],
        "m.py::Box.area": [CallSite("width", 9, 15, None, False), CallSite("store", 13, 8, None, False)],
        "m.py::outer": [
            CallSite("helper", 18, 15, None, False), CallSite("strip", 19, 33, "label", True),
            CallSite("run", 21, 9, "cb", True), CallSite("inner", 22, 11, None, False),
            CallSite("x", 22, 21, None, False), CallSite("late", 22, 48, None, False),
        ],
        "m.py::quiet": [],
    }
    only_size = {"m.py::Box.size": nodes["m.py::Box.size"]}
    assert list(extract_calls(tmp_path, only_size)) == ["m.py::Box.size"]

def test_a_utf8_bom_does_not_shift_call_columns(tmp_path):
    write(tmp_path, {"bom.py": "\ufeffdef f(): return g()\n\ndef g():\n    pass\n"})
    nodes, _ = index_functions(tmp_path)
    assert extract_calls(tmp_path, nodes)["bom.py::f"] == [CallSite("g", 1, 16, None, False)]
    assert edges(build_graph(tmp_path, resolver="jedi")) == [("bom.py::f", "bom.py::g")]

RULES = {
    "pkg/a.py": (
        "from pkg import b\n"
        "\n"
        "class A:\n"
        "    def run(self):\n"
        "        self.step()\n"   # own class, although a.py and b.py define step too
        "        self.save()\n"   # A has no save: the imported b.py wins over c.py
        "        fixture()\n"     # only tests call test functions
        "        unique()\n"      # neither in a.py nor imported: all candidates
        "        helper()\n"      # a.py wins over the imported b.py
        "\n"
        "    def step(self):\n"
        "        pass\n"
        "\n"
        "def step():\n"
        "    pass\n"
        "\n"
        "def helper():\n"
        "    pass\n"
    ),
    "pkg/b.py": (
        "class B:\n"
        "    def step(self):\n"
        "        pass\n"
        "\n"
        "    def save(self):\n"
        "        pass\n"
        "\n"
        "def helper():\n"
        "    pass\n"
    ),
    "pkg/c.py": "def save():\n    pass\n\ndef unique():\n    pass\n",
    "tests/conftest.py": "def fixture():\n    pass\n",
    "tests/test_a.py": "def test_run():\n    fixture()\n    unique()\n",
}

def test_name_resolver_rules(tmp_path):
    write(tmp_path, RULES)
    assert edges(build_graph(tmp_path)) == [
        ("pkg/a.py::A.run", "pkg/a.py::A.step"),
        ("pkg/a.py::A.run", "pkg/a.py::helper"),
        ("pkg/a.py::A.run", "pkg/b.py::B.save"),
        ("pkg/a.py::A.run", "pkg/c.py::unique"),
        ("tests/test_a.py::test_run", "pkg/c.py::unique"),
        ("tests/test_a.py::test_run", "tests/conftest.py::fixture"),
    ]

PLAIN_NAMES = {
    "pkg/a.py": (
        "from pkg import b\n"
        "\n"
        "class StringMethods:\n"
        "    def len(self):\n"
        "        pass\n"
        "\n"
        "    def helper(self):\n"
        "        pass\n"
        "\n"
        "def count(x):\n"
        "    return len(x)\n"       # the builtin: no module-level function len, so no edge
        "\n"
        "def measure(s):\n"
        "    return s.len()\n"      # an attribute call keeps plan rule 1
        "\n"
        "def use():\n"
        "    return helper()\n"     # the method in this file is no candidate: the imported b.py wins
    ),
    "pkg/b.py": "def helper():\n    pass\n",
}

def test_a_plain_name_call_links_only_module_level_functions(tmp_path):
    # Ruling 21: a bare name in a function body never resolves to class scope.
    write(tmp_path, PLAIN_NAMES)
    assert edges(build_graph(tmp_path)) == [
        ("pkg/a.py::measure", "pkg/a.py::StringMethods.len"),
        ("pkg/a.py::use", "pkg/b.py::helper"),
    ]

BUILTIN_NAMES = {
    "pkg/__init__.py": "",
    "pkg/grammar.py": (
        "def range(start, stop):\n"
        "    return [start, stop]\n"
        "\n"
        "def max(a, b):\n"
        "    return a\n"
        "\n"
        "def upto(n):\n"
        "    return n\n"
        "\n"
        "def use():\n"
        "    return range(0, 3)\n"           # this file's own range
    ),
    "pkg/plain.py": "def count():\n    return range(3)\n",  # neither defines nor imports range: the builtin
    "pkg/modules.py": (
        "import pkg.grammar\n"
        "from pkg import grammar\n"
        "\n"
        "def count():\n"
        "    return range(3), max(1, 2)\n"   # the module is imported, the names are not bound: builtins
    ),
    "pkg/binds.py": (
        "from pkg.grammar import max\n"
        "from .grammar import upto as range\n"
        "\n"
        "def pick(a, b):\n"
        "    return max(a, b), range(3)\n"   # bound by the from-imports: grammar's max and upto
    ),
    "pkg/alias.py": (
        "from pkg.grammar import range as rng\n"
        "\n"
        "def count():\n"
        "    return range(3)\n"              # the import binds rng, so range is still the builtin
    ),
}

def test_a_builtin_name_links_only_a_function_of_its_file_or_one_bound_by_a_from_import(tmp_path):
    # Ruling 37: Python looks a plain name up in the module's globals before the builtins, so range(3) calls another
    # file's range only if a from-import binds the name; neither the imported-file nor the global fallback applies.
    write(tmp_path, BUILTIN_NAMES)
    assert edges(build_graph(tmp_path)) == [
        ("pkg/binds.py::pick", "pkg/grammar.py::max"),
        ("pkg/binds.py::pick", "pkg/grammar.py::upto"),
        ("pkg/grammar.py::use", "pkg/grammar.py::range"),
    ]

def test_import_bindings_name_the_functions_a_from_import_may_bind(tmp_path):
    write(tmp_path, BUILTIN_NAMES | {"pkg/star.py": (
        "import pkg.grammar as g\n"
        "from os import path\n"
        "from pkg.grammar import *\n"
        "from . import grammar\n"
        "\n"
        "def later():\n"
        "    from pkg.grammar import range as span\n"
    )})
    assert import_bindings(tmp_path, "pkg/binds.py") == {"max": {"pkg/grammar.py::max"},
                                                         "range": {"pkg/grammar.py::upto"}}
    assert import_bindings(tmp_path, "pkg/alias.py") == {"rng": {"pkg/grammar.py::range"}}
    # import binds modules, star imports and imports from outside the repo bind nothing here; a from-import of a
    # submodule binds a candidate that is no node; imports inside functions count, as in module_imports.
    assert import_bindings(tmp_path, "pkg/star.py") == {"grammar": {"pkg/__init__.py::grammar"},
                                                        "span": {"pkg/grammar.py::range"}}

def classes_with_run(names):
    return "".join(f"class {name}:\n    def run(self):\n        pass\n\n" for name in names)

def test_name_resolver_ignores_node_order(tmp_path):
    write(tmp_path, RULES | {"pkg/d.py": classes_with_run(["A", "B"]) + "def main(x):\n    x.run()\n"})
    nodes, _ = index_functions(tmp_path)
    paths = {n.path for n in nodes.values()}
    imports = {path: module_imports(tmp_path, path) for path in paths}
    bindings = {path: import_bindings(tmp_path, path) for path in paths}
    calls = extract_calls(tmp_path, nodes)
    forward = NameResolver(nodes, imports, bindings)
    backward = NameResolver(dict(reversed(nodes.items())), imports, bindings)
    for caller, sites in calls.items():
        for site in sites:
            assert forward.resolve(nodes[caller], site) == backward.resolve(nodes[caller], site)
    assert forward.resolve(nodes["pkg/d.py::main"], calls["pkg/d.py::main"][0]) == {
        "pkg/d.py::A.run", "pkg/d.py::B.run"}

def test_ambiguity_limit_counts_the_candidates_left_after_narrowing(tmp_path):
    limit = AMBIGUOUS_MAX_CANDIDATES
    main = "def main(x):\n    x.run()\n"
    write(tmp_path, {
        "limit.py": classes_with_run(f"L{i}" for i in range(limit)) + main,
        "two.py": classes_with_run(["A", "B"]) + main,
        "none.py": main,
        "other.py": classes_with_run(f"O{i}" for i in range(limit + 1)),
    })
    g = build_graph(tmp_path)
    assert g.callees("limit.py::main") == {f"limit.py::L{i}.run" for i in range(limit)}
    assert g.callees("two.py::main") == {"two.py::A.run", "two.py::B.run"}
    assert g.callees("none.py::main") == set()

SRC_LAYOUT = {
    "src/app/__init__.py": "",
    "src/app/core.py": "def helper():\n    pass\n",
    "src/app/sub/__init__.py": "",
    "src/app/sub/util.py": "def helper():\n    pass\n",
    "src/app/sub/parent.py": "from ..core import helper\n\ndef a():\n    return helper()\n",
    "src/app/sub/sibling.py": "from . import util\n\ndef b():\n    return util.helper()\n",
    "tests/test_util.py": "from app.sub.util import helper\n\ndef test_c():\n    helper()\n",
    "tests/test_core.py": "from app import core\n\ndef test_d():\n    core.helper()\n",
}

def test_module_imports_resolve_relative_imports_submodules_and_src_layout(tmp_path):
    write(tmp_path, SRC_LAYOUT | {"src/app/sub/imports.py": (
        "import os\n"
        "import app.core\n"
        "import app.sub.util as u\n"
        "from app import missing, sub\n"
        "from . import util\n"
        "from .. import core\n"
        "from ..core import helper\n"
        "from .nothing import x\n"
        "from ... import beyond\n"
        "from ..... import too_far\n"
        "\n"
        "def later():\n"
        "    from .util import helper\n"
    )})
    assert module_imports(tmp_path, "src/app/sub/parent.py") == {"src/app/core.py"}
    assert module_imports(tmp_path, "src/app/sub/sibling.py") == {
        "src/app/sub/__init__.py", "src/app/sub/util.py"}
    assert module_imports(tmp_path, "tests/test_util.py") == {"src/app/sub/util.py"}
    assert module_imports(tmp_path, "tests/test_core.py") == {"src/app/__init__.py", "src/app/core.py"}
    assert module_imports(tmp_path, "src/app/sub/imports.py") == {
        "src/app/__init__.py", "src/app/core.py", "src/app/sub/__init__.py", "src/app/sub/util.py"}

@pytest.mark.parametrize("resolver", ["name", "jedi"])
def test_relative_imports_and_src_layout_pick_the_imported_helper(tmp_path, resolver):
    write(tmp_path, SRC_LAYOUT)
    assert edges(build_graph(tmp_path, resolver=resolver)) == [
        ("src/app/sub/parent.py::a", "src/app/core.py::helper"),
        ("src/app/sub/sibling.py::b", "src/app/sub/util.py::helper"),
        ("tests/test_core.py::test_d", "src/app/core.py::helper"),
        ("tests/test_util.py::test_c", "src/app/sub/util.py::helper"),
    ]

JEDI_ONLY = {
    "lib/__init__.py": "",
    "lib/core.py": "def target():\n    pass\n",
    "lib/use.py": (
        "from lib.core import target as alias\n"
        "\n"
        "def apply(func, value):\n"
        "    return func(value)\n"
        "\n"
        "def twice(value):\n"
        "    double = lambda v: v * 2\n"
        "    return double(value)\n"
        "\n"
        "def local_import():\n"
        "    from missing_module import thing\n"
        "    return thing()\n"
        "\n"
        "def outer():\n"
        "    def inner():\n"
        "        return 1\n"
        "    return inner()\n"
        "\n"
        "def aliased():\n"
        "    return alias()\n"
    ),
}

def test_jedi_links_only_function_definitions(tmp_path):
    write(tmp_path, JEDI_ONLY)
    assert edges(build_graph(tmp_path)) == []
    # Parameters and local variables are no edges; a nested function belongs to its enclosing node.
    assert edges(build_graph(tmp_path, resolver="jedi")) == [
        ("lib/use.py::aliased", "lib/core.py::target"),
        ("lib/use.py::outer", "lib/use.py::outer"),
    ]

def test_a_called_property_links_its_getter_in_both_resolvers(tmp_path):
    write(tmp_path, {"m.py": "class Box:\n    @property\n    def size(self):\n        return len\n\n"
                             "def f():\n    return Box().size('ab')\n"})
    expected = [("m.py::f", "m.py::Box.size")]
    assert edges(build_graph(tmp_path)) == edges(build_graph(tmp_path, resolver="jedi")) == expected

def test_jedi_reuses_one_script_per_file(monkeypatch):
    created = []
    script = jedi.Script
    def counting_script(*args, **kwargs):
        created.append(kwargs["path"])
        return script(*args, **kwargs)
    monkeypatch.setattr(jedi, "Script", counting_script)
    assert edges(build_graph(FIX, resolver="jedi")) == EXPECTED
    assert sorted(p.relative_to(FIX.resolve()).as_posix() for p in created) == [
        "shop/api.py", "shop/billing.py", "shop/pricing.py", "shop/service.py", "tests/test_api.py"]

def test_jedi_resolver_ignores_definitions_outside_the_repo(tmp_path):
    write(tmp_path, {"m.py": "import os\n\ndef join(*parts):\n    return os.path.join(*parts)\n"})
    nodes, _ = index_functions(tmp_path)
    caller = nodes["m.py::join"]
    [site] = extract_calls(tmp_path, nodes)[caller.id]
    assert site == CallSite("join", 4, 19, None, True)  # an attribute call whose receiver is no plain name
    assert NameResolver(nodes, {}, {}).resolve(caller, site) == {"m.py::join"}
    assert JediResolver(tmp_path, nodes).resolve(caller, site) == set()

def test_unknown_resolver_is_rejected():
    with pytest.raises(ValueError, match="Resolver"):
        build_graph(FIX, resolver="magic")

def test_jedi_precision_on_the_fixture():
    assert jedi_precision(FIX, build_graph(FIX)) == 1.0

def test_jedi_precision_counts_name_edges_that_jedi_confirms(tmp_path):
    write(tmp_path, {"m.py": classes_with_run(["A", "B"]) + "def main():\n    A().run()\n"})
    g = build_graph(tmp_path)
    assert edges(g) == [("m.py::main", "m.py::A.run"), ("m.py::main", "m.py::B.run")]
    assert jedi_precision(tmp_path, g) == 0.5
    assert jedi_edge_check(tmp_path, g) == EdgeCheck(confirmed=1, contradicted=1, unresolved=0)  # Jedi finds A.run
    singles = [jedi_precision(tmp_path, g, sample=1, seed=seed) for seed in range(8)]
    assert set(singles) == {0.0, 1.0}
    assert singles == [jedi_precision(tmp_path, g, sample=1, seed=seed) for seed in range(8)]

def test_jedi_precision_checks_only_the_call_sites_behind_the_edge(tmp_path):
    write(tmp_path, {
        "lib/__init__.py": "",
        "lib/core.py": "def target():\n    pass\n",
        "lib/use.py": "from lib.core import target as alias\n\ndef main(x):\n    x.target()\n    alias()\n",
    })
    g = build_graph(tmp_path)
    assert edges(g) == [("lib/use.py::main", "lib/core.py::target")]  # drawn from x.target() only
    assert edges(build_graph(tmp_path, resolver="jedi")) == edges(g)  # found through alias() only
    assert jedi_precision(tmp_path, g) == 0.0
    assert jedi_edge_check(tmp_path, g) == EdgeCheck(confirmed=0, contradicted=0, unresolved=1)

EDGE_CHECK = (
    "class Runner:\n"
    "    def run(self):\n"
    "        pass\n"
    "\n"
    "    def split(self):\n"
    "        pass\n"
    "\n"
    "def confirmed():\n"
    "    return Runner().run()\n"   # Jedi finds the target
    "\n"
    "def contradicted():\n"
    '    return "a b".split()\n'    # Jedi finds str.split of the builtins, not Runner.split
    "\n"
    "def unresolved(x):\n"
    "    return x.run()\n"          # Jedi finds no definition: nothing is known about x
)

def test_jedi_edge_check_tells_confirmed_contradicted_and_unresolved_edges(tmp_path):
    # Ruling 25: jedi_precision keeps the plan's value confirmed / sample; the check also counts the other two.
    write(tmp_path, {"m.py": EDGE_CHECK})
    g = build_graph(tmp_path)
    assert edges(g) == [("m.py::confirmed", "m.py::Runner.run"), ("m.py::contradicted", "m.py::Runner.split"),
                        ("m.py::unresolved", "m.py::Runner.run")]
    check = jedi_edge_check(tmp_path, g)
    assert check == EdgeCheck(confirmed=1, contradicted=1, unresolved=1) and check.sample == 3
    assert check.precision == jedi_precision(tmp_path, g) == pytest.approx(1 / 3)
    assert check.resolved_precision == 0.5  # confirmed among confirmed and contradicted

def test_jedi_precision_and_the_edge_check_draw_the_same_edges(tmp_path):
    write(tmp_path, {"m.py": EDGE_CHECK})
    g = build_graph(tmp_path)
    checks = [jedi_edge_check(tmp_path, g, sample=1, seed=seed) for seed in range(8)]
    assert [check.precision for check in checks] == [jedi_precision(tmp_path, g, sample=1, seed=seed)
                                                     for seed in range(8)]
    assert set(checks) == {EdgeCheck(1, 0, 0), EdgeCheck(0, 1, 0), EdgeCheck(0, 0, 1)}
    assert {check.resolved_precision for check in checks} == {1.0, 0.0, None}  # None: Jedi resolved no edge

def test_jedi_precision_needs_edges(tmp_path):
    write(tmp_path, {"m.py": "def f():\n    pass\n"})
    with pytest.raises(ValueError, match="Kanten"):
        jedi_precision(tmp_path, build_graph(tmp_path))

# Ruling 62: an exception that Jedi raises at one call site leaves that site unresolved and is counted, so one bad
# site no longer ends the build of a whole checkout (pandas: 2.7 % of the sites raise inside goto).

def failing_goto(monkeypatch, fails):
    """jedi.Script.goto raises at the call sites for which fails(path, line) is true, as Jedi does on pandas."""
    goto = jedi.Script.goto
    def flaky(self, line, column, **kwargs):
        if fails(self.path.name, line):
            raise AttributeError("lambda is not named.")
        return goto(self, line, column, **kwargs)
    monkeypatch.setattr(jedi.Script, "goto", flaky)

def test_a_jedi_error_at_a_call_site_leaves_it_unresolved_and_is_counted(monkeypatch):
    failing_goto(monkeypatch, lambda name, line: name == "billing.py")  # render_pdf -> build_lines -> compute_total
    g = build_graph(FIX, resolver="jedi")
    assert edges(g) == [edge for edge in EXPECTED if not edge[0].startswith("shop/billing.py")]
    billing = sum(len(sites) for nid, sites in extract_calls(FIX, g.nodes).items() if nid.startswith("shop/billing"))
    assert (g.resolver, g.jedi_errors, billing) == ("jedi", billing, 4)
    assert (build_graph(FIX).resolver, build_graph(FIX).jedi_errors) == ("name", 0)

def test_the_edge_check_counts_a_jedi_error_as_unresolved(tmp_path, monkeypatch):
    write(tmp_path, {"m.py": EDGE_CHECK})
    g = build_graph(tmp_path)
    failing_goto(monkeypatch, lambda name, line: True)
    assert jedi_edge_check(tmp_path, g) == EdgeCheck(confirmed=0, contradicted=0, unresolved=3)

# Ruling 64: the attribute-call analogue of Ruling 37. list.append and OmegaConf.create made hubs in hydra's name graph.
HUBS = {
    "conf/__init__.py": "",
    "conf/loader.py": "class Loader:\n" + "".join(f"    def {name}(self):\n        pass\n\n"
                                                for name in ("create", "merge", "append", "extend")),
    "ns/tool.py": "def load():\n    pass\n\ndef save():\n    pass\n",  # ns has no __init__.py: a namespace package
    "app/__init__.py": "",
    "app/main.py": (
        "import numpy as np\n"
        "import ns.tool as tool\n"
        "from omegaconf import OmegaConf\n"
        "from conf.loader import Loader\n"
        "try:\n"
        "    import simplejson as conf\n"
        "except ImportError:\n"
        "    import conf\n"           # bound to the repo too, not only to a module outside it
        "\n"
        "class Box(Loader):\n"
        "    def put(self, items):\n"
        "        items.append(1)\n"   # a list's append: only Box.append of this file
        "\n"
        "    def append(self, item):\n"
        "        pass\n"
        "\n"
        "def build():\n"
        "    OmegaConf.merge()\n"     # receiver bound to an import from outside the repo: no edge
        "    np.load()\n"             # the same for import numpy as np
        "    tool.save()\n"           # the repo's namespace package: plan rule 1
        "    conf.create()\n"         # bound to the repo as well: plan rule 1
    ),
    "app/use.py": (
        "from conf.loader import Loader\n"
        "\n"
        "def fill(items, cls):\n"
        "    items.append(1)\n"       # no candidate in this file: nothing, although conf/loader.py is imported
        "    cls.extend(2)\n"         # cls is no other receiver: plan rule 1
    ),
}

def test_attribute_calls_on_outside_imports_and_container_methods_link_no_hubs(tmp_path):
    write(tmp_path, HUBS)
    assert edges(build_graph(tmp_path)) == [
        ("app/main.py::Box.put", "app/main.py::Box.append"),
        ("app/main.py::build", "conf/loader.py::Loader.create"),
        ("app/main.py::build", "ns/tool.py::save"),
        ("app/use.py::fill", "conf/loader.py::Loader.extend"),
    ]
    assert outside_names(tmp_path, "app/main.py") == {"np", "OmegaConf"}

def test_a_jedi_error_while_reading_a_find_counts_too(tmp_path):
    # Jedi infers the type of a find lazily, so reading it can raise as goto does.
    class Broken:
        def __getattr__(self, name):
            raise KeyError("numpy/_globals.py")
    write(tmp_path, {"m.py": "def f():\n    pass\n"})
    nodes, _ = index_functions(tmp_path)
    resolver = JediResolver(tmp_path, nodes)
    assert resolver.nodes_of([Broken(), Broken()]) == set() and resolver.errors == 1
