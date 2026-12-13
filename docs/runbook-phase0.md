# Runbook Phase 0 (Orakel-Test) auf der RIG

Dieses Runbook führt durch alle Schritte von Task 15 des Plans
(`docs/superpowers/plans/2026-12-12-liniennetz-phase-0.md`), vom Start des Modells bis zum G0-Memo.
Code, Tests und Skripte sind fertig; auf der RIG laufen nur noch die Befehle unten.

Die Hauptengine ist **Strata**: dein Setup `start.sh qwen4-strata` mit Qwen4-35B-A3B GSQ-RCO IQ3_XXS,
DFlash2 und 262K int8 KV, alle Experten auf der GPU. **llama.cpp** (`start.sh qwen4`) ist der Ausweichweg
(Abschnitt 13). Die Engine wird höchstens vor dem Freeze gewechselt, nie danach. Ergebnisse beider Engines
werden nie gemischt, auch nicht die 19/20-Werkzeugprobe.

Rechner: RTX 3090 (24 GB), Ryzen 9 5950X, 32 GB RAM. Alle Befehle laufen im Repo-Verzeichnis, wenn nicht anders
angegeben. Die CLI nutzt ohne Angabe `--server http://localhost:8080`, `--work data/phase0` und `--cache cache`.

## 0. Ablauf auf einen Blick

| # | Schritt | Befehl (Kurzform) | GPU | Dauer (Schätzung) |
|---|---|---|---|---|
| 1 | Vorbereitung (einmalig) | `uv sync`, `make test`, aider, Strata-Checks ohne GPU | nein | 30 min |
| 2 | Strata starten und prüfen | `rig/start-strata.sh`, `python -m liniennetz.rig.ready` | ja | 5–15 min pro Start |
| 3 | Durchsatz und Werkzeugaufrufe | `liniennetz probe-tools` | ja | 5 min |
| 4 | Aufgaben, Straßennetze, Labels | `select`, `graphs`, `check-edges`, `labels` | nein | 1–3 h (Klonen, Parsen) |
| 5 | Karten und Offline-Vortest | `maps --kind K1/K4/K4s/K3`, `coverage` | K3: ja; Zählen: Server | 2–4 h |
| 6 | Dev-Pilot und Kanarienvogel | `ready --write-canary`, `rig/night.sh --split dev`, `report` | ja | 3–6 h |
| 7 | Determinismus | `check-determinism --n 30` | ja | 1 h |
| 8 | Einfrieren | `rig/record.sh`, `liniennetz freeze …`, Commit | Server läuft | 15 min |
| 9 | Testläufe | `rig/night.sh --split test --condition all` | ja | 1–3 Nächte |
| 10 | Auswerten und entscheiden | `liniennetz report --split test` | nein | 10 min |
| 11 | G0-Memo | `docs/g0-memo.md` | nein | 1–2 h |

Die Dauern sind Schätzungen aus deinen Messungen in `QWEN4.md`: Strata + GSQ, G3-Agentensitzungen mit
305 tok/s Decode und 1.920 tok/s für neue Prompt-Tokens. Ein Navigatorschritt liest etwa 1–3k neue Tokens
und schreibt etwa 100–200. Das ergibt ungefähr 1–2 s pro Schritt und 15–40 s pro Aufgabe. Verbindlich sind
die Zahlen aus dem Dev-Pilot (Abschnitt 6). Ohne Prompt-Lookup (Abschnitt 2) kann Decode etwas langsamer
sein als in `QWEN4.md`.

**Memo-Notizen außerhalb des Repos.** Alles, was dieses Runbook in die Memo-Notizen schickt, kommt bis zum Ende
von Abschnitt 10 in `~/liniennetz-rig/memo-notizen.md`, nicht ins Repo. Ab dem Freeze (Abschnitt 8) verweigert
`run` den Start, sobald sich im Repo etwas ändert, auch unter `docs/`. `docs/g0-memo.md` entsteht erst in
Abschnitt 11, aus diesen Notizen.

## 1. Vorbereitung (einmalig)

1. Repo auf die RIG holen, dann:
   ```bash
   uv sync
   make test
   ```
   Erwartet: alle Tests grün. Ohne aider und ripgrep werden die Tests, die sie brauchen, übersprungen.
2. **ripgrep** für das Werkzeug `suche`: `rg --version` muss antworten (Ubuntu: `sudo apt install ripgrep`).
3. **aider für K1.** `maps --kind K1` nimmt Aiders eigene Repo-Map-Rangfolge (Ruling 23), gepinnt auf 0.86.2:
   ```bash
   uv tool install --python 3.12 aider-chat==0.86.2
   uv tool update-shell              # nur falls ~/.local/bin noch nicht im PATH ist; dann neu anmelden
   aider --version                   # aider 0.86.2
   head -n 1 "$(command -v aider)"   # #!/home/benedikt/.local/share/uv/tools/aider-chat/bin/python
   ```
   - Das Hilfsskript `src/liniennetz/maps/aider_rank.py` läuft unter Aiders Interpreter. Den findet
     `run_aider_ranking` über die erste Zeile des `aider`-Skripts im `PATH`. `PATH` ist die einzige Variable,
     die es dafür liest; die Zeile muss ein absoluter Pfad zu `python` sein, wie ihn `uv tool` schreibt.
   - Das Hilfsskript bekommt nur `PATH`, ein leeres temporäres `HOME`, `PYTHONHASHSEED=0` und
     `LITELLM_LOCAL_MODEL_COST_MAP=True`. Keine `~/.aider.conf.yml`, keine `AIDER_*`-Variable, kein Schlüssel und
     keine `.env` erreicht es; es ruft kein Modell und lädt nichts.
   - `maps --kind K1` fragt vor dem ersten Bau einmal Aiders Version ab und verweigert den Start (Exit-Code 1),
     wenn aider fehlt oder nicht 0.86.2 ist (Ruling 43): `Karten K1 verweigert: aider … statt 0.86.2 …` oder
     `Karten K1 verweigert, Aiders Version ist nicht lesbar: …`. Scheitert aider danach an einer einzelnen Aufgabe,
     nimmt K1 für diese Aufgabe PageRank (Ruling 32). Das zeigt die Zeile `K1-Quelle` von `maps` (Abschnitt 5).
4. **Netz.** `select` lädt SWE-Gym über `datasets` von Hugging Face, gepinnt auf die Revision
   `bb94ed9e39bbeb96a7fcbfb533b80f25a7fd59cb` (`SWE_GYM_REVISION` in `src/liniennetz/config.py`, Ruling 26;
   `freeze` hält sie fest). `select` klont außerdem die 11 Repos als Spiegel nach `cache/mirrors/`, `graphs`
   checkt je Aufgabe ihren Basis-Commit nach `cache/trees/` aus. Beides braucht Internet auf der RIG.
5. **Plattenplatz: mindestens 150 GB frei** auf der Platte des Repos (für `cache/` und `data/phase0/`).
   Grundlage:
   - Gemessen auf dem Mac an hydra: Spiegel 389 MB (bare clone mit allen Branches und Tags); Checkout 7,4 MB
     (Basis von hydra-1006 aus 2020, 805 Dateien) und 15 MB (Stand Dezember 2026, 1.836 Dateien);
     Straßennetz-JSON 0,3 und 1,1 MB.
   - Anzahl: `graphs` checkt alle 960 Aufgaben der vier Listen aus (weniger, wenn Aufgaben einen Basis-Commit
     teilen). Die Listen sind nach Repo geschichtet. In der gepinnten SWE-Gym-Revision hat pandas 737 der
     2.438 Aufgaben (30 %), also etwa 290 Checkouts; dann MONAI 374, moto 343, mypy 257, dvc 225, dask 145,
     modin 107, pydantic 83, conan 75, hydra 66 und bokeh 26.
   - Geschätzt: ein pandas-Checkout 100–150 MB (das installierte pandas 3.1.2 allein hat 55 MB, davon 24,5 MB in
     1.440 `.py`-Dateien; ein Checkout hat dazu Doku, C-Quellen und Benchmarks), ein pandas-Straßennetz etwa
     12 MB (30.599 Knoten bei etwa 400 Byte je Knoten wie bei hydra). Für die übrigen Repos ist 50 MB je
     Checkout eine Annahme (hydra liegt darunter, moto, MONAI und bokeh eher darüber).
   - Summe: Checkouts etwa 290 × 150 MB + 670 × 50 MB ≈ 80 GB; Spiegel höchstens etwa 11 GB (Annahme: bis 1 GB
     je Repo); `data/phase0/` etwa 5–7 GB (Straßennetze, Labels, Karten, Protokolle). Das sind rund 100 GB;
     150 GB lassen Luft, etwa für `cache/jedi` (siehe unten). Die Spec schätzt 50–100 GB für die Checkouts.
   - `cache/jedi/` wächst mit den Jedi-Suchen von `springe`; nach `graphs --resolver jedi` (Abschnitt 4) um
     zweistellige GB. Nichts räumt ihn von selbst auf: Nach einem solchen Neubau `rm -rf cache/jedi`, wenn kein
     Befehl mehr läuft.
   - Aufräumen, falls der Platz knapp wird: Einen fehlenden Checkout baut `liniennetz` beim nächsten Bedarf aus dem
     Spiegel neu. Nach `graphs` braucht kein Schritt mehr die Checkouts, die nur Reserve B hat; nach den
     Testläufen (und gegebenenfalls Reserve A) keiner mehr. Nie während eines laufenden Befehls löschen.
     `cache/` nicht verschieben: Die Checkouts verweisen mit absolutem Pfad auf ihren Spiegel. Nach einem
     Verschieben scheitert aider an ihnen, und K1 fällt auf PageRank zurück. Die Prüfung `prune-trees` gibt die
     `rm`-Zeilen für die Checkouts aus, die weder Dev, Test noch Reserve A braucht; prüfen, dann mit `| sh`
     ausführen:
     ```bash
     uv run python -m liniennetz.rig.checks prune-trees
     uv run python -m liniennetz.rig.checks prune-trees | sh   # erst nach dem Prüfen
     ```
     Erwartet: je Checkout eine Zeile `rm -rf cache/trees/<owner>__<repo>@<commit>` und als letzte Zeile
     `# N Checkouts, die weder Dev, Test noch Reserve A braucht: zusammen … GB`. Die Prüfungen in
     `src/liniennetz/rig/checks.py` lesen Arbeitsverzeichnis, Cache und Server wie die CLI (`--work`, `--cache`,
     `--server`, gleiche Standardwerte); `uv run python -m liniennetz.rig.checks --help` nennt alle.
6. Strata-Stand prüfen, ohne GPU:
   ```bash
   git -C ~/strata rev-parse HEAD
   git -C ~/strata status --porcelain
   grep -E '^STRATA_WINDOW_MAX_T' ~/strata/build/CMakeCache.txt
   sha256sum ~/strata-packs/packs/qwen4-gsq-iq3xxs/tokenizer/chat_template.jinja
   ls ~/.config/strata/presets
   ```
   Erwartet:
   - Der Commit ist `a72b5ff…`, und `git status --porcelain` gibt nichts aus.
   - `STRATA_WINDOW_MAX_T` ist 64. Bei `auto` oder 16 werden die Lookup-Fenster gekappt. Das ist ohne
     Prompt-Lookup (unten) unkritisch, wird aber im Freeze festgehalten.
   - `chat_template.jinja` hat den SHA-256 `33d8fe1cbc49b3320af4afe54b00b9cb14dbf26745e2284fa601bbf46eb958e0`
     (gepinntes Qwen4-Template). Weicht der Hash ab, erkennt Strata die Familie womöglich nicht als `qwen4`
     und rendert still ein anderes Template. Die Bereitschaftsprüfung fängt das ab (`family`).
   - `~/.config/strata/presets` gibt es nicht. Gespeicherte Tuning-Presets schreibt der Start ohnehin
     nicht mehr um (`STRATA_NO_PRESET=1`).
7. Speichersperre für die PLE-Tabelle (`--ple-io ram`): `ulimit -l` sollte `unlimited` sein. Sonst meldet die
   Engine „was not locked in RAM", und die Bereitschaftsprüfung schlägt fehl. Abhilfe:
   `/etc/security/limits.conf` (`benedikt - memlock unlimited`) und neu anmelden.
8. Für Nachtläufe `tmux` verwenden. Ein abgerissenes SSH sendet sonst SIGHUP an den Server.

## 2. Strata starten und prüfen

Die Liniennetz-Konfiguration `rig/strata-qwen4-liniennetz.json` ist deine
`bundle/strata/strata-qwen4-gsq-262k.json`, alle Pfade und Argumente unverändert, ergänzt um:

| Ergänzung | Wirkung | Warum |
|---|---|---|
| `"drafting": "dflash2"` | DFlash2 ist fest gesetzt | ohne Angabe startet Strata nach einem gescheiterten Start still ohne Drafter oder mit MTP neu |
| `"env": {"STRATA_DETERMINISTIC": "1"}` | feste Kostentabelle statt gemessener Zeiten | gemessene Zeiten machen die Fensterwahl vom Timing abhängig |
| `--suffix-draft 0` | kein Prompt-Lookup, DFlash2 bleibt | die Lookup-Strategie lernt über den ganzen Engine-Prozess, die Ausgabe einer Aufgabe hinge sonst von früheren Aufgaben ab |
| `--conversation-cache-mib 0`, `--conversation-spill-mib 0` | kein Parken von Gesprächen in RAM oder auf SSD | Größe sonst nach freiem RAM, SSD-Stufe sonst an; beides ändert den Lesepfad |
| `--short-read 64` | fester Wert statt kartenabhängigem Standard | Lesepfad |
| `"reasoning_effort": "off"`, `"answer_room": false` | Denken aus, auch wenn eine Anfrage es vergisst | Absicherung; der Client sendet es ohnehin |
| `"tool_markup_retry": false` | kein zweiter Versuch mit „[Strata server]"-Hinweis | Absicherung, falls die Template-Erkennung scheitert |
| `"tool_call_recovery": true`, `"repeat_stop_tokens": 256`, `"undeclared_tool_calls": "text"` | Standardwerte, ausdrücklich festgehalten | stehen damit im eingefrorenen Konfigurations-Hash |
| `"log": …/strata-qwen4-liniennetz.log` | eigenes Engine-Log | trennt die Messung von deiner übrigen Nutzung |

Start in `tmux`:

```bash
rig/start-strata.sh
```

Erwartet: zuerst fünf Zeilen,
```text
Strata:       a72b5ff …
Konfiguration …/rig/strata-qwen4-liniennetz.json, Port 8080
Server-Log    …/liniennetz-rig/logs/server-<Zeit>.log
Engine-Log    …/strata-packs/strata-qwen4-liniennetz.log (ab Byte …)
Bereit?       uv run python -m liniennetz.rig.ready --env …/liniennetz-rig/current-start.env
```
danach die Ausgabe von `server.py`, während die Engine lädt. Bricht das Skript vorher mit Exit-Code 1 ab, nennt die
letzte Zeile den Grund (eine Datei oder `nvidia-smi` fehlt, ein Control-Vector, eine `*.shared-settings.json`, ein
Prozess auf der GPU oder ein belegter Port).

`rig/start-strata.sh` startet `server.py` wie `start.sh qwen4-strata` und unterscheidet sich nur hier:
- Die Umgebung ist leer (`env -i`); gesetzt sind nur die Variablen aus `start.sh` sowie `STRATA_NO_PRESET=1`
  und `STRATA_DEBUG=1`. `STRATA_DEBUG=1` schreibt den Rohtext jeder Antwort ins Server-Log.
- Jeder Start bekommt ein eigenes Server-Log in `~/liniennetz-rig/logs/`. Pfade und Byte-Offsets beider Logs
  stehen in `~/liniennetz-rig/current-start.env`, die Startzeile in `start-command.txt`, die PID von `server.py`
  in `strata.pid`.

Das Skript bricht ab, wenn schon ein Prozess auf der GPU rechnet, der Port belegt ist oder eine
`*.shared-settings.json` neben der Konfiguration liegt. Der Port bleibt 8080 wie in `start.sh`
(`PORT=… rig/start-strata.sh` ändert ihn; dann `--server http://127.0.0.1:…` bei jedem `liniennetz`-Befehl und
`PORT=…` vor `rig/night.sh`).

Sobald die Engine geladen hat (keine feste Zeit; das Laden vom Page-Cache ist schneller), in einem zweiten
`tmux`-Fenster:

```bash
uv run python -m liniennetz.rig.ready --env ~/liniennetz-rig/current-start.env --strict
```

Erwartet: jede Zeile `[OK  ]` und am Ende `BEREIT`. Die Prüfung wartet bis zu 30 min auf `/health` mit
`"loaded": true`. Danach prüft sie:

1. **Familie und Template:** `family` ist `qwen4`, und `/props` enthält die Qwen4-Marker des Chat-Templates.
2. **Engine-Werte aus `/metrics`:**
   - `drafting` ist `dflash2`.
   - `lookup` ist `0`, also läuft kein Prompt-Lookup.
   - `conversation_cache_mib` ist `0`.
   - `cvec` ist `0`, also ist kein Control-Vector geladen.
   - `expert_slots` ist gleich `experts`, also liegen alle Experten im VRAM.
3. **Engine-Log seit dem Start von `server.py`.** Strata startet die Engine auch innerhalb einer Anfrage oder bei
   `POST /load` neu, und jeder Start schreibt zuerst `engine started:`. Diese Zeilen müssen im letzten Start
   stehen:
   - die Startzeile der Engine
   - „deterministic mode ON"
   - „100% VRAM resident"
   - das Aufwärmen der Fenstergrößen
   - der exakte Bit-Plane-LM-Kopf
   - mindestens 256 MiB freies VRAM

   Keine dieser Zeilen darf seit dem Start von `server.py` erscheinen:
   - „is clamped to"
   - „no VRAM for the"
   - „was not locked in RAM"
   - „SSD tier in"
   - ein Neustart ohne Drafter oder mit MTP
4. **Server-Log seit dem Start von `server.py`:** „[strata] drafting: DFlash2 alone" steht drin. Gespeicherte
   Tuning- oder Chat-Einstellungen wurden nicht angewandt.

`[FAIL]` heißt: nicht messen, sondern Abschnitt 12 lesen. `[WARN]` heißt: Eine erwartete Startzeile fehlt.
Die Prüfungen beruhen auf dem Strata-Quellcode, nicht auf einem Lauf. Lies dann die Zeile im Log nach.
Wenn alles andere stimmt, die Abweichung in den Memo-Notizen festhalten und ohne `--strict` weitermachen. Die
Nachtschleife prüft streng (Abschnitt 9); mit einer so hingenommenen Warnung läuft sie nur mit `STRICT=0`.

Gezielt neu laden, ohne `server.py` zu beenden:

```bash
curl -s -w '\nHTTP %{http_code}\n' -X POST -H 'Content-Type: application/json' -d '{}' http://127.0.0.1:8080/load
```

Erwartet: Der Aufruf kehrt erst zurück, wenn die Engine geladen ist (Minuten), letzte Zeile `HTTP 200`. Bei
`HTTP 503` steht der Grund darüber (Abschnitt 12).

## 3. Durchsatz und Werkzeugaufrufe (Plan Step 1–2)

```bash
SERVER_LOG=$(sed -n 's/^SERVER_LOG=//p' ~/liniennetz-rig/current-start.env)   # das Server-Log dieses Starts
before=$(grep -c repaired "$SERVER_LOG")
uv run liniennetz probe-tools
echo "Reparaturen in der Probe: $(( $(grep -c repaired "$SERVER_LOG") - before ))"
```

Erwartet: `Gültige Werkzeugaufrufe (native): 19 von 20` oder mehr, dazu `Tokens pro Sekunde: …` (Spec W1), und
zuletzt `Reparaturen in der Probe: 0` oder eine kleine Zahl.
- **Ein Slot, Abweichung von Spec W1 fürs Memo.** Die Spec vergleicht den Durchsatz mit einem und mit zwei Slots.
  Strata bedient alle Anfragen nacheinander (eine Engine, eine Warteschlange); zwei Slots würden die Fensterformen
  und damit die Dekodierung ändern. Gemessen wird darum nur ein Slot, und alle Läufe nutzen `--workers 1`, das
  `freeze` festhält.
- **Reparaturen.** Strata repariert unsaubere Werkzeugaufrufe, etwa Namensvorsätze oder fehlende
  Schlusstags. Ein reparierter Aufruf zählt in der Probe als gültig. Gezählt wird nur im Server-Log dieses Starts
  und nur, was während der Probe dazukam. Bei mehr als 0 die Zahl in die Memo-Notizen schreiben. Die Reparatur
  wirkt in allen Bedingungen gleich und verfälscht den Vergleich nicht.
- **Weniger als 19 gültig.** Die CLI meldet `Weniger als 19 gültig: …`. Zuerst `family` und Template prüfen
  (Abschnitt 2). Dann `uv run liniennetz --tool-protocol text probe-tools`. Dieses Protokoll gilt dann für alle
  Befehle, die das Modell fragen: `--tool-protocol text` auch bei `maps --kind K3`, `run --split dev`,
  `check-determinism` und `freeze` angeben; die Testläufe übernehmen es aus der Vorregistrierung.

## 4. Aufgaben, Straßennetze und Labels (Plan Step 3–5)

```bash
uv run liniennetz select
git add data/phase0/SHA256SUMS && git commit -m "Aufgabenlisten Phase 0"
uv run liniennetz graphs
uv run liniennetz check-edges
uv run liniennetz labels
uv run liniennetz labels --sample 20
```

Erwartet:
- `select`: Unter `Ausschlüsse je Grund:` die Zahl der Aufgaben ohne Fix-Funktion und mit mehr als 5
  Fix-Funktionen; in der Tabelle `Aufgaben je Split und Repo` die Summenzeile 100, 560, 150 und 150. `select`
  liest die gepinnte SWE-Gym-Revision (Abschnitt 1).
- `graphs`: `Vom Patch geänderte Python-Dateien, die sich parsen lassen:` mindestens 95 %; dazu
  `Bauzeit je Aufgabe: Mittel …, Maximum …` (Ziel der Spec: ein Repo in unter 60 s).
- `check-edges` (Rulings 25 und 41) prüft zwei Repos mit je 100 zufälligen Kanten. Je Repo eine Zeile
  `<repo> (<Aufgabe>): 100 Kanten; Jedi bestätigt 0.52 (52 von 100), widerspricht …, unaufgelöst …; Präzision unter
  aufgelösten Stellen 0.85 (52 von 61)`, jeder Anteil mit seinen Zahlen, und darunter das Urteil des Repos:
  - `Namensgraph behalten: Jedi bestätigt … ≥ 0.80.`
  - `Namensgraph behalten: Präzision unter aufgelösten Stellen … ≥ 0.80 (Jedi bestätigt …); beide Werte ins Memo.`
    Das geht nur mit mindestens 30 aufgelösten Stellen; beide Werte kommen in die Memo-Notizen.
  - `Zu wenig Belege: … von mindestens 30 nötigen aufgelösten Stellen. …`
  - `Präzision unter aufgelösten Stellen … unter 0.80: …`

  Danach `Jedi-Präzision im Mittel: …` (nur der Wert des Plans, kein Urteil) und als letzte Zeile das Gesamturteil.
  **Entschieden wird nach dem Gesamturteil**; der Namensgraph bleibt nur, wenn jedes Repo ihn behält:
  - `Gesamturteil: Namensgraph behalten (2 von 2 Repos).` Weiter.
  - `Gesamturteil: Namensgraph nicht behalten (…; nicht in <repo>). Weiter nach dem Urteil oben.` Für jedes
    genannte Repo nach seinem Urteil:
    - `Zu wenig Belege: …`: die Stichprobe vergrößern, bis das Repo mindestens 30 aufgelöste Stellen hat, etwa
      `uv run liniennetz check-edges --sample 300`, dann nach dem neuen Gesamturteil entscheiden. Bleiben es zu
      wenige, den Jedi-Bau messen wie im nächsten Punkt.
    - `… unter 0.80: … zuerst an einem Checkout zeitlich messen, dann entscheiden.`: Den Jedi-Bau für den
      Checkout der Aufgabe messen, die `check-edges` in Klammern hinter dem Repo nennt:
      ```bash
      uv run python -m liniennetz.rig.checks time-jedi AUFGABE   # Platzhalter: die instance_id aus der Zeile
      ```
      Erwartet: eine Zeile `<repo> (<Aufgabe>): Straßennetz mit Jedi in … s, … Knoten, … Kanten`. Jedis Cache
      landet wie bei der CLI unter `cache/jedi`. Passt diese Zeit mal der Zahl der Checkouts (Abschnitt 1), geteilt
      durch die Prozesse von `--jobs`, in die verfügbare Zeit, dann alle Straßennetze mit Jedi neu bauen:
      `uv run liniennetz graphs --resolver jedi`. Die CLI sagt danach, dass `labels --force` und
      `maps --kind … --force` folgen müssen. Sonst den Namensgraphen behalten und beide Werte in die Memo-Notizen.
      Nach einem Jedi-Neubau `rm -rf cache/jedi` (Abschnitt 1, Punkt 5), wenn kein Befehl mehr läuft.
- `labels`: die Tabelle `Anteil schwerer Fälle je Repo`.
- `labels --sample 20`: Bei mindestens 18 von 20 Dev-Aufgaben stimmen `Einstiege`, `Fix-Funktionen` und `Weg`
  beim Lesen von Issue und Patch. Fehler notieren; bei mehr als 2 Fehlern die Regeln in Task 5 oder 6 nachschärfen
  und den Schritt wiederholen.

Alle Schritte sind fortsetzbar: Vorhandene Ausgaben werden übersprungen, außer mit `--force`.
`--jobs N` setzt die Zahl der Prozesse für `graphs`, `labels` und `maps --kind K1/K4/K4s`.

## 5. Karten und Offline-Vortest (Plan Step 6–7)

Das Kartenbudget von 3.000 Tokens wird mit dem Tokenizer des laufenden Servers gezählt. Bei Strata geschieht
das über `POST /v1/messages/count_tokens`, weil Strata kein `/tokenize` hat. Der Server muss also auch für
K1, K4, K4s und `coverage` laufen.

```bash
uv run liniennetz maps --kind K1
uv run liniennetz maps --kind K4
uv run liniennetz maps --kind K4s
```

**Vor K3: Zählt der Server lange Dateien?** Die K3-Zusammenfassungen zählen jede Datei zuerst ganz (Zeitlimit
60 s je Zählung). Diese Prüfung zählt die drei größten Python-Dateien eines Checkouts je Repo:

```bash
uv run python -m liniennetz.rig.checks long-files
```

Erwartet: eine Zeile je Datei, `<repo> <Datei>: … KiB, … Tokens, … s`, jede in wenigen Sekunden. Endet die Prüfung
mit einem Fehler (Exit-Code 2: Server nicht erreichbar, auch nach 60 s ohne Antwort) oder dauert eine Datei an die
60 s, K3 nicht bauen: Das ist eine Harness-Änderung vor dem Freeze. Dann:

```bash
uv run liniennetz maps --kind K3
uv run liniennetz coverage
```

Erwartet nach jedem `maps` (Ruling 28):
- `Karten K…: N gebaut, M schon vorhanden.` Karten gibt es für alle Aufgaben aus Dev, Test und Reserve A.
- Die Tabelle `| Karte | Karten | ohne Stationen | Stationen (min) | Stationen (Mittel) | Tokens (max) |`:
  - `Tokens (max)` höchstens 3000;
  - `ohne Stationen` bei allen Arten 0. Eine Karte ohne Stationen ist fast K0 (bei K4 und K4s etwa, wenn keine
    andere Aufgabe des Repos sie speisen kann); jede solche Karte vor dem Freeze klären und in den Memo-Notizen
    nennen;
  - die mittleren Stationszahlen von K1, K3 und K4 liegen höchstens 10 % auseinander, sonst die Ursache klären.
- `K1-Quelle: aider …, pagerank …` (Ruling 32). Der Anteil von PageRank unter den **Testaufgaben** zählt; über 5 %
  vor dem Freeze untersuchen. Diese Prüfung zeigt Quelle und Aider-Version je Split, urteilt über den Anteil und
  nennt, warum PageRank einsprang:
  ```bash
  uv run python -m liniennetz.rig.checks k1-sources
  ```
  Erwartet: je Split eine Zeile wie `test: aider 0.86.2 559, pagerank – 1; PageRank 0.2 % (1 von 560)` (`–`: aider
  lieferte keine Rangfolge, `fehlt`: keine Karte), fast überall `aider 0.86.2`; dann
  `PageRank unter den Testaufgaben: … höchstens 5 %.`, sonst `… mehr als 5 %: vor dem Freeze untersuchen`. Eine Zeile
  `Karten mit einer anderen Aider-Version als 0.86.2: …` darf es nicht geben (Ruling 43). Unter
  `Warum PageRank (bis zu 3 Karten):` steht der Fehler aus `data/phase0/maps/K1/build.jsonl`.
- **Alle Karten einmal vor dem Freeze bauen und danach nie neu**, auch nicht mit `--force` (Ruling 40): Aiders
  Rangfolge schwankt von Lauf zu Lauf leicht in der Reihenfolge, und K3 hängt vom Server ab. Der Freeze hält je Split
  (Test, Reserve A) und Kartenart einen SHA-256 der Kartendateien fest; `run` verweigert auf Test und den Reserven
  Karten, die davon abweichen oder erst nach dem Freeze entstanden.
- **K3 je Zeitabschnitt.** K3 wählt die Stationen einmal je Zeitabschnitt (3 je Repo). Hat eine solche Auswahl
  weniger als k Stationen, ist K3 im Nachteil, und „K4 vor K3" wird leichter erfüllt. Prüfen:
  ```bash
  uv run python -m liniennetz.rig.checks k3-selections
  ```
  Erwartet: je Auswahl eine Zeile `<repo>@<commit>: … von k = …`, zuletzt `Auswahlen mit zu wenigen Stationen: 0 von
  …`. Jede Zeile mit `(zu wenige)` in die Memo-Notizen; sind es mehrere, vor dem Freeze klären (Antworten im
  Build-Protokoll `data/phase0/maps/K3/build.jsonl`, Schritt `selection`).
- `coverage`: eine Tabelle mit K1, K3, K4, K4s und K4-Vergangenheit, je mit dem Anteil der Aufgaben und dem Anteil
  der Fix-Funktionen (Ruling 34). Deckt K4 nicht mehr ab als K1, vor den Agentenläufen die Definition der
  Lösungswege prüfen.

K3 fasst jede Datei einmal pro Repo zusammen und braucht die meiste GPU-Zeit dieses Abschnitts.

Endet `maps` mit einem Serverausfall (Exit-Code 2, Zeile `Serverausfall: …`), nach dem Neuladen (Abschnitt 2)
derselbe Befehl ohne `--force`: Er baut die fehlenden Karten. `maps … --force` löscht zuerst alle Karten der Art, bei
K3 samt Zusammenfassungen und Auswahlen (`--force: … gelöscht, sie werden neu gebaut; …`); nach einem Abbruch also ohne
`--force` fortsetzen, mit `--force` beginnt der Bau von vorn.

## 6. Dev-Pilot und Kanarienvogel (Plan Step 8)

1. **Kanarienvogel-Referenz anlegen.** Eine feste Anfrage mit 256 Tokens Prosa, gesendet mit dem Client der Läufe
   (Temperatur 0, Denken aus), dient als Fingerabdruck für Engine, Build und Konfiguration:
   ```bash
   uv run python -m liniennetz.rig.ready --env ~/liniennetz-rig/current-start.env \
     --canary ~/liniennetz-rig/canary.json --write-canary
   ```
2. **Wiederholbarkeit über einen Engine-Neustart.** Die Engine neu laden und den Kanarienvogel vergleichen:
   ```bash
   curl -s -w '\nHTTP %{http_code}\n' -X POST -H 'Content-Type: application/json' -d '{}' http://127.0.0.1:8080/unload
   curl -s -w '\nHTTP %{http_code}\n' -X POST -H 'Content-Type: application/json' -d '{}' http://127.0.0.1:8080/load
   uv run python -m liniennetz.rig.ready --env ~/liniennetz-rig/current-start.env --canary ~/liniennetz-rig/canary.json
   ```
   - Erwartet: Beide `curl` enden mit `HTTP 200`; `/load` kehrt erst zurück, wenn die Engine wieder geladen ist. Die
     Prüfung endet mit `[OK  ] kanarienvogel: gleich der Referenz` und `BEREIT`.
   - Weicht er ab, ist die Engine über Neustarts nicht bitgleich. Die Messung bleibt gültig, weil alle
     Bedingungen gepaart laufen, wird aber verrauschter.
   - In dem Fall in den Memo-Notizen festhalten und die Nachtschleife mit `CANARY=` laufen lassen, also ohne
     Kanarienvogel. Sonst hält sie nach jedem Neustart an.
3. **Pilotlauf:**
   ```bash
   rig/night.sh --split dev --condition all
   uv run liniennetz report --split dev
   ```
   Erwartet:
   - Keine Abstürze; je Bedingung meldet `run` `K…: 100 Läufe (…)`, überwiegend `ok`. Die mittlere Laufzeit pro
     Aufgabe (Spalte `Sekunden (Mittel)` im Bericht) notieren.
   - Hochrechnung der Testläufe: etwa 2.100 Läufe × mittlere Laufzeit. Passt das nicht in zehn Nächte, die
     Streichliste aus Task 15 anwenden: K4s 280 → 140, K0 150 → 75, Dev-Pilot 100 → 50, Determinismus 30 → 15.
   - Liegt K0 unter 10 % Acc@5, zuerst den Harness auf Fehler prüfen. Liegt K0 über 75 %, beim Freeze
     `--primary hard` setzen.
   - Prompts und Format dürfen höchstens zweimal geändert werden, jedes Mal nur anhand von Dev-Protokollen.
   - **Nach einer Änderung:** Einen geänderten Prompt (`src/liniennetz/harness/prompts/system.md`) erkennt `run` am
     Hash und lässt die betroffenen Dev-Läufe selbst neu laufen; also einfach den Pilotlauf oben erneut starten.
     Nach einer Änderung am Harness oder am Kartenformat dagegen einmal von Hand:
     ```bash
     uv run liniennetz run --split dev --condition all --force   # löscht die Dev-Protokolle und startet neu
     ```
     Bricht dieser Lauf ab, ohne `--force` mit `rig/night.sh --split dev --condition all` fortsetzen: `--force` nie
     in einer Wiederholungsschleife, sonst löscht jeder Neustart den Fortschritt wieder. `night.sh` nimmt `--force`
     darum nicht an.
4. **Pilot-Diagnose** aus den Protokollen unter `data/phase0/runs/dev/`:
   ```bash
   uv run python -m liniennetz.rig.checks pilot
   ```
   Erwartet: eine Tabelle `| Bedingung | Läufe | Aufrufe | length | abgeschnitten | Cache leer | Fehler: | llm_error |`
   mit einer Zeile je Bedingung, `Läufe` 100 je Bedingung; eine Zeile, die ein laufender Lauf gerade schreibt, zählt
   nicht. Die Spalten:
   - `length`: Aufrufe mit `finish_reason` `length`, also am Limit von 1.024 Tokens je Aufruf abgeschnitten, auch
     bei `antworte`. Mehr als vereinzelt: Antworten zu lang; vor dem Freeze klären (zählt als Format-Änderung).
   - `abgeschnitten`: davon die Aufrufe, bei denen Strata einen angefangenen Werkzeugaufruf verwarf
     (`strata_unread_tool_markup` mit `cut_off`). Das zählt als Formatfehler, in allen Bedingungen gleich.
   - `Cache leer`: Schritte nach dem ersten mit `cached_tokens` 0. Der Cache ging verloren (Neustart oder Fehler).
     Ein paar Fälle sind normal, viele nicht.
   - `Fehler:`: Werkzeug-Antworten mit einer Zeile, die mit `Fehler:` beginnt. Gezählt wird jede Zeile, nicht nur
     die erste: Nach Teilfunden von Jedi steht `Fehler: Jedi-Suche fehlgeschlagen: …` hinter den Fundstellen.
   - `llm_error`: gescheiterte Aufrufe mit HTTP 400 oder 500; drei in Folge beenden einen Lauf mit Status `error`.

   **503-Antworten** stehen in keinem JSONL-Protokoll: Ein 503 ist ein Serverausfall, `run` löscht das unfertige
   Protokoll der Aufgabe und endet mit Exit-Code 2. Gezählt werden sie im Protokoll von `night.sh`, nicht im
   Server-Log (Strata schreibt kein Zugriffsprotokoll):
   ```bash
   grep -h -A1 '^Serverausfall:' ~/liniennetz-rig/logs/run-*.log | grep -c 'HTTP 503'
   ```

## 7. Determinismus (Plan Step 9)

```bash
uv run liniennetz check-determinism --n 30
```

Erwartet: `Übereinstimmung von K0 auf 30 Dev-Aufgaben: …` mindestens 0.90. Darunter den Wert in den Memo-Notizen
festhalten; die Messung bleibt gültig, wird aber verrauschter. Qwen4 reagiert ungewöhnlich empfindlich auf numerische
Unterschiede (`QWEN4.md`). Mit `--suffix-draft 0` und festen Kosten sollte die Übereinstimmung hoch sein. Endet der
Befehl mit einem Serverausfall (Exit-Code 2), nach dem Neuladen derselbe Befehl: Er setzt fort.

## 8. Einfrieren (Plan Step 10)

1. Offene Änderungen committen, bis `git status --short` leer ist (auch die Änderungen unter `docs/superpowers/`).
   `freeze` verweigert sonst den Start.
2. Bei laufendem und geprüftem Server aufzeichnen, womit gemessen wird:
   ```bash
   uv run python -m liniennetz.rig.ready --env ~/liniennetz-rig/current-start.env --record ~/liniennetz-rig/record
   rig/record.sh ~/liniennetz-rig/record
   cat ~/liniennetz-rig/record/chat-template-check.txt
   ```
   Das ergibt:
   - Strata-Commit und -Status, SHA-256 des Engine-Binarys, CMake-Flags und `nvcc`
   - die Pakete beider Python-Umgebungen
   - `nvidia-smi -q` und Systemangaben
   - die Hashes der Tokenizer-Dateien des Packs und den `pre`-Wert
   - Startbefehl und Umgebung von Server und Engine
   - die Antworten von `/health`, `/props` und `/metrics` sowie die Startzeile der Engine

   Erwartet: `rig/record.sh` listet die Dateien in `~/liniennetz-rig/record`, und `chat-template-check.txt` sagt
   `chat_template.jinja = gepinntes Qwen4-Template (33d8fe1cbc49…)`. Steht dort `ABWEICHUNG: …`, nicht einfrieren:
   Das Pack hat nicht das gepinnte Qwen4-Template (Abschnitt 1, Punkt 6), und alles, was das Modell seither
   beantwortet hat, lief womöglich mit einem anderen Template. Das gepinnte Template wiederherstellen, Strata neu
   starten und prüfen (Abschnitt 2), dann die Schritte neu, die das Modell fragen: Probe (Abschnitt 3), K3 samt
   Abdeckung (`maps --kind K3 --force`, `coverage --force`, Abschnitt 5), Dev-Pilot
   (`run --split dev --condition all --force`, Abschnitt 6) und Determinismus (`check-determinism --force`,
   Abschnitt 7); danach erneut aufzeichnen.

   Danach nichts mehr in `~/liniennetz-rig/record` ändern: `freeze` hasht das Verzeichnis.
3. Einfrieren:
   ```bash
   uv run liniennetz freeze \
     --gguf ~/strata-packs/trunk/Qwen4-35B-A3B-GSQ-RCO-IQ3_XXS-trunk40.gguf \
     --gguf ~/strata-packs/packs/qwen4-gsq-iq3xxs \
     --gguf ~/eml-seminar/gguf/qwen4/UD-IQ4_XS/Qwen4-35B-A3B-UD-IQ4_XS-00002-of-00002.gguf \
     --gguf ~/strata-packs/dl/expert-profile-40x256.bin \
     --gguf ~/strata-packs/dl/dflash2-q4_0-sel4.pack \
     --gguf ~/strata/terminal/data/draft_vocab.bin \
     --engine-config rig/strata-qwen4-liniennetz.json \
     --attach ~/liniennetz-rig/record \
     --server-cmd "rig/start-strata.sh (Strata $(git -C ~/strata rev-parse --short HEAD))" \
     --workers 1
   git add data/phase0/preregistration.md && git commit -m "Vorregistrierung Phase 0"
   ```
   Erwartet: `SHA-256 der Modelldateien und Anhänge wird berechnet; …`, nach einigen Minuten
   `Vorregistrierung geschrieben: data/phase0/preregistration.md` und
   `Jetzt committen: git add data/phase0/preregistration.md && git commit -m "Vorregistrierung Phase 0"`, was die
   letzte Zeile des Blocks tut. Danach ist `git status --short` leer.
   - `freeze` hasht jede Datei und jedes Verzeichnis (`--gguf` mehrfach; das dauert Minuten). Das Pack-Verzeichnis
     enthält auch den Tokenizer und das Chat-Template. Mit `--primary hard` freezen, falls der Dev-Pilot das ergab
     (Abschnitt 6); mit `--tool-protocol text`, falls die Probe das ergab (Abschnitt 3).
   - Eingefroren werden außerdem: Git-Commit, Prompt-Hash, die Hashes der Listen von Test und Reserven,
     `server_version` und `server_model_path` aus `/props`, `reasoning_effort`, der Tokenzähler
     (`server …/v1/messages/count_tokens`), das Werkzeugprotokoll, `workers`, `swe_gym_revision` und je Split und
     Kartenart ein SHA-256 der Karten von Test und Reserve A (`test_maps_K1_sha256` usw., Ruling 40). Also erst
     einfrieren, wenn alle Karten gebaut sind (Abschnitt 5).
   - PLE-Tabelle: Deine Konfiguration nutzt Shard 2 von UD-IQ4_XS als `--ple-gguf`. Das Strata-README lädt für
     GSQ-RCO eine eigene ngram-Datei. Eingefroren wird, was die Konfiguration nutzt; die Frage gehört in die
     Memo-Notizen, falls sie noch offen ist.
4. Ab hier bis zum Ende von Abschnitt 10 ändert sich nichts mehr: keine Datei im Repo, auch nicht unter `docs/`
   (also weder Code, Prompts, Konfiguration noch Startskript), keine Liste unter `data/phase0/` und nichts an Strata.
   Notizen kommen in die Memo-Notizen außerhalb des Repos (Abschnitt 0); `docs/g0-memo.md` entsteht erst in
   Abschnitt 11. `run` verweigert auf `test` und den Reserven den Start (Exit-Code 1) in diesen Fällen:
   - das Repo hat uncommittete Änderungen, auch eine neue Datei (`Start verweigert: Uncommittete Änderungen (…).
     Nach dem Freeze ändert sich im Repo nichts mehr: die Änderung zurücknehmen oder beiseitelegen …`);
   - Dateien außerhalb von `data/phase0/` haben sich seit dem eingefrorenen Commit geändert, auch durch einen
     Commit (`Start verweigert: … seit dem eingefrorenen Commit … geändert. Nach dem Freeze …`);
   - nur die Vorregistrierung aus Punkt 3 ist noch nicht committet (`Start verweigert: Die Vorregistrierung
     data/phase0/preregistration.md ist nicht committet. …`);
   - die Split-Datei hat einen anderen Hash;
   - eine Option widerspricht den eingefrorenen Werten (`--tool-protocol`, `--reasoning-effort`, `--workers`) oder
     der Tokenzähler einem anderen Endpunkt;
   - die Karten einer Bedingung weichen von den eingefrorenen ab oder entstanden nach dem Freeze
     (`Die Karten … von test weichen vom Freeze ab …`, `… keinen SHA-256 der Karten … von test`);
   - im Ordner liegen Protokolle eines früheren Freezes oder eines anderen Prompts, oder `--force` ist gesetzt.

   In den ersten beiden Fällen weder committen noch neu einfrieren: Ein neuer Freeze startet alle Läufe auf Test und
   den Reserven von vorn. Neu eingefroren wird nur nach einem Fehler im Harness (Abschnitt 9). Die Änderung
   stattdessen beiseitelegen, bis Abschnitt 10 fertig ist, wie die Meldung sagt:
   ```bash
   # Commits seit der Vorregistrierung zurücknehmen; ihr Inhalt bleibt als Änderung erhalten
   git reset --soft "$(git log -n 1 --format=%H -- data/phase0/preregistration.md)"
   git stash -u          # legt alle Änderungen beiseite, auch neue Dateien
   git status --short    # muss leer sein
   ```
   Dann `rig/night.sh` mit denselben Optionen neu starten; die fertigen Läufe bleiben gültig. `git stash -u` lässt
   die von Git ignorierten Ordner `data/phase0/` und `cache/` unberührt. In Abschnitt 11 holt `git stash pop` die
   Änderung zurück.

   **Ausnahme: die Vorregistrierung selbst.** Nennt die Meldung nur `data/phase0/preregistration.md` (`Die
   Vorregistrierung … ist nicht committet`), fehlt nur der Commit aus Punkt 3, etwa nach `freeze --force` wegen eines
   Fehlers im Harness. Dann nicht beiseitelegen, denn das nähme den Freeze zurück (nach einem Harness-Fix liefen die
   Testläufe sonst unter dem alten Freeze mit dem bekannten Fehler weiter), sondern committen, wie die Meldung sagt:
   `git add data/phase0/preregistration.md && git commit -m "Vorregistrierung Phase 0"`.

## 9. Testläufe (Plan Step 11)

Bis zum Ende von Abschnitt 10 ändert sich nichts im Repo, auch nicht unter `docs/` (Abschnitt 8, Punkt 4). Notizen
kommen nur in `~/liniennetz-rig/memo-notizen.md`. Sonst verweigert `run` den Start, und `rig/night.sh` hält an.

```bash
uv run liniennetz run --split test --condition all --limit 50
```

Den Lauf kurz auf Abstürze prüfen. Ergebnisse nicht ansehen; abgestimmt wird nichts mehr. Dann in `tmux`,
über eine oder mehrere Nächte:

```bash
rig/night.sh --split test --condition all
```

`rig/night.sh` arbeitet so:
1. Bereitschaftsprüfung, streng (`--strict`) und mit Kanarienvogel, dann `liniennetz run` bis zum Ende.
2. Wiederholt wird nur nach einem Serverausfall: `run` endet mit Exit-Code 2 und gibt zuerst die Zeile
   `Serverausfall: Lauf abgebrochen; ein neuer Start setzt fort.` aus, darunter die Ursache. So meldet die CLI jeden
   Ausfall: Server nicht erreichbar, Engine nicht geladen, Engine während einer Aufgabe neu gestartet (der
   Engine-Zähler `gen` hat sich geändert) und Tokenzähler nicht erreichbar.
3. Dann lädt die Schleife die Engine neu (`POST /load`). Läuft `server.py` nicht mehr, startet sie es neu
   (`rig/start-strata.sh --background`).
4. Danach prüft sie erneut, wieder streng, und setzt fort. `run` löscht unfertige Protokolle und wiederholt diese
   Aufgaben. Fehlt nach dem Neustart etwa `deterministic mode ON` oder der exakte Bit-Plane-LM-Kopf (beides ändert
   die Dekodierung), ist das eine Warnung, und die Schleife hält an (Exit-Code 4; Ruling 48).
5. Jeder andere Ausgang hält die Schleife an: eine Verweigerung (Exit-Code 1, die Meldung sagt warum) und eine 2 ohne
   die Zeile `Serverausfall:` (falsche Optionen). Nach mehr als 3 Ausfällen in Folge, zwischen denen kein Lauf fertig
   wurde, hält sie ebenfalls an (`MAX_RESTARTS`, Exit-Code 3); dann das Engine-Log lesen. Ein Versuch, der einen Lauf
   beendet, setzt diesen Zähler zurück, so dass vereinzelte Ausfälle über mehrere Nächte die Schleife nicht anhalten
   (Ruling 48). Fertig heißt: Das Protokoll des Laufs unter `data/phase0/runs/` hat ein Ergebnis. `--force` und
   `--server` nimmt sie nicht an, auch nicht abgekürzt wie `--forc` (Port über `PORT`).

`STRICT=0 rig/night.sh …` prüft nur auf `[FAIL]`, etwa nach einer in Abschnitt 2 bewusst hingenommenen Warnung; dann
morgens die Warnungen lesen (unten). Alle Ausgaben stehen in `~/liniennetz-rig/logs/run-*.log`.

Morgens prüfen; die Zahlen in die Memo-Notizen schreiben, nicht ins Repo, sonst nichts ansehen. Die Befehle zählen
Zeilen in den Logs, Aufgaben nennen sie nicht:

```bash
LOGS="$HOME/strata-packs/strata-qwen4-liniennetz.log $HOME/liniennetz-rig/logs/server-*.log"
for p in "non-finite" 'ended as "length"' "repaired" "shortened to" "the engine had stopped" "starting again" \
         "400 invalid request" "400 malformed" "500 internal error" "no VRAM for the"; do
  printf '%-26s %s\n' "$p" "$(cat $LOGS | grep -c -- "$p")"
done
grep -h -A1 '^Serverausfall:' ~/liniennetz-rig/logs/run-*.log   # jeder Ausfall mit seiner Ursache
grep -hE '^\[(WARN|FAIL)\]' ~/liniennetz-rig/logs/run-*.log      # Warnungen und Fehler der Bereitschaftsprüfungen
```

Erwartet (die Zählungen laufen über alle Nächte, also mit der Vornacht vergleichen):
- `non-finite`, `shortened to` und `no VRAM for the`: 0. Strata kürzt nie den Prompt, nur `max_tokens`, und das
  erst, wenn Prompt und `max_tokens` nicht in die 262k Tokens Kontext passen.
- `the engine had stopped` und `starting again`: 0, außer nach einem Ausfall (Zeilen `Serverausfall:`).
- `ended as "length"` und `repaired`: etwa so häufig je Lauf wie im Dev-Pilot (Spalte `length`, Abschnitt 6) und in
  der Probe (Abschnitt 3).
- `400 invalid request`, `400 malformed` und `500 internal error`: 0 oder vereinzelt. Jede ist ein `llm_error` eines
  Laufs; drei in Folge beenden ihn mit Status `error`. Mehr als vereinzelt: Engine-Log lesen.
- `Serverausfall:`: je Ausfall die Meldung und darunter ihre Ursache.
- `[WARN]` und `[FAIL]`: keine Zeile, außer die Schleife hat danach angehalten (Abschnitt 12). Mit `STRICT=0` jede
  Warnung in die Memo-Notizen (Abschnitt 11, Engine-Details).

Am Ende: Ergebnisse für 560 Aufgaben bei K1, K3 und K4, 150 bei K0 und 280 bei K4s (`K…: N Läufe (…)` von `run`).

**Fehler im Harness.** Nur dafür wird neu eingefroren. Zeigt sich ein Fehler im Harness, wird er behoben und
committet, dann neu eingefroren (Abschnitt 8 mit `freeze --force`, neue Vorregistrierung committen), und alle
Testläufe starten von vorn. Betrifft der Fehler die Karten, werden sie vor dem neuen Freeze neu gebaut
(`maps --kind … --force`). Die Änderung kommt in die Memo-Notizen. `run` verweigert danach die alten Protokolle und
nennt den Befehl, mit dem man ihren Ordner beiseitelegt; das gilt für `runs/test` und für jeden Reserve-Ordner, in
dem schon Läufe liegen:

```bash
mv data/phase0/runs/test data/phase0/runs/test-alt   # ebenso data/phase0/runs/reserve_a, falls vorhanden
```

## 10. Auswerten und entscheiden (Plan Step 12)

```bash
uv run liniennetz report --split test
```

Erwartet: Urteil `weiter`, `weiter-angepasst`, `grauzone` oder `stopp` (`- Urteil: **…**`) in
`data/phase0/report.md`. Das Repo bleibt unverändert, bis das Urteil feststeht: Bei `grauzone` folgen noch
Reserve-A-Läufe, und `run` verweigert sie nach jeder Änderung im Repo (Abschnitt 8, Punkt 4).

Bei `grauzone`:

```bash
rig/night.sh --split reserve_a --condition K1
rig/night.sh --split reserve_a --condition K3
rig/night.sh --split reserve_a --condition K4
uv run liniennetz report --split test --with-reserve
```

Erwartet: Jeder Aufruf von `rig/night.sh` endet mit `K1: 150 Läufe (…)` (K3, K4 ebenso) und `Lauf vollständig`;
der Bericht nennt `- splits: test+reserve_a` und ein Urteil. Dann wird einmal mit allen Daten entschieden. Lautet das
Urteil wieder `grauzone`, gilt `stopp`.

## 11. G0-Memo (Plan Step 13)

Wurde nach dem Freeze etwas beiseitegelegt (Abschnitt 8, Punkt 4), zuerst das zurückholen, noch bevor
`docs/g0-memo.md` existiert: Liegt dort schon ein Memo, scheitert `git stash pop` an einer beiseitegelegten Fassung
(der Stash bleibt dann erhalten).

```bash
git stash list   # ein Eintrag je Beiseitelegen; ein pop holt nur den jüngsten
git stash pop    # so oft wie Einträge aus Abschnitt 8
```

Erst jetzt, nach Abschnitt 10, `docs/g0-memo.md` anlegen, aus den Memo-Notizen
(`~/liniennetz-rig/memo-notizen.md`). Das Memo hat höchstens zwei Seiten:
- Ergebnistabelle aus `report.md`, Urteil mit Begründung.
- Abdeckung (Abschnitt 5) und Auffälligkeiten aus Labels (Abschnitt 4) und Dev-Pilot (Abschnitt 6).
- Determinismus (Abschnitt 7) und Kanarienvogel (Abschnitt 6).
- Ergebnis von K4s.
- Abweichungen vom Plan: ein Slot statt des Vergleichs mit zwei (Abschnitt 3), gegebenenfalls Textprotokoll,
  `--primary hard`, Jedi-Werte aus `check-edges`, K1-Aufgaben mit PageRank, K3-Auswahlen mit zu wenigen Stationen.
- Engine-Details: Strata-Commit; Reparaturen von Werkzeugaufrufen; Ausfälle und Neustarts; Warnungen der
  Bereitschaftsprüfung; die PLE-Frage.
- Nächster Schritt nach Abschnitt „Entscheidungspunkte" der Spec. Phase 1 (Training des Graph-Transformers)
  beginnt nur bei `weiter` oder `weiter-angepasst`.

```bash
git add docs/g0-memo.md && git commit -m "G0-Memo"
```

## 12. Fehlersuche

| Symptom | Wahrscheinliche Ursache | Was tun |
|---|---|---|
| Verbindung abgelehnt direkt nach dem Start | Engine lädt noch (Strata öffnet den Port erst nach READY) | warten; die Bereitschaftsprüfung wartet bis zu 30 min |
| `/health` zeigt `"loaded": false` | Engine tot | `POST /load` wie in Abschnitt 2; Ende des Engine-Logs lesen |
| 503 „stopped 3 times in 10 minutes" | Absturzschleife | Ursache im Engine-Log beheben, `server.py` neu starten |
| Start bricht nach Speichermangel ab | VRAM zu knapp oder ein anderer GPU-Prozess | GPU freimachen; `--max-context` senken (98.304 reicht für 64k + 1k), nicht den Experten-Cache |
| `[FAIL] family` | `chat_template.jinja` im Pack fehlt oder ist nicht das Qwen4-Template | Hash prüfen (Abschnitt 1); vor dem Freeze beheben |
| `[FAIL] engine.drafting` oder Warnung „DFlash2 alone" fehlt | GGUF-Kopf nicht erkannt (`--native` relativ zu `cwd`), `nvidia-smi` nicht im `PATH` (8 s Timeout) oder Backend nicht `cuda` | `PATH` in `start-strata.sh` prüfen, `nvidia-smi` von Hand aufrufen; vor dem Freeze beheben |
| `[FAIL] engine.lookup` | `--suffix-draft 0` fehlt in den wirksamen Argumenten | Konfiguration prüfen, `engine started:`-Zeile im Engine-Log lesen |
| `[FAIL] … is clamped to` | Build mit 16 Zeilen pro Fenster | festhalten; neu bauen mit `-DSTRATA_WINDOW_MAX_T=64` nur vor dem Freeze |
| `[FAIL] … was not locked in RAM` | memlock-Limit zu niedrig | Abschnitt 1, Punkt 7 |
| `[FAIL] engine-log: freies VRAM` | weniger als 256 MiB frei | Desktop-Last senken oder `--max-context` senken |
| `[FAIL] kanarienvogel` nach einem Neustart | Engine nicht bitgleich über Neustarts, oder Build oder Konfiguration geändert | Startzeile und `/metrics` mit dem Freeze vergleichen; ist nichts geändert, Abschnitt 6, Punkt 2 |
| 400 mit Engine-Meldung mitten im Lauf | Engine-Fehler kurz vor dem Ende des Prozesses | `run` erkennt den Neustart am Ende der Aufgabe (Engine-Zähler) und wiederholt sie |
| `run` endet mit Exit-Code 2 ohne die Zeile `Serverausfall:` | Tippfehler in den Optionen (argparse nutzt auch Exit-Code 2) | Befehl prüfen; `rig/night.sh` hält in diesem Fall an |
| `rig/night.sh` hält mit `Server nicht bereit` oder `Bereitschaftsprüfung nach dem Neustart gescheitert` an (Exit-Code 4) | eine Zeile `[FAIL]`, oder, da die Schleife streng prüft, `[WARN]` (Ruling 48) | die Zeile in `~/liniennetz-rig/logs/run-*.log` lesen; nach einem Neustart fehlt etwa `deterministic mode ON` oder der exakte LM-Kopf: Engine neu laden und prüfen (Abschnitt 2). Nur eine in Abschnitt 2 bewusst hingenommene Warnung: `STRICT=0 rig/night.sh …` |
| `rig/night.sh` hält mit `mehr als 3 Ausfälle ohne fertigen Lauf dazwischen` an (Exit-Code 3) | die Engine fällt immer wieder aus, ohne dass ein Lauf fertig wird, etwa an derselben Aufgabe | Engine-Log lesen, Ursache beheben, dann `rig/night.sh` mit denselben Optionen neu starten |
| `run` verweigert nach dem Freeze mit `Uncommittete Änderungen …` oder `… seit dem eingefrorenen Commit … geändert. Nach dem Freeze ändert sich im Repo nichts mehr …` | Im Repo hat sich seit dem Freeze etwas geändert, etwa ein neues oder committetes `docs/g0-memo.md` | Nicht neu einfrieren und nicht committen: Ein neuer Freeze startet alle Läufe auf Test und den Reserven von vorn. Die Änderung beiseitelegen (`git reset --soft …`, `git stash -u`; Abschnitt 8, Punkt 4), bis `git status --short` leer ist, dann `rig/night.sh` neu starten |
| `run` verweigert mit `Die Vorregistrierung data/phase0/preregistration.md ist nicht committet` | Nach `freeze` fehlt nur ihr Commit (Abschnitt 8, Punkt 3), etwa nach `freeze --force` wegen eines Fehlers im Harness | Nicht beiseitelegen, das nähme den Freeze zurück, sondern committen: `git add data/phase0/preregistration.md && git commit -m "Vorregistrierung Phase 0"`; nach einem neuen Freeze danach die alten Protokolle beiseitelegen, wie `run` sagt (Abschnitt 9) |
| `run` endet mit Exit-Code 1 | Verweigerung: fehlende Eingaben, Abweichung vom Freeze, alte Protokolle | Meldung lesen; sie nennt den nächsten Schritt (bei einer Änderung im Repo nach dem Freeze gilt die Zeile darüber) |
| `maps --kind K1` verweigert mit `Karten K1 verweigert: …` | aider fehlt, hat einen anderen Interpreter-Start oder eine andere Version als 0.86.2 (Ruling 43) | Abschnitt 1, Punkt 3, dann `maps --kind K1` neu starten |
| `K1-Quelle` zeigt PageRank | aider scheitert an einzelnen Aufgaben, etwa am Checkout | `uv run python -m liniennetz.rig.checks k1-sources` nennt den Grund (Feld `error` in `data/phase0/maps/K1/build.jsonl`) |
| `run` verweigert mit `Die Karten … weichen vom Freeze ab` oder `… keinen SHA-256 der Karten …` | Karten nach dem Freeze neu gebaut (Ruling 40) | die eingefrorenen Karten zurückholen; sonst neu einfrieren, dann starten alle Testläufe von vorn |

## 13. Ausweichweg llama.cpp

Nur vor dem Freeze, wenn Strata die Werkzeugprobe in beiden Protokollen nicht besteht oder im Dev-Pilot
wiederholt abstürzt.

1. Server in einer Neustartschleife, im Bundle-Verzeichnis. `QWEN4_SAMPLING=default` entfernt die serverseitige
   `--presence-penalty 1.5`; der Client sendet ohnehin Penalties von 0, Temperatur 0 und Denken aus:
   ```bash
   while true; do QWEN4_SAMPLING=default ./start.sh qwen4; sleep 5; done
   ```
2. Bereitschaft: `uv run python -m liniennetz.rig.ready`. Ohne `--env` gibt es nur die allgemeinen Prüfungen; bei
   llama-server ist das nur `/health`. Den Kontext je Slot (Plan Step 1: 64k je Slot) daher von Hand prüfen:
   ```bash
   curl -s http://127.0.0.1:8080/props | python3 -m json.tool | grep -E '"(n_ctx|total_slots)"'
   ```
   Erwartet: `"n_ctx": 65536` oder mehr (aus `default_generation_settings`) und `"total_slots": 1`. Sonst nicht
   messen, sondern llama-server mit einem Slot und mindestens 65.536 Tokens Kontext je Slot starten (`-c` geteilt
   durch `--parallel`).
3. Der Tokenzähler nutzt automatisch `/tokenize`.
4. Kanarienvogel neu anlegen, mit eigener Datei:
   `uv run python -m liniennetz.rig.ready --canary ~/liniennetz-rig/canary-llama.json --write-canary`.
5. Nachtläufe mit `ENGINE=llama CANARY=~/liniennetz-rig/canary-llama.json rig/night.sh …`. Nach einem Ausfall
   wartet die Schleife `RESTART_WAIT` Sekunden (Standard 120), bis die Startschleife llama-server neu gestartet hat.
6. Alle Schritte ab Abschnitt 3 laufen auf llama.cpp neu: Werkzeugprobe; alle Karten mit `maps --kind … --force`
   (das Budget zählt nun `/tokenize`, und K3 fragt das Modell); `coverage --force`; der Dev-Pilot mit
   `run --split dev --condition all --force`; `check-determinism --force`.
7. `freeze --gguf <beide UD-IQ4_XS-Shards> --server-cmd "QWEN4_SAMPLING=default ./start.sh qwen4" --workers 1`
   (Abschnitt 8 ohne `--engine-config` und `rig/record.sh`; `--attach` mit der Aufzeichnung von
   `ready --record` ist möglich).

## 14. Belege aus dem Strata-Quellcode

Geprüft wurde Commit `a72b5ff` (alesha-pro/Strata), nur gelesen, nicht ausgeführt. Die wichtigsten Stellen:

**Dekodierung und Determinismus**
- Temperatur 0 ist Greedy. Entwürfe werden nur bei exakter Übereinstimmung übernommen (`generate.cpp:20082`,
  `generate.cpp:24431`).
- Ohne `temperature` gilt die Modellkarte mit 0,7, und Strata sampelt (`server.py:6469-6476`, `server.py:1588`).
- Die Fenster des Prompt-Lookups hängen von gemessenen Zeiten und einer prozessweit lernenden Strategie ab
  (`generate.cpp:17273`, `draft_policy.cpp:647`).
- Die Fenster von DFlash2 hängen nur an den Entwurfswahrscheinlichkeiten (`generate.cpp:24104-24111`).
- Der deterministische Modus setzt eine feste Kostentabelle (`generate.cpp:3963-3990`).

**Konfiguration, Cache und Engine-Start**
- Der Gesprächs-Cache wird nach freiem RAM bemessen, die SSD-Stufe ist ab Werk an (`generate.cpp:1134-1160`).
- Ohne `"drafting"` startet Strata nach einem Fehlstart ohne Drafter oder mit MTP neu (`server.py:1031-1054`).
- Die Familie wird nur über das Template erkannt (`qwen4_kind.py:36-42`, `server.py:10247-10261`).
- Den Engine-Zähler zeigt `/metrics` unter `engine.gen` (`server.py:1099`, `server.py:5818-5821`), die
  Startzeit des Servers `/v1/status` unter `started` (`server.py:5913`).
- Jeder Engine-Start schreibt zuerst `engine started: …` ins Engine-Log, dann startet die Engine
  (`server.py:942`, `server.py:961`).

**API**
- Es gibt kein `/tokenize`. Gezählt wird mit `POST /v1/messages/count_tokens` (`server.py:8508`,
  `server.py:9209-9216`).
- Der Tokenizer-Ordner des Packs hat ein eigenes Format, kein Hugging-Face-Format
  (`terminal/tools/strata_tokenizer.py:629-652`).
- Eine tote Engine startet innerhalb der nächsten Anfrage neu. Darum wiederholt der Client nie selbst
  (`server.py:8885`, `server.py:5435`).
- Ausfälle kommen als HTTP 503 (`server.py:8547-8550`).
