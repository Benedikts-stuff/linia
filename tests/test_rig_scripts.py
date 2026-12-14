"""The shell scripts in rig/: syntax, the decisions of night.sh with stand-ins for uv and curl on PATH, and what
record.sh records."""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from liniennetz import cli
from liniennetz.harness.log import RunLogger

RIG = Path(__file__).resolve().parent.parent / "rig"
SCRIPTS = sorted(RIG.glob("*.sh"))
RESULT = '{"kind": "result"'  # how a finished run log's result event starts; night.sh counts these (Ruling 48)

# Stand-in for uv: logs each call; the readiness check exits with $FAKE_READY, and the n-th `liniennetz run` acts
# by the n-th word of $FAKE_RUNS: a number is its exit code, "down" a server outage as the CLI reports it after
# re-reading a finished block (it prints the block line but finishes no run), "ran" an outage after one more run
# finished (its log, with a result event, lands under $FAKE_WORK/runs), "usage" an argparse error, which also exits
# with 2.
FAKE_UV = f"""#!/bin/sh
echo "uv $*" >> "$FAKE_DIR/calls"
case "$*" in *liniennetz.rig.ready*) exit "${{FAKE_READY:-0}}" ;; esac
n=$(( $(cat "$FAKE_DIR/runs" 2>/dev/null || echo 0) + 1 ))
echo "$n" > "$FAKE_DIR/runs"
set -- $FAKE_RUNS
eval "what=\\${{$n}}"
case "$what" in
  down) echo "Block 1/3: K0 10"; echo "$FAKE_MARKER" >&2; echo "Engine nicht geladen" >&2; exit 2 ;;
  ran) mkdir -p "$FAKE_WORK/runs/dev/K0"; echo '{RESULT}, "instance_id": "t'$n'"}}' > "$FAKE_WORK/runs/dev/K0/t$n.jsonl"
       echo "$FAKE_MARKER" >&2; echo "Engine nicht geladen" >&2; exit 2 ;;
  usage) echo "liniennetz: error: argument --split: invalid choice: 'tset'" >&2; exit 2 ;;
  *) exit "$what" ;;
esac
"""
FAKE_CURL = """#!/bin/sh
echo "curl $*" >> "$FAKE_DIR/calls"
"""
# Stand-in for flock: logs its call and exits with $FAKE_FLOCK (1: another night.sh holds the lock).
FAKE_FLOCK = """#!/bin/sh
echo "flock $*" >> "$FAKE_DIR/locks"
exit "${FAKE_FLOCK:-0}"
"""


def test_there_are_the_three_scripts():
    assert [script.name for script in SCRIPTS] == ["night.sh", "record.sh", "start-strata.sh"]


@pytest.mark.parametrize("script", SCRIPTS, ids=lambda script: script.name)
def test_scripts_parse_and_are_executable(script):
    result = subprocess.run(["bash", "-n", str(script)], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert os.access(script, os.X_OK)


def night(tmp_path, *args, runs="", flock=True, **env):
    """Exit code, output and the calls to uv and curl of `rig/night.sh args` with the stand-ins (flock's only with
    flock).

    night.sh runs from a copy in tmp_path/repo/rig, so the work dir it reads (data/phase0 below the repo) is the
    test's own.
    """
    bin_dir, fake, script = tmp_path / "bin", tmp_path / "fake", tmp_path / "repo" / "rig" / "night.sh"
    for folder in (bin_dir, fake, script.parent):
        folder.mkdir(parents=True, exist_ok=True)
    shutil.copy2(RIG / "night.sh", script)
    for name, text in (("uv", FAKE_UV), ("curl", FAKE_CURL), *([("flock", FAKE_FLOCK)] if flock else [])):
        (bin_dir / name).write_text(text)
        (bin_dir / name).chmod(0o755)
    variables = {"PATH": f"{bin_dir}:{os.environ['PATH']}", "HOME": str(tmp_path), "RIG_DIR": str(tmp_path / "rig"),
                 "ENGINE": "llama", "CANARY": "", "RESTART_WAIT": "0", "FAKE_DIR": str(fake), "FAKE_RUNS": runs,
                 "FAKE_MARKER": cli.SERVER_DOWN, "FAKE_WORK": "data/phase0", **env}
    result = subprocess.run(["bash", str(script), *args], capture_output=True, text=True, env=variables, timeout=60)
    calls = (fake / "calls").read_text().splitlines() if (fake / "calls").exists() else []
    return result.returncode, result.stdout + result.stderr, calls


READY = "uv run python -m liniennetz.rig.ready --server http://127.0.0.1:8080"
RUN = "uv run liniennetz --server http://127.0.0.1:8080 run --split dev --condition K0"


def test_night_runs_again_after_a_server_outage(tmp_path):
    code, out, calls = night(tmp_path, "--split", "dev", "--condition", "K0", runs="down 0")
    assert code == 0 and "Lauf vollständig" in out
    assert [call.split(" --record")[0] for call in calls] == [READY, RUN, READY, RUN]
    # Ruling 48: every readiness check is strict, the one after the restart included.
    assert [call.endswith(" --strict") for call in calls] == [True, False, True, False]
    [log] = (tmp_path / "rig" / "logs").glob("run-*.log")
    assert cli.SERVER_DOWN in log.read_text()


@pytest.mark.parametrize("runs, code", [("usage", 2), ("1", 1), ("3", 3)])
def test_night_stops_on_any_other_failure(tmp_path, runs, code):
    # A refusal (1) or a usage error (2 without the marker line) would repeat all night; only an outage is retried.
    got, out, calls = night(tmp_path, "--split", "dev", "--condition", "K0", runs=runs)
    assert got == code and f"endete mit Exit-Code {code} ohne Serverausfall" in out
    assert len(calls) == 2


def test_night_stops_after_more_than_max_restarts(tmp_path):
    # A resumed start re-reads the finished blocks and prints their lines, but no run finishes: no progress.
    code, out, calls = night(tmp_path, "--split", "dev", "--condition", "K0", runs="down down 0", MAX_RESTARTS="1")
    assert code == 3 and "mehr als 1 Ausfälle" in out and len(calls) == 4


def test_night_counts_only_the_outages_without_a_finished_run_in_between(tmp_path):
    # Ruling 48: one call of night.sh spans several nights; isolated outages with runs finished in between go on.
    code, out, calls = night(tmp_path, "--split", "dev", "--condition", "K0", runs="ran ran ran 0", MAX_RESTARTS="1")
    assert code == 0 and "Lauf vollständig" in out and len(calls) == 8
    assert out.count("Ausfall Nr. 1 seit dem letzten fertigen Lauf") == 3
    code, out, _ = night(tmp_path / "again", "--split", "dev", "--condition", "K0", runs="ran down down 0",
                         MAX_RESTARTS="1")
    assert code == 3 and "Ausfall Nr. 2 seit dem letzten fertigen Lauf" in out


@pytest.mark.parametrize("option, code", [
    (["--work", "{work}"], 0),
    (["--work={work}"], 0),
    ([], 3),  # the runs finish in another work dir than the default one that night.sh reads
])
def test_night_counts_the_finished_runs_in_the_work_dir_of_the_arguments(tmp_path, option, code):
    work = tmp_path / "elsewhere"
    given = [part.format(work=work) for part in option]
    got, _, _ = night(tmp_path, "--split", "dev", "--condition", "K0", *given, runs="ran ran 0", MAX_RESTARTS="1",
                      FAKE_WORK=str(work))
    assert got == code


def test_night_counts_the_result_events_that_the_run_logs_hold(tmp_path):
    # night.sh greps the run logs for RESULT: it must be how RunLogger writes a finished run's result event.
    log = tmp_path / "t1.jsonl"
    RunLogger(log).event("result", instance_id="t1")
    assert log.read_text().startswith(RESULT) and RunLogger.finished(log)
    assert f"'{RESULT}'" in (RIG / "night.sh").read_text()


def test_night_checks_leniently_with_strict_0_and_refuses_other_values(tmp_path):
    code, _, calls = night(tmp_path, "--split", "dev", "--condition", "K0", runs="down 0", STRICT="0")
    assert code == 0 and len(calls) == 4 and not any("--strict" in call for call in calls)
    code, out, calls = night(tmp_path / "again", "--split", "dev", "--condition", "K0", runs="0", STRICT="ja")
    assert code == 64 and "STRICT" in out and calls == []


@pytest.mark.parametrize("option", ["--force", "--forc", "--f", "--fo=1", "--server=http://elsewhere:9", "--serv",
                                    "--se=http://elsewhere:9"])
def test_night_refuses_force_and_server_also_abbreviated(tmp_path, option):
    # argparse takes any unambiguous prefix: --forc is --force, --serv is --server.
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
    assert ready.endswith(f" --env {rig}/current-start.env --canary {rig}/canary.json --strict")
    assert ready_again.split(" --record")[0] == ready.split(" --record")[0]
    assert run == run_again == "uv run liniennetz --server http://127.0.0.1:8091 run --split dev --condition K0"
    assert load.startswith("curl ") and "-X POST" in load and load.endswith(" http://127.0.0.1:8091/load")


def test_night_refuses_a_second_instance_by_its_lock(tmp_path):
    # Ruling 69: a second night.sh (tmux new instead of tmux attach) would run every task twice and mix the logs.
    code, out, calls = night(tmp_path, "--split", "dev", "--condition", "K0", runs="0")
    assert code == 0 and (tmp_path / "fake" / "locks").read_text() == "flock -n 9\n"
    assert (tmp_path / "rig" / "night.lock").exists()
    code, out, calls = night(tmp_path / "again", "--split", "dev", "--condition", "K0", runs="0", FAKE_FLOCK="1")
    assert code == 64 and f"night.sh läuft schon (Sperre {tmp_path / 'again' / 'rig' / 'night.lock'})" in out
    assert calls == []


@pytest.mark.skipif(shutil.which("flock") is not None, reason="this system has flock")
def test_night_runs_without_a_lock_where_flock_is_missing(tmp_path):
    # macOS bash 3.2 has no flock; night.sh is only used on the RIG, so it says so and goes on.
    code, out, _ = night(tmp_path, "--split", "dev", "--condition", "K0", runs="0", flock=False)
    assert code == 0 and "flock fehlt: night.sh läuft ohne Sperre gegen eine zweite Instanz" in out


def test_a_server_that_night_starts_does_not_inherit_its_lock(tmp_path):
    # server.py runs on after night.sh in the background; holding fd 9, it would keep the lock and refuse every later
    # night.sh as "läuft schon".
    script_dir = tmp_path / "repo" / "rig"
    script_dir.mkdir(parents=True)
    start = script_dir / "start-strata.sh"
    start.write_text('#!/bin/sh\nif { true >&9; } 2> /dev/null; then echo "fd 9 offen"; else echo "fd 9 zu"; fi '
                     '>> "$FAKE_DIR/calls"\n')
    start.chmod(0o755)
    code, out, calls = night(tmp_path, "--split", "dev", "--condition", "K0", runs="down 0", ENGINE="strata")
    assert code == 0 and "server.py läuft nicht mehr: starte neu" in out
    assert calls[2] == "fd 9 zu"


def record(tmp_path, strata_pid=None):
    """The record dir that `rig/record.sh` writes with a Strata build and pack in tmp_path and stand-ins for uv and
    nvidia-smi on PATH; with strata_pid, server.py is that process."""
    bin_dir, strata, rig, pack = tmp_path / "bin", tmp_path / "strata", tmp_path / "rig", tmp_path / "pack"
    for folder in (bin_dir, strata / "build", rig, pack / "tokenizer"):
        folder.mkdir(parents=True, exist_ok=True)
    for name in ("uv", "nvidia-smi"):
        (bin_dir / name).write_text("#!/bin/sh\necho \"$0 $*\"\n")
        (bin_dir / name).chmod(0o755)
    config = tmp_path / "strata-config.json"
    config.write_text(json.dumps({"args": ["--pack", str(pack)], "log": str(tmp_path / "engine.log")}))
    if strata_pid is not None:
        (rig / "strata.pid").write_text(f"{strata_pid}\n")
    env = {"PATH": f"{bin_dir}:{os.environ['PATH']}", "HOME": str(tmp_path), "STRATA_DIR": str(strata),
           "STRATA_CONFIG": str(config), "RIG_DIR": str(rig)}
    result = subprocess.run(["bash", str(RIG / "record.sh"), str(tmp_path / "record")], capture_output=True,
                            text=True, env=env, timeout=120)
    assert result.returncode == 0, result.stderr
    return tmp_path / "record"


@pytest.mark.skipif(shutil.which("nvcc") is not None, reason="nvcc liegt im PATH")
def test_record_names_the_nvcc_of_the_strata_build_when_none_is_on_path(tmp_path):
    # rig-14: the build script puts CUDA's bin folder on PATH only while it builds; CMake keeps the compiler it used.
    nvcc = tmp_path / "cuda-13.4" / "bin" / "nvcc"
    nvcc.parent.mkdir(parents=True)
    nvcc.write_text("#!/bin/sh\necho 'Cuda compilation tools, release 13.4, V13.4.48'\n")
    nvcc.chmod(0o755)
    (tmp_path / "strata" / "build").mkdir(parents=True)
    (tmp_path / "strata" / "build" / "CMakeCache.txt").write_text(f"CMAKE_CUDA_COMPILER:FILEPATH={nvcc}\n")
    out = record(tmp_path)
    assert (out / "nvcc.txt").read_text() == f"nvcc: {nvcc}\nCuda compilation tools, release 13.4, V13.4.48\n"


@pytest.mark.skipif(not Path("/proc/self/limits").exists(), reason="kein /proc (nur Linux)")
def test_record_takes_the_memlock_limit_of_the_running_server(tmp_path):
    # rig-14: the limit that counts is server.py's (inherited by the engine), not that of record.sh's own shell.
    with subprocess.Popen(["sleep", "60"]) as server:
        try:
            out = record(tmp_path, strata_pid=server.pid)
            limits = Path(f"/proc/{server.pid}/limits").read_text().splitlines()
        finally:
            server.kill()
    expected = [line for line in limits if line.startswith(("Limit", "Max locked memory"))]
    assert (out / "memlock.txt").read_text().splitlines() == expected and len(expected) == 2


def test_record_compares_the_template_without_carriage_returns(tmp_path):
    # Strata pins the HF template with CRLF, the pack writes it with LF: the same text must give the same hash.
    import hashlib
    (tmp_path / "pack" / "tokenizer").mkdir(parents=True)
    (tmp_path / "pack" / "tokenizer" / "chat_template.jinja").write_bytes(b"{{ a }}\r\n{{ b }}\r\n")
    check = (record(tmp_path) / "chat-template-check.txt").read_text()
    assert hashlib.sha256(b"{{ a }}\n{{ b }}\n").hexdigest() in check


@pytest.mark.parametrize("mib, refused", [(260, False), (5000, True)])
def test_start_strata_refuses_only_a_gpu_process_with_a_model(tmp_path, mib, refused):
    # A desktop (gnome-shell, browser) always holds a few 100 MiB; only a model-sized process blocks the start.
    bin_dir, strata = tmp_path / "bin", tmp_path / "strata"
    for folder in (bin_dir, strata / "build", strata / ".venv" / "bin"):
        folder.mkdir(parents=True)
    fakes = {bin_dir / "nvidia-smi": f"#!/bin/sh\necho '7337, /usr/bin/gnome-shell, {mib}'\n",
             bin_dir / "curl": "#!/bin/sh\nexit 7\n", strata / "build" / "strata": "",
             strata / ".venv" / "bin" / "python": "#!/bin/sh\necho server-gestartet\n"}
    for path, text in fakes.items():
        path.write_text(text)
        path.chmod(0o755)
    config = tmp_path / "strata-config.json"
    config.write_text(json.dumps({"args": [], "log": str(tmp_path / "engine.log")}))
    env = {"PATH": f"{bin_dir}:{os.environ['PATH']}", "HOME": str(tmp_path), "STRATA_DIR": str(strata),
           "STRATA_CONFIG": str(config), "RIG_DIR": str(tmp_path / "rig")}
    result = subprocess.run(["bash", str(RIG / "start-strata.sh")], capture_output=True, text=True, env=env,
                            timeout=60)
    assert (result.returncode == 1 and "Auf der GPU rechnet schon ein Prozess" in result.stderr) == refused
    assert ("server-gestartet" in result.stdout) == (not refused)
