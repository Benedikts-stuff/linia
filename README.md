# Liniennetz Phase 0

Messstand für den Orakel-Test: Hilft eine U-Bahn-artige Codekarte („Liniennetz") einem lokalen LLM (Qwen4 auf
Strata), in echten SWE-Gym-Aufgaben die zu ändernden Funktionen zu finden? Spec und Plan liegen unter
`docs/superpowers/`, die Schritte auf der RIG im Runbook [`docs/runbook-phase0.md`](docs/runbook-phase0.md).

```bash
uv sync --locked   # Umgebung genau nach uv.lock
make test          # alle Tests
```

Befehle (`uv run liniennetz --help`): `select`, `graphs`, `check-edges`, `labels`, `maps`, `coverage`, `probe-tools`,
`check-determinism`, `freeze`, `run`, `report`. Dazu die Prüfungen des Runbooks
(`uv run python -m liniennetz.rig.checks --help`), die Bereitschaftsprüfung `python -m liniennetz.rig.ready` und die
Skripte in `rig/` (`start-strata.sh`, `night.sh`, `record.sh`).
