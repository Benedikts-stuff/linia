"""Readiness check of the Qwen4 server on the RIG (docs/runbook-phase0.md), after every start and engine restart.

1. GET /health until HTTP 200 and, for Strata, "loaded": true.
2. Strata: family is qwen4 (else Strata silently renders another template), the chat template has Qwen4's markers,
   and /metrics shows the frozen engine: DFlash2, no prompt lookup, no conversation cache, all experts in VRAM and
   no control vector.
3. Strata: the start lines in the engine log (the config's "log", the engine's stderr) and in the server log
   (server.py's stdout), each from the byte offset at which server.py started. Strata also restarts its engine inside
   a request or on POST /load, and each start first writes "engine started:" to the engine log, so the expected
   start lines count from the last start and the forbidden lines from the offset.
4. Optionally a canary: a fixed request with the client of the runs (pipeline.make_client), whose answer must equal
   the reference from the pilot (--write-canary writes it). A request that fails is a failed check: an outage during
   it (ServerDown) exits with 2, an error answer such as HTTP 400 or 500 with 1.

With --record DIR, the answers of /health and /props, the engine block of /metrics and the engine's last start line
go to DIR, as an attachment for freeze --attach; with --canary too, also a copy of the canary reference (canary.json),
so that the freeze hashes it (Ruling 70).

Exit code: 0 ready, 1 a check failed (with --strict also a warning), 2 server unreachable or engine not loaded; argparse
also exits with 2 for a wrong call, an --env file that cannot be read included. The expected lines come from the
Strata source (commit a72b5ff); the runbook lists the evidence.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from liniennetz.config import REASONING_EFFORTS

OK, WARN, FAIL = "ok", "warn", "fail"

TEMPLATE_MARKERS = ("Reasoning effort is set to", "<function=")

# The engine block of /metrics as the frozen configuration leaves it (rig/strata-qwen4-liniennetz.json).
ENGINE_EXPECT: dict[str, object] = {
    "drafting": "dflash2",  # "drafting": "dflash2" in the config: no silent fallback to MTP or no drafter
    "lookup": 0,  # --suffix-draft 0: no prompt lookup, whose windows depend on timing and process history
    "conversation_cache_mib": 0,  # --conversation-cache-mib 0: no parking sized from free RAM
    "cvec": 0,  # no control vector
}

# Engine log: the engine's stderr plus the lines server.py writes there itself, first ENGINE_START at each start.
ENGINE_START = "engine started:"
ENGINE_LOG_PRESENT = (
    (ENGINE_START, "Startzeile der Engine fehlt (server.py schreibt sie bei jedem Start)"),
    ("deterministic mode ON", "STRATA_DETERMINISTIC=1 aus der Konfiguration kam nicht bei der Engine an"),
    ("(100% VRAM resident: zero-doorbell graph)", "nicht alle Experten liegen im VRAM"),
    ("window warm-up: ms per width", "das Aufwärmen der Fenstergrößen fehlt"),
)
ENGINE_LOG_ABSENT = (
    ("is clamped to", "Build mit 16 Zeilen pro Fenster: --lookup-max-t wurde gekappt"),
    ("no VRAM for the", "eine Fenstergröße fand kein VRAM für ihren CUDA-Graphen und fällt weg"),
    ("was not locked in RAM", "die PLE-Tabelle ist nicht im RAM gesperrt (ulimit -l)"),
    ("SSD tier in", "die SSD-Stufe des Gesprächs-Caches ist an"),
    ("starting it again without a drafter", "Neustart ohne Drafter nach einem gescheiterten Start"),
    ("starting it again with the MTP", "Neustart mit MTP nach einem gescheiterten Start"),
    # opt-in (STRATA_VHEAD_BITPLANE=1, vhead_bitplane.cu); gemessen wird mit dem nativen Kopf wie in qwen4-strata
    ("exact bit-plane LM head enabled", "der Bit-Plane-LM-Kopf ist an (STRATA_VHEAD_BITPLANE gesetzt?)"),
)
# Server log: what server.py prints to its own stdout.
SERVER_LOG_PRESENT = (
    ("[strata] drafting: DFlash2 alone", "DFlash2 fehlt: GGUF-Kopf nicht erkannt, nvidia-smi nicht gefunden "
                                         "oder Backend nicht cuda"),
)
SERVER_LOG_ABSENT = (
    ("saved tuning", "gespeicherte Tuning-Voreinstellungen wurden angewandt (STRATA_NO_PRESET=1 fehlt?)"),
    ("other apps use the Chat settings", "gespeicherte Chat-Einstellungen gelten für alle Anfragen"),
    ("starting again without a drafter", "Neustart ohne Drafter nach einem gescheiterten Start"),
    ("starting again with the MTP", "Neustart mit MTP nach einem gescheiterten Start"),
)

VRAM_LINE = re.compile(r"(-?\d+) MiB of VRAM free with everything loaded")
VRAM_MIN_MIB = 256  # below this Strata itself warns that requests may stall

CANARY_MESSAGES = (
    {"role": "system",
     "content": "Du bist ein hilfreicher Assistent. Antworte auf Deutsch, ohne Aufzählungszeichen."},
    {"role": "user",
     "content": "Erkläre in etwa 150 Wörtern, wie Python einen Funktionsaufruf auswertet: Namen auflösen, "
                "Argumente binden, einen neuen Rahmen anlegen, den Rückgabewert liefern."},
)
CANARY_MAX_TOKENS = 256


@dataclass(frozen=True)
class Check:
    name: str
    level: str  # OK, WARN or FAIL
    detail: str


def get_json(url: str, timeout: float = 10.0) -> dict[str, Any] | None:
    """GET url as JSON; None on any HTTP error, connection error or non-JSON answer."""
    request = urllib.request.Request(url, headers={"Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            data = json.loads(response.read().decode("utf-8"))
    except (urllib.error.URLError, OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def wait_loaded(server: str, timeout: float, poll: float = 5.0,
                clock: Callable[[], float] = time.monotonic,
                sleep: Callable[[float], None] = time.sleep) -> dict[str, Any] | None:
    """Poll /health until it answers 200 with a loaded engine; None after timeout seconds.

    llama-server answers 503 while it loads and has no "loaded" field; Strata binds its port only
    once the engine is READY and reports "loaded": false while the engine is stopped.
    """
    deadline = clock() + timeout
    while True:
        health = get_json(f"{server}/health")
        if health is not None and health.get("loaded", True) is not False:
            return health
        if clock() >= deadline:
            return None
        sleep(poll)


def is_strata(health: dict[str, Any]) -> bool:
    return health.get("service") == "strata"


def check_strata(health: dict[str, Any], props: dict[str, Any] | None,
                 metrics: dict[str, Any] | None) -> list[Check]:
    checks = []
    family = health.get("family")
    checks.append(Check("family", OK if family == "qwen4" else FAIL,
                        f"family={family!r}, erwartet 'qwen4' (sonst rendert Strata ein anderes Template "
                        f"und lässt die Qwen4-Stoppzeichen weg)"))
    template = (props or {}).get("chat_template") or ""
    missing = [m for m in TEMPLATE_MARKERS if m not in template]
    checks.append(Check("chat_template", FAIL if missing else OK,
                        f"es fehlen {missing} in /props chat_template" if missing else "Qwen4-Marker vorhanden"))
    engine = (metrics or {}).get("engine")
    if not isinstance(engine, dict):
        checks.append(Check("metrics", FAIL, "GET /metrics lieferte keinen engine-Block"))
        return checks
    for key, want in ENGINE_EXPECT.items():
        got = engine.get(key)
        checks.append(Check(f"engine.{key}", OK if str(got) == str(want) else FAIL,
                            f"{key}={got!r}, erwartet {want!r}"))
    slots, experts = engine.get("expert_slots"), engine.get("experts")
    resident = slots is not None and str(slots) == str(experts)
    checks.append(Check("engine.expert_slots", OK if resident else FAIL,
                        f"expert_slots={slots!r}, experts={experts!r} (alle Experten im VRAM erwartet)"))
    return checks


def read_from(path: Path | None, offset: int) -> str | None:
    """The text of path from byte offset on; None if there is no such file."""
    if path is None or not path.is_file():
        return None
    with path.open("rb") as f:
        f.seek(max(0, offset))
        return f.read().decode("utf-8", errors="replace")


def check_lines(name: str, text: str | None, present: tuple[tuple[str, str], ...],
                absent: tuple[tuple[str, str], ...]) -> list[Check]:
    if text is None:
        return [Check(name, WARN, "Logdatei fehlt; Startzeilen nicht geprüft")]
    checks = []
    for needle, meaning in present:
        found = needle in text
        checks.append(Check(f"{name}: {needle}", OK if found else WARN, "vorhanden" if found else meaning))
    for needle, meaning in absent:
        lines = [line.strip() for line in text.splitlines() if needle in line]
        checks.append(Check(f"{name}: kein '{needle}'", FAIL if lines else OK,
                            f"{meaning}: {lines[-1][:200]}" if lines else "nicht vorhanden"))
    return checks


def last_start(text: str) -> str:
    """text from the line of its last engine start on; all of text if it names none."""
    at = text.rfind(ENGINE_START)
    return text if at < 0 else text[text.rfind("\n", 0, at) + 1:]


def check_engine_log(text: str | None) -> list[Check]:
    """The start lines and the free VRAM of the last engine start in text, and no bad line anywhere in text."""
    if text is None:
        return [Check("engine-log", WARN, "Logdatei fehlt; Startzeilen nicht geprüft")]
    start = last_start(text)
    return [*check_lines("engine-log", start, ENGINE_LOG_PRESENT, ()),
            *check_lines("engine-log", text, (), ENGINE_LOG_ABSENT), check_vram_line(start)]


def check_vram_line(text: str) -> Check:
    """The ready line about free VRAM: present, neither a WARNING nor a LOW variant, at least VRAM_MIN_MIB."""
    lines = [line.strip() for line in text.splitlines() if VRAM_LINE.search(line)]
    if not lines:
        return Check("engine-log: freies VRAM", WARN, "Zeile 'MiB of VRAM free with everything loaded' fehlt")
    last = lines[-1]
    free = int(VRAM_LINE.search(last).group(1))  # type: ignore[union-attr]
    if "WARNING" in last or "LOW" in last or free < VRAM_MIN_MIB:
        return Check("engine-log: freies VRAM", FAIL, f"zu wenig freies VRAM: {last[:200]}")
    return Check("engine-log: freies VRAM", OK, f"{free} MiB frei")


def last_line_with(text: str | None, needle: str) -> str | None:
    if not text:
        return None
    lines = [line for line in text.splitlines() if needle in line]
    return lines[-1] if lines else None


def canary_record(llm: Any) -> dict[str, Any]:
    reply = llm.chat([dict(m) for m in CANARY_MESSAGES], tools=None, max_tokens=CANARY_MAX_TOKENS)
    return {"content": reply.content or "", "finish_reason": getattr(reply, "finish_reason", None),
            "completion_tokens": reply.completion_tokens}


def canary_digest(record: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(record, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def check_canary(record: dict[str, Any], reference: Path, write: bool) -> Check:
    digest = canary_digest(record)
    if write:
        reference.parent.mkdir(parents=True, exist_ok=True)
        reference.write_text(json.dumps({"sha256": digest, **record}, ensure_ascii=False, indent=2) + "\n",
                             encoding="utf-8")
        return Check("kanarienvogel", OK, f"Referenz geschrieben: {reference} (sha256 {digest[:12]})")
    if not reference.is_file():
        return Check("kanarienvogel", FAIL, f"keine Referenz {reference}; zuerst mit --write-canary anlegen")
    ref = json.loads(reference.read_text(encoding="utf-8"))
    if ref.get("sha256") == digest:
        return Check("kanarienvogel", OK, f"gleich der Referenz (sha256 {digest[:12]})")
    a, b = ref.get("content", ""), record["content"]
    at = next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b)))
    before, now = a[max(0, at - 40):at + 40], b[max(0, at - 40):at + 40]
    return Check("kanarienvogel", FAIL,
                 f"weicht ab ab Zeichen {at}: Referenz …{before!r}… jetzt …{now!r}… "
                 f"(finish {ref.get('finish_reason')!r} → {record['finish_reason']!r})")


def make_client(server: str, reasoning_effort: str | None) -> Any:
    """The client of `liniennetz run`: /v1 appended, temperature 0, seed 0, the reasoning effort; the canary sends no
    tools, so the tool protocol does not matter."""
    from liniennetz import pipeline  # slow import, only for the canary

    return pipeline.make_client(server, "native", reasoning_effort)


def write_record(directory: Path, health: dict[str, Any], props: dict[str, Any] | None,
                 metrics: dict[str, Any] | None, argv_line: str | None) -> None:
    directory.mkdir(parents=True, exist_ok=True)

    def dump(name: str, data: object) -> None:
        (directory / name).write_text(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
                                      encoding="utf-8")

    dump("health.json", health)
    dump("props.json", props or {})
    dump("metrics-engine.json", (metrics or {}).get("engine") or {})
    (directory / "engine-argv.txt").write_text((argv_line or "") + "\n", encoding="utf-8")


def read_env_file(path: Path) -> dict[str, str]:
    """KEY=VALUE lines as rig/start-strata.sh writes them."""
    values = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        key, sep, value = line.partition("=")
        if sep and key.strip() and not key.lstrip().startswith("#"):
            values[key.strip()] = value.strip()
    return values


def run_checks(server: str, *, engine_log: Path | None = None, engine_offset: int = 0,
               server_log: Path | None = None, server_offset: int = 0, timeout: float = 1800.0,
               poll: float = 5.0, record: Path | None = None, canary: Path | None = None,
               write_canary: bool = False, reasoning_effort: str | None = "off",
               client_factory: Callable[[str, str | None], Any] = make_client) -> tuple[int, list[Check]]:
    health = wait_loaded(server, timeout, poll)
    if health is None:
        return 2, [Check("health", FAIL, f"{server}/health antwortet nicht mit geladener Engine "
                                         f"(nach {timeout:.0f} s); Strata: curl -s -X POST -H 'Content-Type: "
                                         f"application/json' -d '{{}}' {server}/load")]
    checks = [Check("health", OK, "Server antwortet, Engine geladen")]
    props = get_json(f"{server}/props")
    metrics = get_json(f"{server}/metrics") if is_strata(health) else None
    argv_line = None
    if is_strata(health):
        checks += check_strata(health, props, metrics)
        engine_text = read_from(engine_log, engine_offset)
        checks += check_engine_log(engine_text)
        checks += check_lines("server-log", read_from(server_log, server_offset), SERVER_LOG_PRESENT,
                              SERVER_LOG_ABSENT)
        argv_line = last_line_with(engine_text, ENGINE_START)
    if record is not None:
        write_record(record, health, props, metrics, argv_line)
    if canary is not None:
        from liniennetz.harness.llm import ServerDown  # slow import, only for the canary

        try:
            answer = canary_record(client_factory(server, reasoning_effort))
        except ServerDown as error:  # the engine died or restarts: unreachable, as for /health
            return 2, [*checks, Check("kanarienvogel", FAIL, f"Serverausfall während der Anfrage: {error}")]
        except Exception as error:  # e.g. an HTTP 400 or 500 (openai.APIStatusError): a failed check, no traceback
            checks.append(Check("kanarienvogel", FAIL, f"Anfrage gescheitert: {type(error).__name__}: {error}"))
        else:
            checks.append(check_canary(answer, canary, write_canary))
        if record is not None and canary.is_file():
            shutil.copyfile(canary, record / "canary.json")
    return (1 if any(c.level == FAIL for c in checks) else 0), checks


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m liniennetz.rig.ready",
                                     description="Bereitschaftsprüfung des Qwen4-Servers vor Liniennetz-Läufen")
    parser.add_argument("--server", help="URL des Servers (Standard: http://127.0.0.1:<PORT aus --env> oder :8080)")
    parser.add_argument("--env", type=Path, help="KEY=WERT-Datei von rig/start-strata.sh: ENGINE_LOG, ENGINE_OFFSET, "
                                                 "SERVER_LOG, SERVER_OFFSET, PORT")
    parser.add_argument("--engine-log", type=Path, help="Engine-Log (\"log\" der Strata-Konfiguration)")
    parser.add_argument("--engine-offset", type=int, help="Byte-Offset des Engine-Logs zu Beginn dieses Starts")
    parser.add_argument("--server-log", type=Path, help="stdout/stderr von server.py")
    parser.add_argument("--server-offset", type=int, help="Byte-Offset des Server-Logs zu Beginn dieses Starts")
    parser.add_argument("--timeout", type=float, default=1800.0, help="Sekunden, die auf die Engine gewartet wird")
    parser.add_argument("--record", type=Path, help="Verzeichnis für /health, /props, /metrics und die Startzeile")
    parser.add_argument("--canary", type=Path, help="Referenzdatei des Kanarienvogels")
    parser.add_argument("--write-canary", action="store_true", help="Referenz neu schreiben statt vergleichen")
    parser.add_argument("--reasoning-effort", choices=REASONING_EFFORTS, default="off")
    parser.add_argument("--strict", action="store_true", help="Warnungen zählen als Fehler")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    try:
        env = read_env_file(args.env) if args.env else {}
    except OSError as error:
        parser.error(f"--env {args.env} nicht lesbar ({error.strerror}); rig/start-strata.sh schreibt sie bei "
                     f"jedem Start")
    server = (args.server or f"http://127.0.0.1:{env.get('PORT', '8080')}").rstrip("/")

    def path_of(value: Path | None, key: str) -> Path | None:
        return value if value is not None else (Path(env[key]) if env.get(key) else None)

    def int_of(value: int | None, key: str) -> int:
        return value if value is not None else int(env.get(key) or 0)

    if args.write_canary and args.canary is None:
        parser.error("--write-canary braucht --canary DATEI")
    code, checks = run_checks(
        server,
        engine_log=path_of(args.engine_log, "ENGINE_LOG"), engine_offset=int_of(args.engine_offset, "ENGINE_OFFSET"),
        server_log=path_of(args.server_log, "SERVER_LOG"), server_offset=int_of(args.server_offset, "SERVER_OFFSET"),
        timeout=args.timeout, record=args.record, canary=args.canary, write_canary=args.write_canary,
        reasoning_effort=None if args.reasoning_effort == "none" else args.reasoning_effort)
    for check in checks:
        print(f"[{check.level.upper():4}] {check.name}: {check.detail}")
    if code == 0 and args.strict and any(c.level == WARN for c in checks):
        code = 1
    print({0: "BEREIT", 1: "NICHT BEREIT: siehe [FAIL]" + (" und [WARN]" if args.strict else ""),
           2: "SERVER NICHT ERREICHBAR"}[code])
    return code


if __name__ == "__main__":
    raise SystemExit(main())
