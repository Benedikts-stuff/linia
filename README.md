# Liniennetz Phase 0

Messstand für den Orakel-Test: Hilft eine U-Bahn-artige Codekarte („Liniennetz") einem lokalen LLM (Qwen4 auf
Strata), in echten SWE-Gym-Aufgaben die zu ändernden Funktionen zu finden? Spec und Plan liegen unter
`docs/superpowers/`, die Schritte auf der RIG im Runbook [`docs/runbook-phase0.md`](docs/runbook-phase0.md).

## Ergebnis: stopp (2026-12-15)

Phase 0 ist abgeschlossen. Selbst die vorregistrierte Ideal-Karte bringt Qwen4 keinen messbaren Vorteil gegenüber
Aiders Repo-Map. Sie ist aus den Lösungswegen anderer Aufgaben desselben Repos gebaut und zeigt die Lösung absichtlich
nicht. Nach der vorregistrierten Regel heißt das **stopp**: Das gelernte Kartenmodell (Phase 1) wird nicht gebaut.

| Bedingung | Aufgaben | Acc@5 |
| --- | ---: | ---: |
| K0 ohne Karte | 150 | 52,7 % |
| K1 Aider-Repo-Map | 560 | 57,3 % |
| K3 LLM-Karte | 560 | 59,8 % |
| K4 Ideal-Karte | 560 | 57,7 % |
| K4s strenge Ideal-Karte | 280 | 58,9 % |

- **K4 − K1: +0,36 Punkte** (323 gegen 321 Treffer), 90-%-Intervall [−1,96; 2,68]; auf den schweren Fällen −0,98.
  Aus „stopp“ wäre K4 erst mit mindestens 2 Punkten Vorsprung (oder 10 auf den schweren Fällen) herausgekommen, und
  auch dann nur in die Grauzone mit Nachmessung; für „weiter“ hätten es 4,5 bzw. 7,5 Punkte sein müssen, mit
  Intervall über 0 und vor der LLM-Karte. Vier unabhängige Nachrechnungen bestätigen alle Zahlen; keine geprüfte
  andere Lesart der Antworten kippt das Urteil.
- **Mit irgendeiner Karte trifft das Modell etwas öfter als ohne, ihr Inhalt macht kaum einen Unterschied.** Auf den
  150 Aufgaben mit K0: ohne Karte 79 Treffer, Aiders Karte 88, LLM-Karte 85, Ideal-Karte 87 (nicht signifikant,
  K1 gegen K0 p 0,064).
- **Nähe zur Lösung wird nicht genutzt.** Bei 96 Aufgaben liegen alle zu ändernden Funktionen höchstens zwei
  Aufrufkanten von einer Station der Ideal-Karte entfernt, bei Aiders Karte nicht. Dort trifft K4 52-mal, K1 54-mal.
  Auch wo eine Karte eine zu ändernde Funktion als Station zeigt, nennt das Modell sie kaum öfter (LLM-Karte: 73
  gegen 71 von 108; kleine Stichprobe).
- **Die Karte ändert weder, was das Modell sieht, noch was es auswählt.** In K1 und K4 kommen die richtigen
  Funktionen gleich oft im Lauf vor (rund 80 %) und bleiben gleich oft ungenannt (rund 20 %). Vermutlich liegt der
  Engpass beim Auswählen. Eine Prompt-Variante, die Stationen als Orientierungspunkte erklärt, half auf Dev nicht
  (K1 58 → 54, K4 60 → 58; Tag `dev-prompt-orientierung`).

Details im [G0-Memo](docs/g0-memo.md), die Arbeitsnotizen aller Schritte in
[`docs/phase0-notizen.md`](docs/phase0-notizen.md), die eingefrorenen Werte in
[`data/phase0/preregistration.md`](data/phase0/preregistration.md) und alle Entscheidungen zum Messstand in
[`docs/phase0-entscheidungen.md`](docs/phase0-entscheidungen.md).

## Benutzen

```bash
uv sync --locked   # Umgebung genau nach uv.lock
make test          # alle Tests
```

Befehle (`uv run liniennetz --help`): `select`, `graphs`, `check-edges`, `labels`, `maps`, `coverage`, `probe-tools`,
`check-determinism`, `freeze`, `run`, `report`. Dazu die Prüfungen des Runbooks
(`uv run python -m liniennetz.rig.checks --help`), die Bereitschaftsprüfung `python -m liniennetz.rig.ready` und die
Skripte in `rig/` (`start-strata.sh`, `night.sh`, `record.sh`).

Laufdaten, Karten, Labels und der Repo-Cache liegen nicht im Git (`data/phase0/`, `cache/`); das Runbook baut sie
neu auf.
