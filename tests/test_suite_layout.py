"""How the test modules share code: through tests/helpers.py and the fixtures of conftest.py only (quality-9)."""

import re
from pathlib import Path

TESTS = Path(__file__).resolve().parent


def test_no_test_module_imports_from_another_test_module():
    other = re.compile(r"^\s*(?:from tests\.test_\w+ import|import tests\.test_)", re.MULTILINE)
    importers = sorted(path.name for path in TESTS.glob("test_*.py") if other.search(path.read_text(encoding="utf-8")))
    assert importers == []
