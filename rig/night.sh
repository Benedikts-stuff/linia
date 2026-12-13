#!/usr/bin/env bash
# Nachtschleife für lange Läufe (docs/runbook-phase0.md, Abschnitte 6, 9 und 10).
#
#   rig/night.sh --split test --condition all        (die Argumente gehen an `liniennetz run`)
#
# Ablauf: Bereitschaftsprüfung, dann `liniennetz run` bis zum Ende. Wiederholt wird nur nach einem Serverausfall:
# Exit-Code 2 zusammen mit der Zeile "Serverausfall: …", mit der die CLI jeden Ausfall meldet (Server nicht
# erreichbar, Engine nicht geladen, Engine während einer Aufgabe neu gestartet, Tokenzähler nicht erreichbar).
# Jeder andere Ausgang hält die Schleife an, auch eine Verweigerung (1) und eine 2 ohne diese Zeile (argparse
# bei falschen Optionen). Nach einem Ausfall lädt die Schleife die Engine neu (POST /load) oder startet server.py
# neu, wenn es nicht mehr läuft, prüft erneut (mit Kanarienvogel) und setzt fort; `run` löscht unfertige
# Protokolle und wiederholt diese Aufgaben. Die Bereitschaftsprüfung ist streng (--strict): Auch eine Warnung,
# etwa ein fehlendes "deterministic mode ON" nach einem Neustart, hält die Schleife an. Nach mehr als MAX_RESTARTS
# Ausfällen in Folge, zwischen denen kein Lauf fertig wurde, hält sie an; ein Versuch, der einen Lauf beendet,
# setzt den Zähler zurück (Ruling 48). Fertig ist ein Lauf, dessen Protokoll unter <work>/runs ein Ergebnis hat;
# <work> ist data/phase0 oder das --work der Argumente. --force nimmt sie nicht an, weil jeder Neustart die
# Protokolle wieder löschen würde, und --server nicht, weil PORT ihn setzt; auch nicht abgekürzt (--forc, --serv),
# wie argparse es annähme.
#
# Variablen: ENGINE (strata | llama; Standard strata)  PORT (8080)  RIG_DIR (~/liniennetz-rig)
#            MAX_RESTARTS (3)  CANARY ($RIG_DIR/canary.json; leer = ohne Kanarienvogel)
#            STRICT (1; 0 = Warnungen der Bereitschaftsprüfung halten die Schleife nicht an)
#            RESTART_WAIT (120: Sekunden nach einem Ausfall, in denen die Startschleife llama-server neu startet)
# Nur eine Schleife zur Zeit: night.sh sperrt $RIG_DIR/night.lock mit flock (Ruling 69); eine zweite Instanz würde
# jede Aufgabe doppelt laufen lassen und die Protokolle mischen. Ohne flock (macOS) läuft sie ohne Sperre, mit Hinweis.
# Exit-Codes: 0 fertig, 3 zu viele Ausfälle, 4 Server nicht bereit, 64 falscher Aufruf oder night.sh läuft schon,
# sonst der von `run`.
set -uo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
REPO=$(cd "$HERE/.." && pwd)
ENGINE=${ENGINE:-strata}
PORT=${PORT:-8080}
RIG=${RIG_DIR:-$HOME/liniennetz-rig}
MAX_RESTARTS=${MAX_RESTARTS:-3}
CANARY=${CANARY-$RIG/canary.json}
STRICT=${STRICT:-1}
RESTART_WAIT=${RESTART_WAIT:-120}
SERVER="http://127.0.0.1:$PORT"
OUTAGE='^Serverausfall:'  # the line the CLI prints first for every server outage (cli.SERVER_DOWN)
WORK=data/phase0  # the CLI's default work dir; --work among the arguments names another
case "$ENGINE" in strata | llama) ;; *) echo "ENGINE muss strata oder llama sein" >&2; exit 64 ;; esac
case "$STRICT" in 0 | 1) ;; *) echo "STRICT muss 0 oder 1 sein" >&2; exit 64 ;; esac
work_next=
for arg in "$@"; do
  if [ -n "$work_next" ]; then WORK=$arg; work_next=; continue; fi
  case "${arg%%=*}" in  # every prefix that argparse takes for the option, also with =value
    --f | --fo | --for | --forc | --force)
      echo "--force nie in der Schleife: jeder Neustart würde die Protokolle wieder löschen" >&2; exit 64 ;;
    --se | --ser | --serv | --serve | --server) echo "--server setzt night.sh aus PORT" >&2; exit 64 ;;
    --work) if [ "$arg" = --work ]; then work_next=1; else WORK=${arg#--work=}; fi ;;
  esac
done
cd "$REPO"
mkdir -p "$RIG/starts" "$RIG/logs"
exec 9> "$RIG/night.lock"  # held until night.sh ends, also when it is killed
if command -v flock > /dev/null; then
  flock -n 9 || { echo "night.sh läuft schon (Sperre $RIG/night.lock)" >&2; exit 64; }
else
  echo "flock fehlt: night.sh läuft ohne Sperre gegen eine zweite Instanz" >&2
fi
stamp=$(date +%Y%m%d-%H%M%S)
runlog="$RIG/logs/run-$stamp.log"
attempt="$RIG/logs/run-$stamp.last"  # the output of the latest `liniennetz run` alone

say() { echo "$(date '+%F %T') $*" | tee -a "$runlog"; }

ready() {
  local args=(--server "$SERVER" --record "$RIG/starts/$(date +%Y%m%d-%H%M%S)")
  if [ "$ENGINE" = strata ]; then args+=(--env "$RIG/current-start.env"); fi
  if [ -n "$CANARY" ]; then args+=(--canary "$CANARY"); fi
  if [ "$STRICT" = 1 ]; then args+=(--strict); fi
  uv run python -m liniennetz.rig.ready "${args[@]}" 2>&1 | tee -a "$runlog"
  return "${PIPESTATUS[0]}"
}

# How many runs are finished: the run logs below $WORK/runs that hold a result event (as RunLogger.finished).
finished_runs() { grep -rlsF --include='*.jsonl' '{"kind": "result"' "$WORK/runs" | wc -l | tr -d ' '; }

server_alive() { [ -f "$RIG/strata.pid" ] && kill -0 "$(cat "$RIG/strata.pid")" 2> /dev/null; }

reload_strata() {
  if ! server_alive; then
    say "server.py läuft nicht mehr: starte neu"
    "$HERE/start-strata.sh" --background 9>&- 2>&1 | tee -a "$runlog"  # the server outlives night.sh: not its lock
    return "${PIPESTATUS[0]}"
  fi
  # POST /load answers once the engine is READY (200) or has failed (503, also during the 10-minute lockout after
  # three engine deaths): at most 30 tries, a minute apart. current-start.env keeps the offsets of the start of
  # server.py; the readiness check reads the start lines of the last engine start from there on.
  local tries=0
  until curl -sf --max-time 1800 -X POST -H 'Content-Type: application/json' -d '{}' "$SERVER/load" > /dev/null; do
    tries=$((tries + 1))
    if [ "$tries" -ge 30 ]; then say "POST /load scheiterte 30-mal"; return 1; fi
    sleep 60
  done
  say "Engine geladen"
}

restarts=0  # outages since the last attempt that finished a run (Ruling 48)
ready || { say "Server nicht bereit (Zeilen [FAIL] oder [WARN] oben): Runbook, Abschnitt Fehlersuche"; exit 4; }
while true; do
  say "liniennetz run $*"
  : > "$attempt"
  finished=$(finished_runs)
  uv run liniennetz --server "$SERVER" run "$@" 2>&1 | tee -a "$runlog" "$attempt"
  rc=${PIPESTATUS[0]}
  if [ "$rc" -eq 0 ]; then say "Lauf vollständig"; exit 0; fi
  if [ "$rc" -ne 2 ] || ! grep -q "$OUTAGE" "$attempt"; then
    say "liniennetz run endete mit Exit-Code $rc ohne Serverausfall: Schleife hält an"
    exit "$rc"
  fi
  # A resumed start prints the block lines of the blocks it only re-reads, so only new result events count.
  if [ "$(finished_runs)" -gt "$finished" ]; then restarts=0; fi
  restarts=$((restarts + 1))
  say "Ausfall Nr. $restarts seit dem letzten fertigen Lauf"
  if [ "$restarts" -gt "$MAX_RESTARTS" ]; then
    say "mehr als $MAX_RESTARTS Ausfälle ohne fertigen Lauf dazwischen: anhalten und Engine-Log lesen" \
        "(Runbook, Fehlersuche)"
    exit 3
  fi
  if [ "$ENGINE" = strata ]; then
    reload_strata || { say "Neustart gescheitert"; exit 4; }
  else
    sleep "$RESTART_WAIT"  # llama-server: its start loop from the runbook starts it again
  fi
  ready || { say "Bereitschaftsprüfung nach dem Neustart gescheitert (Zeilen [FAIL] oder [WARN] oben): anhalten"
             exit 4; }
done
