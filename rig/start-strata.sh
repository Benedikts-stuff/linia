#!/usr/bin/env bash
# Startet Strata für die Liniennetz-Läufe (docs/runbook-phase0.md, Abschnitt 2).
#
# Wie `start.sh qwen4-strata` aus dem Qwen4-Setup, aber
#  - mit rig/strata-qwen4-liniennetz.json: DFlash2 fest, kein Prompt-Lookup, kein Gesprächs-Cache,
#    keine SSD-Stufe, feste Fensterkosten (STRATA_DETERMINISTIC=1), Denken aus;
#  - in einer leeren Umgebung (env -i) mit genau den Variablen unten, ohne gespeicherte Tuning-Presets
#    (STRATA_NO_PRESET=1) und mit dem Rohtext jeder Antwort im Server-Log (STRATA_DEBUG=1);
#  - mit einem Server-Log pro Start; die Byte-Offsets beider Logs stehen in $RIG_DIR/current-start.env,
#    die Bereitschaftsprüfung (python -m liniennetz.rig.ready --env ...) liest sie.
#
#   rig/start-strata.sh                 im Vordergrund (Strg+C beendet Server und Engine)
#   rig/start-strata.sh --background    im Hintergrund (nohup), PID in $RIG_DIR/strata.pid
#
# Variablen: STRATA_DIR (~/strata)  STRATA_CONFIG (rig/strata-qwen4-liniennetz.json)  PORT (8080)
#            RIG_DIR (~/liniennetz-rig)
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
D=${STRATA_DIR:-$HOME/strata}
C=${STRATA_CONFIG:-$HERE/strata-qwen4-liniennetz.json}
PORT=${PORT:-8080}
RIG=${RIG_DIR:-$HOME/liniennetz-rig}
mode=${1:-}
case "$mode" in
  "" | --background) ;;
  *) echo "Aufruf: $0 [--background]" >&2; exit 64 ;;
esac

for f in "$D/build/strata" "$D/.venv/bin/python" "$C"; do
  [ -e "$f" ] || { echo "fehlt: $f (STRATA_DIR und STRATA_CONFIG prüfen)" >&2; exit 1; }
done
if grep -q control-vector "$C"; then
  echo "$C lädt einen Control-Vector; für die Messung entfernen" >&2; exit 1
fi
shared="${C%.json}.shared-settings.json"
if [ -e "$shared" ]; then
  echo "$shared existiert: löschen, sonst gelten gespeicherte Chat-Einstellungen für jede Anfrage" >&2; exit 1
fi
command -v nvidia-smi >/dev/null || { echo "nvidia-smi fehlt: NVIDIA-Treiber prüfen" >&2; exit 1; }
# Desktop programs (gnome-shell, Browser) stehen mit einigen 100 MiB immer in der Liste; erst ab 1 GiB rechnet dort
# ein Modell. Wenig freies VRAM fängt die Bereitschaftsprüfung ab (engine-log: freies VRAM).
busy=$(nvidia-smi --query-compute-apps=pid,process_name,used_memory --format=csv,noheader,nounits 2>/dev/null \
       | awk -F', ' '$NF + 0 >= 1024' || true)
if [ -n "$busy" ]; then
  printf 'Auf der GPU rechnet schon ein Prozess:\n%s\n' "$busy" >&2; exit 1
fi
if curl -s -o /dev/null --max-time 2 "http://127.0.0.1:$PORT/health"; then
  echo "Port $PORT antwortet schon (läuft noch ein Server?)" >&2; exit 1
fi

mkdir -p "$RIG/logs"
engine_log=$(python3 -c 'import json, sys; print(json.load(open(sys.argv[1]))["log"])' "$C")
server_log="$RIG/logs/server-$(date +%Y%m%d-%H%M%S).log"
engine_offset=$(stat -c %s "$engine_log" 2>/dev/null || echo 0)
cat > "$RIG/current-start.env" <<EOF
ENGINE_LOG=$engine_log
ENGINE_OFFSET=$engine_offset
SERVER_LOG=$server_log
SERVER_OFFSET=0
PORT=$PORT
EOF

envs=(HOME="$HOME" USER="${USER:-$(id -un)}" PATH="$PATH" LANG=C.UTF-8 LC_ALL=C.UTF-8
      CUDA_DEVICE_ORDER=PCI_BUS_ID CUDA_VISIBLE_DEVICES=0
      STRATA_NO_ARENA_THP=1 STRATA_GDN_SPLIT=16 STRATA_MOE_SH9=0
      STRATA_NO_PRESET=1 STRATA_DEBUG=1)
if [ -n "${LD_LIBRARY_PATH:-}" ]; then envs+=(LD_LIBRARY_PATH="$LD_LIBRARY_PATH"); fi
cmd=(.venv/bin/python terminal/serve/server.py --engine strata --config "$C" --port "$PORT")
{
  echo "cd $D"
  printf 'env -i'; printf ' %q' "${envs[@]}" "${cmd[@]}"; echo
} > "$RIG/start-command.txt"

echo "Strata:       $(git -C "$D" log --oneline -1 | cut -c1-60)"
echo "Konfiguration $C, Port $PORT"
echo "Server-Log    $server_log"
echo "Engine-Log    $engine_log (ab Byte $engine_offset)"
echo "Bereit?       uv run python -m liniennetz.rig.ready --env $RIG/current-start.env"
cd "$D"
if [ "$mode" = --background ]; then
  nohup env -i "${envs[@]}" "${cmd[@]}" >> "$server_log" 2>&1 < /dev/null &
  echo $! > "$RIG/strata.pid"
  echo "läuft im Hintergrund, PID $(cat "$RIG/strata.pid")"
else
  echo $$ > "$RIG/strata.pid"
  exec env -i "${envs[@]}" "${cmd[@]}" > >(tee -a "$server_log") 2>&1
fi
