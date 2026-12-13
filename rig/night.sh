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
# Protokolle und wiederholt diese Aufgaben. Nach mehr als MAX_RESTARTS Ausfällen hält sie an. --force nimmt sie
# nicht an, weil jeder Neustart die Protokolle wieder löschen würde, und --server nicht, weil PORT ihn setzt.
#
# Variablen: ENGINE (strata | llama; Standard strata)  PORT (8080)  RIG_DIR (~/liniennetz-rig)
#            MAX_RESTARTS (3)  CANARY ($RIG_DIR/canary.json; leer = ohne Kanarienvogel)
#            RESTART_WAIT (120: Sekunden nach einem Ausfall, in denen die Startschleife llama-server neu startet)
# Exit-Codes: 0 fertig, 3 zu viele Ausfälle, 4 Server nicht bereit, 64 falscher Aufruf, sonst der von `run`.
set -uo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
REPO=$(cd "$HERE/.." && pwd)
ENGINE=${ENGINE:-strata}
PORT=${PORT:-8080}
RIG=${RIG_DIR:-$HOME/liniennetz-rig}
MAX_RESTARTS=${MAX_RESTARTS:-3}
CANARY=${CANARY-$RIG/canary.json}
RESTART_WAIT=${RESTART_WAIT:-120}
SERVER="http://127.0.0.1:$PORT"
OUTAGE='^Serverausfall:'  # the line the CLI prints first for every server outage (cli.SERVER_DOWN)
case "$ENGINE" in strata | llama) ;; *) echo "ENGINE muss strata oder llama sein" >&2; exit 64 ;; esac
for arg in "$@"; do
  case "$arg" in
    --force) echo "--force nie in der Schleife: jeder Neustart würde die Protokolle wieder löschen" >&2; exit 64 ;;
    --server | --server=*) echo "--server setzt night.sh aus PORT" >&2; exit 64 ;;
  esac
done
cd "$REPO"
mkdir -p "$RIG/starts" "$RIG/logs"
stamp=$(date +%Y%m%d-%H%M%S)
runlog="$RIG/logs/run-$stamp.log"
attempt="$RIG/logs/run-$stamp.last"  # the output of the latest `liniennetz run` alone

say() { echo "$(date '+%F %T') $*" | tee -a "$runlog"; }

ready() {
  local args=(--server "$SERVER" --record "$RIG/starts/$(date +%Y%m%d-%H%M%S)")
  if [ "$ENGINE" = strata ]; then args+=(--env "$RIG/current-start.env"); fi
  if [ -n "$CANARY" ]; then args+=(--canary "$CANARY"); fi
  uv run python -m liniennetz.rig.ready "${args[@]}" 2>&1 | tee -a "$runlog"
  return "${PIPESTATUS[0]}"
}

server_alive() { [ -f "$RIG/strata.pid" ] && kill -0 "$(cat "$RIG/strata.pid")" 2> /dev/null; }

reload_strata() {
  if ! server_alive; then
    say "server.py läuft nicht mehr: starte neu"
    "$HERE/start-strata.sh" --background 2>&1 | tee -a "$runlog"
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

restarts=0
ready || { say "Server nicht bereit: Runbook, Abschnitt Fehlersuche"; exit 4; }
while true; do
  say "liniennetz run $*"
  : > "$attempt"
  uv run liniennetz --server "$SERVER" run "$@" 2>&1 | tee -a "$runlog" "$attempt"
  rc=${PIPESTATUS[0]}
  if [ "$rc" -eq 0 ]; then say "Lauf vollständig"; exit 0; fi
  if [ "$rc" -ne 2 ] || ! grep -q "$OUTAGE" "$attempt"; then
    say "liniennetz run endete mit Exit-Code $rc ohne Serverausfall: Schleife hält an"
    exit "$rc"
  fi
  restarts=$((restarts + 1))
  say "Ausfall Nr. $restarts"
  if [ "$restarts" -gt "$MAX_RESTARTS" ]; then
    say "mehr als $MAX_RESTARTS Ausfälle: anhalten und Engine-Log lesen (Runbook, Fehlersuche)"
    exit 3
  fi
  if [ "$ENGINE" = strata ]; then
    reload_strata || { say "Neustart gescheitert"; exit 4; }
  else
    sleep "$RESTART_WAIT"  # llama-server: its start loop from the runbook starts it again
  fi
  ready || { say "Bereitschaftsprüfung nach dem Neustart gescheitert: anhalten"; exit 4; }
done
