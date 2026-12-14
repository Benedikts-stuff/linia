#!/usr/bin/env bash
# Hält fest, womit gemessen wird (docs/runbook-phase0.md, Abschnitt 8): Strata-Stand und Build,
# Python-Pakete, GPU und System, Tokenizer- und Template-Dateien des Packs, Startbefehl und die
# Umgebung der laufenden Engine. Das Verzeichnis geht mit `liniennetz freeze --attach` in die
# Vorregistrierung ein. Läuft bei laufendem Server (nach start-strata.sh und der Bereitschaftsprüfung).
#
#   rig/record.sh [ZIELVERZEICHNIS]      Standard: $RIG_DIR/record
#
# Variablen: STRATA_DIR (~/strata)  STRATA_CONFIG (rig/strata-qwen4-liniennetz.json)  RIG_DIR (~/liniennetz-rig)
set -uo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
REPO=$(cd "$HERE/.." && pwd)
D=${STRATA_DIR:-$HOME/strata}
C=${STRATA_CONFIG:-$HERE/strata-qwen4-liniennetz.json}
RIG=${RIG_DIR:-$HOME/liniennetz-rig}
OUT=${1:-$RIG/record}
mkdir -p "$OUT"
# Pinned Qwen4 template (Strata terminal/strata_control/qwen4_family.py, Qwen/Qwen4-35B-A3B rev 849378c8), hashed
# without CR: Strata pins the HF file with CRLF (33d8fe1c…, 11,897 bytes), the pack writes the same text with LF.
QWEN4_TEMPLATE_SHA256=fa5c7fb06ab489f810663114f507c0473460162d89721c3b6b85081a1b65da4f

# run FILE CMD...: the command's output (stdout and stderr) in $OUT/FILE, a failure noted at the end
run() {
  local file=$1; shift
  "$@" > "$OUT/$file" 2>&1 || echo "(Exit-Code $?)" >> "$OUT/$file"
}

# Strata: source, build, Python environment
run strata-commit.txt git -C "$D" rev-parse HEAD
run strata-status.txt git -C "$D" status --porcelain
run strata-binary.sha256 sha256sum "$D/build/strata"
run cmake-flags.txt grep -E '^(STRATA_GEOMETRY|STRATA_WINDOW_MAX_T|CMAKE_CUDA_ARCHITECTURES|CMAKE_BUILD_TYPE)[:=]' \
  "$D/build/CMakeCache.txt"
# nvcc: on PATH, else the CUDA compiler of the Strata build (the build script puts CUDA's bin folder on PATH only while
# it builds), else the last one below /usr/local/cuda*
nvcc=$(command -v nvcc || sed -n 's/^CMAKE_CUDA_COMPILER:[A-Z]*=//p' "$D/build/CMakeCache.txt" 2> /dev/null | head -n 1)
if [ -z "$nvcc" ]; then
  for candidate in /usr/local/cuda*/bin/nvcc; do [ -x "$candidate" ] && nvcc=$candidate; done
fi
run nvcc.txt bash -c 'echo "nvcc: $1"; "$1" --version' nvcc "${nvcc:-nvcc}"
run strata-python.txt "$D/.venv/bin/python" -V
if "$D/.venv/bin/python" -m pip --version > /dev/null 2>&1; then
  run strata-pip-freeze.txt "$D/.venv/bin/python" -m pip freeze
else
  run strata-pip-freeze.txt uv pip freeze --python "$D/.venv/bin/python"
fi
run strata-presets.txt ls -la "$HOME/.config/strata/presets"

# The run configuration, the start command and the offsets of the current start
cp "$C" "$OUT/strata-config.json"
for f in start-command.txt current-start.env; do
  [ -e "$RIG/$f" ] && cp "$RIG/$f" "$OUT/$f"
done

# The pack's tokenizer folder: what Strata renders and tokenizes with
pack=$(python3 -c 'import json, sys; a = json.load(open(sys.argv[1]))["args"]; print(a[a.index("--pack") + 1])' "$C")
tok="$pack/tokenizer"
run tokenizer.sha256 sha256sum "$tok/vocab.json" "$tok/merges.txt" "$tok/token_type.json" "$tok/tokenizer.json" \
  "$tok/chat_template.jinja"
run tokenizer-pre.txt python3 -c 'import json, sys; c = json.load(open(sys.argv[1]));
print("pre =", c.get("pre"), "| ignore_merges =", c.get("ignore_merges"))' "$tok/tokenizer.json"
actual=$([ -f "$tok/chat_template.jinja" ] && tr -d '\r' < "$tok/chat_template.jinja" | sha256sum | cut -d' ' -f1 || true)
if [ "$actual" = "$QWEN4_TEMPLATE_SHA256" ]; then
  echo "chat_template.jinja = gepinntes Qwen4-Template ($actual)" > "$OUT/chat-template-check.txt"
else
  echo "ABWEICHUNG: chat_template.jinja hat sha256 ${actual:-fehlt}, gepinnt ist $QWEN4_TEMPLATE_SHA256" \
    > "$OUT/chat-template-check.txt"
fi

# The running server and engine: their environment (only STRATA_* and CUDA_*), and the memlock limit of server.py,
# which the engine inherits (a tmux server started before a limits.conf change keeps the old one)
if [ -f "$RIG/strata.pid" ] && kill -0 "$(cat "$RIG/strata.pid")" 2> /dev/null; then
  spid=$(cat "$RIG/strata.pid")
  tr '\0' '\n' < "/proc/$spid/environ" | grep -E '^(STRATA_|CUDA_)' | sort > "$OUT/server-env.txt"
  run memlock.txt grep -E '^(Limit|Max locked memory)' "/proc/$spid/limits"
  # The engine by name: in the foreground, server.py also has the tee of start-strata.sh as a child.
  epid=$(pgrep -P "$spid" -x strata | head -n 1)
  if [ -n "$epid" ]; then
    tr '\0' '\n' < "/proc/$epid/cmdline" | tr '\n' ' ' > "$OUT/engine-cmdline.txt"
    tr '\0' '\n' < "/proc/$epid/environ" | grep -E '^(STRATA_|CUDA_)' | sort > "$OUT/engine-env.txt"
  else
    echo "keine Engine (Prozess strata) unter server.py gefunden" > "$OUT/engine-env.txt"
  fi
else
  echo "server.py läuft nicht (keine PID in $RIG/strata.pid)" | tee "$OUT/server-env.txt" > "$OUT/memlock.txt"
fi

# GPU and system
run nvidia-smi.txt nvidia-smi -q
run uname.txt uname -a
run lscpu.txt lscpu
run memory.txt free -m

# Liniennetz itself
run liniennetz-commit.txt git -C "$REPO" rev-parse HEAD
run liniennetz-python.txt uv run --project "$REPO" python -V
run liniennetz-pip-freeze.txt uv pip freeze --python "$REPO/.venv/bin/python"

echo "Aufgezeichnet in $OUT:"
ls -1 "$OUT"
cat "$OUT/chat-template-check.txt"
