from pathlib import Path

FIXDIR = Path(__file__).parent / "fixtures"
FIX = FIXDIR / "minirepo"

def words(text: str) -> int:
    return len(text.split())

def graph_of(root, files):
    """Straßennetz of a repo written below root from files, {relative path: source}."""
    from liniennetz.graph.build import build_graph
    for rel, content in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    return build_graph(root)

# export and parse share no production call path; only the test function calls both.
ROUNDTRIP = {
    "pkg/api.py": "def export(data):\n    return render(data)\n\ndef render(data):\n    return str(data)\n",
    "pkg/other.py": "def parse(text):\n    return text\n",
    "tests/test_roundtrip.py": ("from pkg.api import export\nfrom pkg.other import parse\n\n"
                                "def test_roundtrip():\n    assert parse(export(1)) == '1'\n"),
}

SCORES = {
    "shop/pricing.py::compute_total": 1.0,
    "shop/api.py::create_order": 0.9,
    "shop/service.py::OrderService.place": 0.8,
    "shop/pricing.py::apply_discount": 0.6,
    "shop/billing.py::build_lines": 0.5,
    "tests/test_api.py::test_create_order": 0.95,
    "shop/repo.py::save_order": 0.0,
}

def make_box(with_map: bool = True):
    from liniennetz.graph.build import build_graph
    from liniennetz.harness.position import PositionTracker
    from liniennetz.harness.tools import Toolbox
    from liniennetz.maps.model import build_map
    g = build_graph(FIX)
    m = build_map("K4", SCORES, g, words, budget=10_000) if with_map else None
    return Toolbox(FIX, g, m, PositionTracker(g, m) if m else None)

def reply_tool(name, args, p=100, c=10):
    import json
    from liniennetz.harness.llm import LLMReply, ToolCall
    return LLMReply(None, (ToolCall("c1", name, json.dumps(args)),), p, c)

def _task():
    from liniennetz.data.tasks import Task
    return Task("t1", "o/shop", "c", (FIXDIR / "issues" / "discount.md").read_text(), "")

TASK = _task()
