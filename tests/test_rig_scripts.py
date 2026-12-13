"""The shell scripts in rig/: syntax, and the decisions of night.sh, with stand-ins for uv and curl on PATH."""

import os
import subprocess
from pathlib import Path

import pytest

from liniennetz import cli

RIG = Path(__file__).resolve().parent.parent / "rig"
SCRIPTS = sorted(RIG.glob("*.sh"))

# Stand-in for uv: logs each call; the readiness check exits with $FAKE_READY, and the n-th `liniennetz run` acts
# by the n-th word of $FAKE_RUNS: a number is its exit code, "down" a server outage as the CLI reports it, "usage"
# an argparse error, which also exits with 2.
FAKE_UV = """#!/bin/sh
echo "uv $*" >> "$FAKE_DIR/calls"
case "$*" in *liniennetz.rig.ready*) exit "${FAKE_READY:-0}" ;; esac
n=$(( $(cat "$FAKE_DIR/runs" 2>/dev/null || echo 0) + 1 ))
echo "$n" > "$FAKE_DIR/runs"
set -- $FAKE_RUNS
eval "what=\\${$n}"
case "$what" in
  down) echo "Block 1/3: K0 10"; echo "$FAKE_MARKER" >&2; echo "Engine nicht geladen" >&2; exit 2 ;;
  usage) echo "liniennetz: error: argument --split: invalid choice: 'tset'" >&2; exit 2 ;;
  *) exit "$what" ;;
esac
"""
FAKE_CURL = """#!/bin/sh
echo "curl $*" >> "$FAKE_DIR/calls"
"""


def test_there_are_the_three_scripts():
    assert [script.name for script in SCRIPTS] == ["night.sh", "record.sh", "start-strata.sh"]


@pytest.mark.parametrize("script", SCRIPTS, ids=lambda script: script.name)
def test_scripts_parse_and_are_executable(script):
    result = subprocess.run(["bash", "-n", str(script)], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert os.access(script, os.X_OK)


def night(tmp_path, *args, runs="", **env):
    """Exit code, output and the calls to uv and curl of `rig/night.sh args` with the stand-ins."""
    bin_dir, fake = tmp_path / "bin", tmp_path / "fake"
    for folder in (bin_dir, fake):
        folder.mkdir(exist_ok=True)
    for name, text in (("uv", FAKE_UV), ("curl", FAKE_CURL)):
        (bin_dir / name).write_text(text)
        (bin_dir / name).chmod(0o755)
    variables = {"PATH": f"{bin_dir}:{os.environ['PATH']}", "HOME": str(tmp_path), "RIG_DIR": str(tmp_path / "rig"),
                 "ENGINE": "llama", "CANARY": "", "RESTART_WAIT": "0", "FAKE_DIR": str(fake), "FAKE_RUNS": runs,
                 "FAKE_MARKER": cli.SERVER_DOWN, **env}
    result = subprocess.run(["bash", str(RIG / "night.sh"), *args], capture_output=True, text=True, env=variables,
                            timeout=60)
    calls = (fake / "calls").read_text().splitlines() if (fake / "calls").exists() else []
    return result.returncode, result.stdout + result.stderr, calls


READY = "uv run python -m liniennetz.rig.ready --server http://127.0.0.1:8080"
RUN = "uv run liniennetz --server http://127.0.0.1:8080 run --split dev --condition K0"


def test_night_runs_again_after_a_server_outage(tmp_path):
    code, out, calls = night(tmp_path, "--split", "dev", "--condition", "K0", runs="down 0")
    assert code == 0 and "Lauf vollständig" in out
    assert [call.split(" --record")[0] for call in calls] == [READY, RUN, READY, RUN]
    [log] = (tmp_path / "rig" / "logs").glob("run-*.log")
    assert cli.SERVER_DOWN in log.read_text()


@pytest.mark.parametrize("runs, code", [("usage", 2), ("1", 1), ("3", 3)])
def test_night_stops_on_any_other_failure(tmp_path, runs, code):
    # A refusal (1) or a usage error (2 without the marker line) would repeat all night; only an outage is retried.
    got, out, calls = night(tmp_path, "--split", "dev", "--condition", "K0", runs=runs)
    assert got == code and f"endete mit Exit-Code {code} ohne Serverausfall" in out
    assert len(calls) == 2


def test_night_stops_after_more_than_max_restarts(tmp_path):
    code, out, calls = night(tmp_path, "--split", "dev", "--condition", "K0", runs="down down 0", MAX_RESTARTS="1")
    assert code == 3 and "mehr als 1 Ausfälle" in out and len(calls) == 4


@pytest.mark.parametrize("option", ["--force", "--server=http://elsewhere:9"])
def test_night_refuses_force_and_server(tmp_path, option):
    code, out, calls = night(tmp_path, "--split", "dev", "--condition", "K0", option, runs="0")
    assert code == 64 and calls == []


def test_night_starts_nothing_while_the_server_is_not_ready(tmp_path):
    code, out, calls = night(tmp_path, "--split", "dev", "--condition", "K0", runs="0", FAKE_READY="1")
    assert code == 4 and len(calls) == 1


def test_night_reloads_strata_and_checks_with_the_start_env_and_the_canary(tmp_path):
    rig = tmp_path / "rig"
    rig.mkdir()
    (rig / "strata.pid").write_text(str(os.getpid()))  # server.py is alive: POST /load, no new start
    code, out, calls = night(tmp_path, "--split", "dev", "--condition", "K0", runs="down 0", ENGINE="strata",
                             PORT="8091", CANARY=str(rig / "canary.json"))
    assert code == 0 and "Engine geladen" in out
    ready, run, load, ready_again, run_again = calls
    assert ready.startswith(f"uv run python -m liniennetz.rig.ready --server http://127.0.0.1:8091 --record {rig}/")
    assert ready.endswith(f" --env {rig}/current-start.env --canary {rig}/canary.json")
    assert ready_again.split(" --record")[0] == ready.split(" --record")[0]
    assert run == run_again == "uv run liniennetz --server http://127.0.0.1:8091 run --split dev --condition K0"
    assert load.startswith("curl ") and "-X POST" in load and load.endswith(" http://127.0.0.1:8091/load")
