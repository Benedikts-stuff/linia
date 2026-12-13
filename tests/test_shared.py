"""Names, defaults and helpers that the CLI, the runbook checks and the report share (quality-5)."""

import re
import subprocess
import sys
from pathlib import Path

from liniennetz import config

SRC = Path(__file__).resolve().parent.parent / "src" / "liniennetz"


def test_the_splits_are_named_once_in_config():
    assert config.SPLITS == ("dev", "test", "reserve_a", "reserve_b") == tuple(config.SPLIT_SIZES)
    assert config.FROZEN_SPLITS == ("test", "reserve_a", "reserve_b")
    assert config.MAPPED_SPLITS == ("dev", "test", "reserve_a")  # prune-trees keeps their checkouts
    assert config.MAPLESS == "K0" and config.MAPLESS in config.CONDITIONS


def test_no_module_declares_its_own_splits_condition_without_map_or_table():
    copies = re.compile(r"^(_SPLITS|_FROZEN_SPLITS|_MAPPED_SPLITS|_MAPLESS\w*) = |^def _(table|percent)\(",
                        re.MULTILINE)
    found = {path.relative_to(SRC).as_posix(): copies.findall(path.read_text(encoding="utf-8"))
             for path in sorted(SRC.rglob("*.py"))}
    # eval/report.py keeps its own _percent: it takes the share of a list of flags, not of two counts.
    assert {path: names for path, names in found.items() if names} == {"eval/report.py": [("", "percent")]}


def test_the_runbook_checks_do_not_import_the_cli():
    # The module boundary points from the CLI and the checks to shared code, not from a check to the CLI.
    code = "import sys, liniennetz.rig.checks; print('liniennetz.cli' in sys.modules)"
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert result.stdout.strip() == "False"


def test_markdown_table_aligns_the_first_column_left_and_the_others_right():
    from liniennetz.shared import markdown_table
    assert markdown_table(["Karte", "Karten"], [["K1", "3"], ["K4", "2"]]) == (
        "| Karte | Karten |\n| --- | ---: |\n| K1 | 3 |\n| K4 | 2 |")


def test_percent_of_two_counts_with_one_decimal_and_a_dash_for_nothing():
    from liniennetz.shared import percent
    assert percent(1, 8) == "12.5 %" and percent(1, 8, sign=False) == "12.5" and percent(3, 0) == "–"
