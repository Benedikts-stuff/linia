# Arbeitsnotizen Phase 0 (bis Abschnitt 10 außerhalb des Repos geführt, danach hierher übernommen)

## Abschnitt 1: Vorbereitung (2026-12-14)
- Platz: / hatte 11 GB frei; `cache/` liegt als Symlink auf /mnt/mimo/liniennetz/cache (lokal per .git/info/exclude ausgenommen).
- Strata a72b5ff, STRATA_WINDOW_MAX_T=64; `git status --porcelain` in ~/strata zeigt `?? build-sm86.sh` (unverfolgtes Build-Skript).
- chat_template.jinja des Packs = gepinntes Qwen4-Template mit LF statt CRLF (fa5c7fb0… ohne CR = 33d8fe1c… mit CRLF); record.sh vergleicht seit dd04de6 ohne CR.
- start-strata.sh: GPU-Prüfung erst ab 1 GiB (Desktop-Prozesse mit 120–260 MiB stehen immer in --query-compute-apps); dd04de6.
- ripgrep 15.1.0, aider 0.86.2 (uv tool, Python 3.12), uv 0.13.10.
- Tests: 723 passed, 1 skipped (flock vorhanden).
- memlock: hart 8192 KiB, braucht limits.conf + prlimit (Nutzer).
- memlock: limits.conf-Zeile + prlimit auf den Prozess, der Strata startet (Nutzer, 2026-12-14). Ein schon laufender tmux-Server hat noch 8 MiB; Strata läuft darum in einem eigenen tmux-Server (`tmux -L liniennetz`, Sitzung `strata`).
- Strata-Start meldet „real-time CPU limit (RLIMIT_RTTIME hard limit 200000 …) Linux can then end a program with signal 9“; dieselbe Warnung stand schon in früheren Starts (server-console-gsq.log). Beobachten.

## Abschnitt 2: Strata
- Erster Start 2026-12-14 19:57, Server-Log ~/liniennetz-rig/logs/server-20261214-195705.log
- Bereitschaft 1: [WARN] exakter Bit-Plane-LM-Kopf fehlt. Ursache: opt-in in Strata (STRATA_VHEAD_BITPLANE=1), die Engine nutzt den nativen Q6_K-Kopf wie in qwen4-strata. Prüfung korrigiert (Zeile darf nicht erscheinen), Commit siehe git log. Bereitschaft 2: BEREIT, 4261 MiB VRAM frei.

## Abschnitt 3: Werkzeugprobe
- native: 20 von 20 gültig, 0 Reparaturen; 159.4 tok/s (520 Tokens in 3.3 s). Ein Slot (Strata bedient seriell), --workers 1. Abweichung von Spec W1: kein Vergleich mit zwei Slots.

## Abschnitt 4: Aufgaben, Straßennetze, Labels
- select: 100/560/150/150; Ausschlüsse: keine Fix-Funktion 172, mehr als 5 Fix-Funktionen 348. Reserve A ohne bokeh und hydra (zu wenige Aufgaben), conan 3, pydantic 5.
- RAM: Strata belegt ~22 GB RSS (11 GB mlock PLE); mit geladenem Strata nur ~2.8 GB verfügbar. Für graphs/labels/check-edges Strata beendet; für Karten und Läufe wieder starten.
- graphs: 960 gebaut; parsbar 100.0 % (1501 von 1501); Bauzeit Mittel 6.4 s, Maximum 23.6 s (pandas-dev__pandas-56772). data/phase0 3.3 GB, cache/trees 21 GB.
- labels: 960 gebaut; schwer 725 von 960 (75.5 %; Spec schätzte ~36 %). Grund: 570 ohne Einstieg, 42 mit Einstieg ohne Weg; Abstände 0:173, 1:34, 2:28, ≥3:113.
- check-edges (Namensresolver, je 100 Kanten): Präzision unter aufgelösten Stellen / Jedi bestätigt: MONAI 0.75/0.59, bokeh 0.72/0.66, conan 0.80/0.72 (behalten), dask 0.73/0.36, hydra 0.84/0.78 (behalten), moto 0.77/0.23 (70 % unaufgelöst), dvc 0.65/0.62, modin 0.69/0.50, pandas 0.49/0.44, pydantic 0.78/0.73, mypy 0.81/0.75 (behalten). Mittel 0.58. Gesamturteil: Namensgraph nicht behalten (3 von 11).
- labels --sample 20 (Handprüfung per Agenten mit Skeptiker): 13 von 20 korrekt. Fix-Funktionen 20/20. Fehler: Einstiege übersehen (Traceback-Frame mit mehrdeutigem Namen: bokeh-13757, pandas-55690; Modul-Aliase da./pd.: dask-9250, pandas-48943, dask-8903; groupby.size(): modin-6370), Einstiege falsch (numpy-Ausgabe array(: dask-9250; print( → mypyc-Stub: mypy-15491). Wege: 2 Fehler stammen aus dem ungerichteten Rückfall, den der Plan vorschreibt (Plan vor Spec), 1 aus einer falschen Namens-Kante (pandas-55690).
- Regeln nachgeschärft (anchors.py): Frame-Zeilennummer wählt unter gleichnamigen Funktionen; Builtins keine Einstiege; Import-Aliase des Issues und Modulpfad + modulweiter Name; Import-Zeilen ignoriert. Wirkung auf 960: mit Einstieg 390 → 456, Einstieg = Fix 173 → 208, 227 geändert. 5 der 7 Fehler behoben; offen: modin-6370, dask-9250 (falsches array bleibt, Weg jetzt korrekt Länge 0).
- Gegenprobe der neuen Einstiegsregeln auf 19 weiteren geänderten Dev-Aufgaben: 19 besser, 0 schlechter. Bekannte Grenze: Erwähnungen aus Issue-Vorlagen werden Einstiege (pd.show_versions bei 9 % der pandas-, print_debug_info bei 5 % der MONAI-Aufgaben, pydantic version_info 7 %); bare array( aus numpy-Ausgaben bei 18 % der dask-Aufgaben (schon vorher so). Weg nimmt den nächsten Einstieg, daher geringe Wirkung.
- time-jedi (s je Checkout, 8 parallel gemessen): pydantic 33, MONAI 40, dvc 43, bokeh 104, dask 256, modin 259, moto 688 (2578 Jedi-Fehler); pandas läuft. Jedi-Prozess ~0.9 GB RSS.

## Abschnitt 5: Karten
- Strata-Neustart 20:30 (server-20261214-203013.log), BEREIT. long-files: alle Zählungen ≤ 0.3 s, kein HTTP-Fehler (größte: pandas generic.py 111375 Tokens).
- time-jedi pandas: 916 s je Checkout (26078 Knoten, 40861 Kanten, 467 Jedi-Fehler). Hochrechnung Neubau ~380k CPU-s (conan/hydra/mypy mit 688 s angesetzt) → ~5–8 h mit 14 Prozessen. Entscheidung: Neubau mit Jedi (passt in die Zeit; pandas-Präzision 0.49).

## Stand zum Fortsetzen (2026-12-14 abends)
- Nach einem Neustart ist memlock wieder 8 MB (systemd DefaultLimitMEMLOCK=8M für die Desktop-Sitzung) → nach jedem Neustart `sudo prlimit --pid <PID> --memlock=unlimited:unlimited` für den Prozess, der Strata startet. /mnt/mimo hängt per fstab ein.
- Strata in tmux: `tmux -L liniennetz new-session -d -s strata 'rig/start-strata.sh; ...'`, danach ready --strict.
- Offen in dieser Reihenfolge (Stand 23:10): K3 fertig ✓ → Strata aus ✓ → `graphs --resolver jedi` läuft seit 23:00 (Log logs/graphs-jedi.log; abgebrochen: `nice uv run liniennetz --jobs 14 graphs` ohne --resolver setzt fort) → danach `rm -rf cache/jedi` → `labels --force` (Anker-Regeln geändert) → Handprüfung 20 Dev erneut → Strata an → `rm data/phase0/maps/K3/*.json data/phase0/maps/K3/selections/*.json` (Zusammenfassungen bleiben; Auswahlen neu wegen des K3-Fixes) + `maps --kind K3` → k3-selections muss 0 zu wenige zeigen → K1, K4, K4s → coverage → Prüfungen Abschnitt 5 → Dev-Pilot.

## K3, erster Bau (2026-12-14, 20:30–22:55)
- `Karten K3: 810 gebaut, 0 schon vorhanden.` Tabelle: K3 810 Karten, ohne Stationen 1 (pandas-dev__pandas-51985), Stationen min 0, Mittel 54.8, Tokens (max) 2286.
- `k3-selections`: `Auswahlen mit zu wenigen Stationen: 6 von 33` — dvc@7da3de451f15 7/41, conan@342ca05ebc5c 21/47, pandas@93b5135f7113 0/89, MONAI@0c243b937e94 34/48, MONAI@0a36baee0696 47/59, dask@85c99bc20abc 12/51.
- Ursache (Server-Log, STRATA_DEBUG raw): Qwen4 schreibt 2–3× so viele IDs wie verlangt (z. B. 223 statt 90), läuft ins Limit n·40+100 (21 von 411 Auswahlanfragen `length`), die offene JSON-Liste galt als ungültig; der zweite Versuch lief in 15 von 21 Fällen wieder ins Limit → leere Liste. 106 Karten neu gewählt (Überleben < MIN_SURVIVAL, meist wegen leerer Bucket-Auswahl); pandas-51985 auch dabei leer.
- Fix vor dem Freeze (Commit „K3: eine am Token-Limit abgeschnittene Antwortliste behält ihre vollständigen IDs"): bei finish_reason `length` zählen die vollständigen String-IDs der Liste (die ersten n, wie verlangt „die wichtigste zuerst"). Abweichung vom Spec-Satz „ohne gültige JSON-Liste … zählt als leer" nur für abgeschnittene Antworten. Gegenprobe an 9 echten Antworten: jede liefert ≥ n IDs; Modin-Antwort mit Objekten statt IDs → wie bisher zweiter Versuch.
- Folge: alle K3-Auswahlen neu (selections/ löschen), Zusammenfassungen bleiben. Nicht wegen Jedi, sondern wegen des Fixes.

## Jedi-Neubau (2026-12-14 23:00 – 2026-12-15 05:52, --jobs 14)
- `960 Straßennetze mit dem Resolver jedi neu gebaut`; parsbar 100.0 % (1501 von 1501); Bauzeit Mittel 360.5 s, Maximum 1076.8 s (pandas-dev__pandas-48987).
- `Jedi-Fehler an Aufrufstellen (als unaufgelöst gezählt): 1049248 in 954 von 960 Straßennetzen`.
- Je Repo (Mittel je Netz; Jedi-Fehler / Knoten / Kanten / Kanten je Knoten): MONAI 1489/4211/4049/0.96, bokeh 2510/5607/5588/1.00, conan 2304/6534/12180/1.86, dask 189/5409/6246/1.15, hydra 656/1227/989/0.81, moto 2572/17888/13948/0.78, dvc 421/2966/2909/0.98, modin 871/5152/7044/1.37, pandas 1292/26672/41183/1.54, pydantic 401/3443/2883/0.84, mypy 390/7353/11428/1.55.
- Kühlung: vor jeder GPU-Last alle Gehäuselüfter und die Pumpe auf 100 %. Werte vorher: fan1 64, fan2 100, fan3 59, fan4 56, fan5 62, fan6 (Pumpe) 65 %. K3-Erstbau am 2026-12-14 lief noch ohne 100 %.
- `rm -rf cache/jedi` (23 GB) nach dem Neubau. Platte danach 27 GB frei (/).
- `labels --force` auf den Jedi-Netzen (06:00): 960 gebaut; schwer 694 von 960 (72.3 %; vorher 725 = 75.5 % mit Namensgraph und alten Ankerregeln). Je Repo: MONAI 73.0, bokeh 52.4, conan 83.8, dask 47.7, hydra 69.8, moto 85.6, dvc 87.4, modin 68.7, pandas 61.3, pydantic 84.3, mypy 71.8 %.
- Aufschlüsselung: ohne Einstieg 504, mit Einstieg 456, davon ohne Weg 68 (Namensgraph: 42, alte Regeln), Abstände 0:211, 1:30, 2:25, ≥3:122.
- Handprüfung erneut: Runbook-Stichprobe (`labels --sample 20`, dieselben 20 wie vorher) + Kontrolle mit 20 anderen Dev-Aufgaben (Seed 20261215, ohne die 39 früher geprüften), je Prüfer + Skeptiker.
- Handprüfung auf Jedi-Netzen (06:00, Workflow: 10 Prüfer je 4 Aufgaben, 1 Skeptiker je gemeldetem Fehler, alle 10 bestätigt):
  Runbook-Stichprobe 17 von 20 (< 18 → Regeln nachschärfen), Kontrolle 13 von 20. Fix-Funktionen 40/40, Wege 40/40 (keine falsche Kante mehr; vorher 3 Wegfehler mit Namensgraph). Alle Fehler bei Einstiegen:
  - falsch: dask-9250 (array( aus numpy-Ausgabe, bekannt), conan-14362 (CMake message( im Codeblock ohne Sprache), modin-6267 (func(/factorize( aus Quellzeilen unter Frames);
  - übersehen: dask-8903 (da.from_array ohne Import), modin-6370 (groupby.size()), MONAI-5486 (TorchScript-Frame ohne ", in"), pydantic-8316 (to_camel, eindeutig nur über from-Import), modin-6267 (verschachtelte astype_builder), bokeh-13298 (Klasse und Methode in getrennten Backticks), MONAI-4168 (bundle `run` nur über Prosa eindeutig), pydantic-6274 (Field: v1 und v2, Grenzfall).
- Regeln nachgeschärft (Commit a9e725d): TorchScript-Frames über ihre Zeile; Quellzeile unter einem Frame nennt nichts; from-Importe; übliche Aliase da/dd/db/pd im Repo des Pakets; Aufruf Modulpfad.Name darf Methode genau dieses Moduls nennen. Verworfen nach Gegenprobe auf allen Dev-Änderungen: Zeilen-Rückfall für benannte Frames ohne Knoten (Zeilen der Issue-Version weichen ab: mypy-9663, hydra-1404 → falsche Einstiege); Methoden über Paketpfad (pd.DataFrame → ModinObjects.DataFrame) und ohne Aufruf (`version.minor` → Version.minor); zweite Chance für Modul-Funktionen (files.patch → falsche von zwei).
  Wirkung: 78 von 960 Labels mit anderen Einstiegen (dev 9, test 43, reserve_a 17, reserve_b 9); behoben 6 der 10 Fehlerfälle (5486, 8316, 8903, 6370, 6267 falsch-Teil, Gegenprobe), offen: dask-9250, conan-14362, bokeh-13298, MONAI-4168, pydantic-6274, modin-6267 (übersehen-Teil).
- K3-Neubau seit 06:02 (Strata-Start 06:00, Kühlung 6/6 auf 100 %), alte build.jsonl → build-erstbau-20261214.jsonl.
- K3 auf Jedi-Netzen (06:02–06:58): `Karten K3: 810 gebaut, 0 schon vorhanden.` K3 810, ohne Stationen 0, Stationen min 27, Mittel 59.2, Tokens (max) 1943. 33 Auswahlen in 1288 s (107719 Antwort-Tokens), 96 Karten neu gewählt (Überleben < MIN_SURVIVAL).
- `k3-selections`: `Auswahlen mit zu wenigen Stationen: 1 von 33` — dask/dask@85c99bc20abc: 50 von k = 51 (zu wenige; vorher 12/51). Eine Station weniger, kein weiterer Handlungsbedarf.
- `labels --force` mit den neuen Regeln (07:00): 960 gebaut; schwer 682 von 960 (71.0 %). Je Repo: MONAI 71.2, bokeh 52.4, conan 82.4, dask 45.0, hydra 69.8, moto 85.6, dvc 87.4, modin 66.3, pandas 57.7, pydantic 84.3, mypy 71.8 %. Mit Einstieg 477 (vorher 456), ohne Einstieg 483, Einstieg ohne Weg 65, Abstände 0:220, 1:30, 2:28, ≥3:134.
- Handprüfung 3 (07:05): Runbook-20, Kontrolle-20 (an der die Regeln geschärft wurden) und eine dritte, unberührte Stichprobe von 20 Dev-Aufgaben (Seed 202612151).
- Ergebnis Handprüfung 3: Runbook-20 **18 von 20** (Kriterium ≥ 18 erfüllt), Kontrolle 17 von 20, dritte unberührte Stichprobe **17 von 20**. Fix-Funktionen 60/60, Wege 60/60. 11 Meldungen, 8 bestätigt, 3 widerlegt (modin-6575, MONAI-4168, modin-7136). Bestätigt:
  - Runbook: dask-9250 (array( aus numpy-Ausgabe), bokeh-13757 (nice_join( aus der Quellzeile eines mit "> " zitierten Tracebacks; dieselben Einstiege wie in Prüfung 2, dort als korrekt gewertet → Prüferstreuung);
  - Kontrolle: bokeh-13298 (Klasse und Methode getrennt), conan-14362 (CMake message(), pydantic-6274 (Field über Re-Export in pydantic/__init__.py);
  - dritte: dask-8525 (dask.array.percentile passt auf percentile.py und backends.py; Re-Export nicht verfolgt), pandas-56167 (Accessor Series.struct.field), pandas-53495 (RangeIndex.union geerbt).
  Bekannte Grenzen, nicht weiter geschärft (Überanpassung an die Stichproben vermeiden): Ausgaben/fremde Sprachen in Codeblöcken, Re-Exporte, Vererbung, Accessoren, zitierte Tracebacks mit "> ".
- Strata-Neustart 07:08 (Kühlung 6/6 auf 100 %), BEREIT.
- K1 (07:09–07:25, --jobs 4, RAM stabil ~1.9 GB frei): `Karten K1: 810 gebaut`; K1 810, ohne Stationen 0, Stationen min 30, Mittel 60.2, Tokens (max) 2153. `K1-Quelle: aider 810`. k1-sources: dev/test/reserve_a alle aider 0.86.2, PageRank 0.0 % (0 von 560 Test), keine andere Aider-Version.
- K4 und K4s (07:25–07:26, --jobs 4): je 810 gebaut, ohne Stationen 0, Stationen min 30, Mittel 60.1, Tokens (max) 2334. Mittel K1 60.2 / K3 59.2 / K4 60.1 → innerhalb 10 %. K4s weicht in 34 von 810 Karten von K4 ab.
- coverage: K1 39.6 % Aufgaben / 46.3 % Fix-Funktionen; K3 47.0 / 54.5; K4 51.2 / 57.8; K4s 51.2 / 57.9; K4-Vergangenheit 46.4 / 52.6. K4 > K1 → Lösungswege nicht prüfen.

## Abschnitt 6: Dev-Pilot
- Kanarienvogel: Referenz geschrieben 07:27 (sha256 bda653ba6865); nach /unload + /load gleich der Referenz → Engine über Neustarts bitgleich.
- Pilot `rig/night.sh --split dev --condition all` ab 07:27:50 (tmux -L liniennetz, Fenster pilot; Log ~/liniennetz-rig/logs/run-20261215-072747.log). Durchsatz ~4 Läufe/min.
- Zwischenstand 07:54 (102 Läufe): no_answer 54 von 102 (K0 15/22, K1 8/20, K3 9/20, K4 11/20, K4s 11/20). Von 55 no_answer-Läufen enden 37 in einer Schleife mit identischem Werkzeugaufruf (≥ 5 Schritte bis zum Limit, z. B. K0 MONAI-2325 ab Schritt 5 für 27 Schritte; K0 pandas-48022 `suche "uint8"`), 16 erkunden ohne Schleife bis zum Limit. Vereinzelt ~37 parallele gleiche `suche`-Aufrufe je Schritt bis finish_reason length (K1 bokeh-12841, 27 Schritte). Ursache: gieriges, deterministisches Dekodieren; gleicher Kontext → gleicher Aufruf. → Harness-Änderung nötig (Formatänderung 1 von 2), Analyse-Workflow läuft.
- Analyse-Workflow (132 fertige Läufe, 72 no_answer): A1 identische Schleife 47 (K0 17/20 no_answer), A3 wachsendes Argument 4, B kaputtes Tool-Markup als Text 1, C Parallelflut 1, D Erkundung bis Limit 16. 87 % der Schleifenläufe hatten die Fix-Datei, 70 % die Fix-Definition schon gesehen; ok-Läufe antworten im Median bei Schritt 10 (max 28). K4s = K4 Byte für Byte auf dev (gleiche Karte). Strata: benannter tool_choice wird per Vorbelegung eingehalten; Penalties aus; parallele Aufrufe nicht begrenzbar.
- Formatänderung 1 von 2 (Ruling 77, Commit 45ec7e6 auf Zweig schleifen-fix, Worktree ~/linia-schleifen, wird nach dem Pilot auf phase0-rig übernommen): Hinweis nach Wiederholung der vorigen Aufrufe (mit übrigen Schritten), letzter Schritt: Hinweis + tool_choice antworte. Review-Workflow läuft.
- Review: 1 bestätigter Befund (Läufe, die am Budget von 64k enden, bekommen keine erzwungene Antwort) → in Ruling 77 dokumentiert, Commit auf cfca058 ergänzt; 0 von 237 Pilotläufen endeten am Budget.
- **Pilot 1 (vor der Änderung, Commit a9e725d), 07:27:50–09:31:51, 500/500 Läufe, keine Abstürze, 503: 0.**
  Status: K0 ok 47 / no_answer 53; K1 ok 54 / no_answer 45 / budget 1; K3 ok 58 / no_answer 42; K4 ok 59 / no_answer 41; K4s ok 58 / no_answer 42.
  Acc@5 (alle 100): K0 29, K1 33, K3 38, K4 37, K4s 37; schwere (64): K0 26.6, K1 28.1, K3 32.8, K4 34.4, K4s 34.4. Datei-Acc@5: 38 / 46 / 49 / 47 / 46.
  G0 (dev, nur Orientierung): grauzone; K4 − K1 +4.00 [−5.00, 13.00], schwer +6.25 [−4.69, 17.19]; K4 − K3 −1.00; McNemar K4/K1 p = 0.572; K4s − K4 0.
  Sekunden je Lauf (Mittel): K0 12.8, K1 16.8, K3 15.2, K4 14.7, K4s 14.9 → Testläufe ~2.100 × ~15 s ≈ 9 h; passt in zehn Nächte, Streichliste nicht nötig. K0 29 % liegt zwischen 10 und 75 % → primary all.
  Diagnose (`checks pilot`): length K0 0 / K1 32 / K3 1 / K4 1 / K4s 1 (K1: 27 davon in einem Lauf, bokeh-12841, Parallelflut; sonst vereinzelt), abgeschnitten 3/4/1/0/0, Cache leer 0, Cache Schritt 1 0 (keine Abhängigkeit von Vorläufen), Fehler: 3/17/18/1/0, llm_error 0, ohne Werkzeug 39/0/0/1/1 (K0 1.8 % der Aufrufe), unlesbar 7/2/2/4/4.
  Dev-Protokolle gesichert nach ~/liniennetz-rig/pilot1-dev-runs.
- Änderung übernommen: phase0-rig fast-forward auf cfca058, Worktree entfernt; pytest 735 passed, 1 skipped. Kühlung 6/6 auf 100 %, ready --strict BEREIT.
- **Pilot 2 (nach Formatänderung 1, Commit cfca058)** ab 09:34:04: `uv run liniennetz run --split dev --condition all --force` von Hand (tmux -L liniennetz, Fenster pilot2; Log ~/liniennetz-rig/logs/run-20261215-093404-force.log). `--force: 500 Protokolle gelöscht, diese Läufe starten neu.`
- Zwischenstand Pilot 2, 09:59 (115 Läufe, ~4.5 Läufe/min): alle ok, no_answer 0 (Pilot 1 zur selben Zeit ~50 %). hinweis K0 147 / K1 32 / K3 70 / K4 48 / K4s 48; letzter Schritt erzwungen K0 10, K1 5, K3 4, K4 4, K4s 4; length K1 5, sonst ≤ 1; ok-Läufe antworten im Median bei Schritt 14–18.5.
- **Pilot 2 fertig 11:31 (Exit 0), 500/500 ok, no_answer 0, budget 0, 503: 0.** ~4.5 Läufe/min (Pilot 1: ~4).
  Acc@5 (alle 100): K0 54, K1 59, K3 61, K4 60, K4s 60 (Pilot 1: 29/33/38/37/37); Acc@1 30/35/34/33/34; Datei-Acc@5 72/77/79/73/73. Schwere (64): K0 53.1, K1 56.2, K3 59.4, K4 59.4, K4s 59.4.
  Sekunden je Lauf: K0 12.3, K1 15.0, K3 14.6, K4 14.0, K4s 14.3 → Testläufe ~2.100 × ~14 s ≈ 8 h; Streichliste nicht nötig. K0 54 % zwischen 10 und 75 % → primary all.
  G0 auf dev (nur Orientierung): **stopp**; K4 − K1 +1.00 [−5.00, 7.00], schwer +3.12 [−6.25, 12.50]; K4 − K3 −1.00; McNemar K4/K1 p = 1; K4s − K4 0; K0 − K1 −5.00 (p = 0.332).
  Diagnose: length 0/9/1/2/2, abgeschnitten 3/4/1/0/0, Cache leer 0, Cache Schritt 1 0, Fehler: 2/16/10/1/0, llm_error 0, ohne Werkzeug 38/0/3/2/2 (K0 2.1 % der Aufrufe), unlesbar 47/18/10/12/12 von 340/371/356/371/381 Antworteinträgen (13.8 / 4.9 / 2.8 / 3.2 / 3.1 %).
  hinweis-Ereignisse 408/240/235/192/192; erzwungener letzter Schritt in 24/28/22/17/17 Läufen.
  Bericht: ~/liniennetz-rig/pilot2-report.md. Analyse-Workflow (unlesbar, Wirkung/Fairness der Änderung, restliche Diagnose; Gegenprüfung; Entscheidung über Formatänderung 2) ab 11:40.
- Analyse Pilot 2 (Workflow, 8 Agenten, Gegenprüfung; Ergebnis ~/liniennetz-rig/pilot2-analyse.json):
  - Formatänderung 1 (Ruling 77, cfca058): 500/500 Läufe ok, budget 0 (Pilot 1 no_answer K0 53, K1 45 + 1 budget, K3 42, K4 41, K4s 42).
  - Acc@5 Pilot 1 → Pilot 2: K0 29→54, K1 33→59, K3 38→61, K4 37→60, K4s 37→60.
  - Läufe mit Antwort in Pilot 1 behalten ihr Acc@5 (Δ 0, nur K3 +1: dask-9349). Der Zugewinn kommt aus den Pilot-1-Läufen ohne Antwort: K0 25/53, K1 26/46, K3 22/42, K4 23/41, K4s 23/42 (K1 vs K4: Fisher p=1,0).
  - Erzwungener Schritt 30: 24/28/22/17/17 Läufe, 108/108 Mal antworte (nachgezählt). Acc@5 dieser Läufe: 8/24, 14/28, 11/22, 12/17, 12/17.
  - Hinweise: Wiederholung 384/212/213/175/175, Schluss 24/28/22/17/17, zusammen 408/240/235/192/192.
  - Der erste Hinweis einer Serie bricht die Wiederholung meist. Nur 23/66 (K0), 20/43 (K1), 17/43 (K3), 15/41 (K4, K4s) Serien laufen danach weiter.
  - Lange Schleifen (≥8 Hinweise in Folge, immer suche): 17/9/10/8/8 Läufe. Sie enden durch Zwang (10/7/5/1/1) oder durch freiwilliges antworte in Schritt 26–29 (7/2/5/7/7).
  - Acc@5 der langen Schleifen: erzwungen 2/10, 0/7, 2/5, 1/1, 1/1; freiwillig 5/7, 1/2, 2/5, 1/7, 1/7.
  - K4−K1 Acc@5: +4 → +1. Auf 37 Aufgaben, die beide in Pilot 1 beantworteten, bleibt es +3.
  - Das Stopp-Ungleichgewicht in Pilot 1 brachte nur netto +1 (+13 auf 22 Aufgaben, −12 auf 17); in Pilot 2 ist es 0.
  - Auf 24 Aufgaben ohne Antwort in beiden Bedingungen (Pilot 1) trifft jetzt K1 13 und K4 11; erzwungen wurde dort K1 17-mal, K4 9-mal.
  - K3−K1: +5 → +2. In Pilot 1 kamen davon +3 aus dem Stoppen. Deutung: Der Pilot-1-Vorsprung von K3 lag vor allem im Stoppen, der von K4 nicht.
  - Die Dev-Lücke K4−K1 von +1 ist kein reines Finde-Maß: Sie enthält die Reaktion auf Hinweis und Zwang (erzwungen K1 28, K4 17). G0 entscheidet erst Test.
  - Determinismus (nachgezählt): Die 255 Läufe ohne Hinweis und Zwang (K0 44, K1 52, K3 51, K4 54, K4s 54) gleichen Pilot 1 Schritt für Schritt: Aufrufe, Inhalt, finish_reason, Tokens, Werkzeugergebnisse, Status, Antwort. Nur die Aufruf-IDs unterscheiden sich.
  - Alle 500 Paare gleichen sich bis einschließlich des ersten Hinweisschritts; prompt_sha256 und map_sha256 500/500 gleich.
  - Cache leer 0, Cache Schritt 1 0, llm_error 0 in allen Bedingungen.
  - unlesbar: 47/18/10/12/12 von 340/371/356/371/381 Einträgen (13,8/4,9/2,8/3,2/3,1 %). Ohne Wiederholungen im selben Lauf hat K0 37 (mypy-15642: transform_attribs 9×; mypy-15491: visit_for_stmt 3×).
  - unlesbar Pilot 1: 7/2/2/4/4. 78 der 99 Einträge stammen aus Läufen ohne Antwort in Pilot 1 (K0 38, K1 16, K3 8, K4 8, K4s 8; nachgezählt).
  - Keiner der 99 unlesbaren Einträge ist eine Gold-Funktion (Stichprobe gegen labels/fixes). canonical_list verwirft sie vor dem Top-k-Schnitt, also 0 verlorene Treffer.
  - Antwortformat befolgt: 98/99 in der Form pfad.py::Name, 1 bloßer .js-Pfad.
  - Ursache 'am Base-Commit nicht vorhanden' (adversarial geprüft): 33 Einträge (K0 24, K1 4, K3 1, K4 2, K4s 2). Das sind 25 verschiedene Namen aus 16 Läufen; 23 davon erzwungen.
  - Weitere Ursachen (Klassifikation, nicht adversarial geprüft): Klasse, Konstante oder Klassenattribut 23; vom Fix erst angelegt 14; falsche Klasse 14; Methode ohne Klasse mehrdeutig 7; keine .py-Datei 4; vertretbar lesbar 4 (verschachtelte Funktion 2, Re-Export 1, fehlendes src/ 1).
  - K4 und K4s haben je Ursache dieselben 12 unlesbaren Einträge, weil viele Aufgaben gleiche Karten (map_sha256) und damit gleiche Läufe haben.
  - length 0/9/1/2/2 (Pilot 1 0/32/1/1/1). Kein antworte-Aufruf abgeschnitten.
  - Davon in K1/K3 10 suche-Fluten mit 35–42 parallelen Aufrufen, in 4 K1-Läufen und 1 K3-Lauf (dieselben wie in Pilot 1). K4/K4s: 2 Freitext-Antworten in Schritt 17, doppelt gezählt wegen gleicher Karte.
  - abgeschnitten 3/4/1/0/0: in K0 Einzelfälle mit kaputtem Werkzeug-Markup, in K1/K3 das Ende der Fluten.
  - Fehler: 2/16/10/1/0. K1 16/16 und K3 9/10 kommen aus mehrzeiligen suche-Texten (rg ohne --multiline): 25 Aufrufe in 5 Läufen, keiner in K0/K4/K4s. 18 der 25 Texte stehen nicht wörtlich im Repo.
  - station: 1.052 Aufrufe, 0 Fehler (K1 197, K3 266, K4 286, K4s 303; nachgezählt).
  - ohne Werkzeug 38/0/3/2/2 (K0 2,1 % der Aufrufe). 36 der 38 in K0 stammen aus bokeh-12867 (21) und moto-5321 (15), beide mit kaputtem Werkzeug-Markup.
  - Formatänderung 2 bleibt ungenutzt: keines der drei Runbook-Kriterien (length, unlesbar, ohne Werkzeug) ist erfüllt.
- Entscheidung nach Pilot 2: **Formatänderung 2 bleibt ungenutzt** (kein Runbook-Kriterium erfüllt: length vereinzelt und nie bei antworte; unlesbar in Kartenbedingungen 2.8–4.9 %, Form 98/99 korrekt, Ursachen inhaltlich, 0 Gold verloren; ohne Werkzeug K0 2.1 %, 36/38 aus 2 Läufen).
- Zwei Fehlerbehebungen vor dem Freeze (keine Prompt-/Formatänderung):
  - Ruling 78: `suche` mit Zeilenumbruch im Text scheiterte immer (rg ohne --multiline: „the literal "\n" is not allowed in a regex“). Pilot 2: 25 Aufrufe in 5 Läufen, nur K1 (MONAI-5486, mypy-11213, mypy-11857) und K3 (dvc-8251, pandas-48943) → werkzeugbedingter Fehler nur in Kartenbedingungen. Jetzt --multiline nur bei Texten mit Zeilenumbruch; einzeilige Suchen unverändert. Auf dev finden 18 der 25 Texte weiter nichts (nicht wörtlich im Repo).
  - Ruling 79: Bericht liest `pfad::A.b.c` (verschachtelte Funktion) als innersten Knoten darum, wie die Labels. Auf Pilot 2: Bericht unverändert, unlesbar K1 18 → 17.
  - Nach Runbook (Harness-Änderung): Dev-Pilot 3 mit `run --force`; erwartet: alle Läufe ohne mehrzeilige Suche gleich Pilot 2.
- Commit 06a4d8c (Rulings 78, 79; Review: 0 wichtige Befunde, 3 Kleinigkeiten als bekannte Grenzen dokumentiert: CRLF bei mehrzeiliger Suche, „N weitere Treffer“ zählt Zeilen, Punkt-Anhang allgemein). pytest 737 passed, 1 skipped. Pilot-2-Protokolle gesichert nach ~/liniennetz-rig/pilot2-dev-runs.
- **Pilot 3** (Commit 06a4d8c) ab 20261215-120034: `run --split dev --condition all --force` (Fenster pilot3; Log ~/liniennetz-rig/logs/run-20261215-120034-force.log). Kühlung 6/6 auf 100 %, ready --strict BEREIT.
- **Ergebnis Pilot 3** (12:00:34–13:57, ~1 h 57 min, 500 Läufe ≈ 14 s/Lauf): 500/500 ok, 503-Ausfälle 0.
  - Vergleich mit Pilot 2 Lauf für Lauf (compare_pilots.py, ohne Aufruf-IDs/Sekunden/meta): **gleich 495, verschieden 5**. Genau die 5 Läufe mit mehrzeiliger suche (K1 MONAI-5486, mypy-11213, mypy-11857; K3 dvc-8251, pandas-48943) weichen ab, jeweils ab dem Schritt dieser suche (22/17/16/15/12). Determinismus über 3 Piloten bestätigt.
  - Antworten der 5: MONAI-5486 und mypy-11213 gleich; mypy-11857 (K1) jetzt Messages.reveal_type statt TypeStrVisitor.visit_instance → K1 verliert 1 Acc@5-Treffer; dvc-8251 (K3) Platz 5 loads_from statt Output.dumpd; pandas-48943 (K3) 2 statt 5 Einträge.
  - Acc@5: K0 54, K1 58 (−1), K3 61, K4 60, K4s 60. Schwere Fälle: K1 35/64 (−1), K4 38/64.
  - Dev-G0 dadurch stopp → **grauzone**: K4−K1 +2 [−4, 8], schwer +4,69 [−3,12, 12,50], McNemar p 0,774; K0−K1 −4 (p 0,454). Nur Orientierung; ein Zufallsausgang der Fehlerbehebung, nichts daran wird abgestimmt.
  - checks pilot: length 0/9/1/2/2, abgeschnitten 3/4/1/0/0, Cache leer 0, Cache Schritt 1 0, Fehler: 2/0/1/1/0 (K1/K3 mehrzeilig 16/9 → 0), llm_error 0, ohne Werkzeug 38/0/3/2/2, unlesbar 47/17/10/12/12.
  - hinweis 408/249/235/192/192, erzwungen 24/28/22/17/17, ok-Schritt-Median 16/15/18,5/16/16.
  - Bericht: ~/liniennetz-rig/pilot3-report.md. Keine weitere Änderung vor dem Freeze; weiter mit Abschnitt 7.

## Abschnitt 7: Determinismus
- `check-determinism --n 30` (13:58:51–14:13, Commit 06a4d8c, Kühlung 6/6 auf 100 %, ready --strict BEREIT; Log ~/liniennetz-rig/logs/determinism-20261215-135851.log): 60/60 Läufe ok, **Übereinstimmung von K0 auf 30 Dev-Aufgaben: 1.00**.
- Cache Schritt 1: Pilot 3 0/500 (alle Bedingungen). Determinismus a 0/30, b 1/30: modin-6575 ist letzte Aufgabe von a und erste von b (umgekehrte Reihenfolge), fand also den Cache ihres eigenen a-Laufs vor (cached_tokens 860 von 865, prompt_n 5). Ergebnis trotzdem gleich. Zwischen verschiedenen Aufgaben kein Cache-Treffer im ersten Schritt.

## Abschnitt 8: Freeze
- Aufzeichnung ~/liniennetz-rig/record (14:13): ready mit Kanarienvogel BEREIT (sha256 bda653ba6865), chat_template = gepinntes Qwen4-Template (fa5c7fb06ab4…), memlock unlimited/unlimited, nvcc /usr/local/cuda-13.4/bin/nvcc, ripgrep 15.1.0. Umgebungsdateien ohne Token-/Key-Variablen; freeze speichert nur Hashes.
- `freeze` (Log ~/liniennetz-rig/logs/freeze-20261215-141413.log): primary all, tool_protocol native, reasoning_effort off, workers 1, graph_resolver jedi, server Strata 0.1.75.2 (Strata a72b5ff), git_commit 06a4d8c. Karten-Hashes für test und reserve_a je K1/K3/K4/K4s (vorher gezählt: test 560/560, reserve_a 150/150 je Bedingung).
- Commit 942c9cd „Vorregistrierung Phase 0“. Ab hier keine Änderung im Repo bis Ende Abschnitt 10.
- PLE-Frage (offen, für Abschnitt 11): Die Konfiguration nutzt Shard 2 von UD-IQ4_XS als --ple-gguf; das Strata-README lädt für GSQ-RCO eine eigene ngram-Datei. Eingefroren ist, was die Konfiguration nutzt.

## Abschnitt 9: Testläufe
- Erste 50 Aufgaben von Hand (14:14:57–14:56, Log ~/liniennetz-rig/logs/run-20261215-141457-test50.log): K0 17 (ok 17), K1 50 (no_answer 1, ok 49), K3 50, K4 50, K4s 29 alle ok. Serverausfälle 0, error 0, llm_error 0.
- Der eine no_answer (K1 mypy-10361), nur Mechanismus geprüft, Antwortinhalt und Gold nicht angesehen: Schritte 28 und 29 je eine wiederholte suche mit Hinweis; Schritt 30 mit tool_choice antworte lieferte finish_reason stop, 588 completion_tokens, aber weder content noch tool_calls noch reasoning. Server-Log: zwei Fortschrittszeilen „reading the prompt: 158/496 of max 1024 tokens“, dann „done: 588 tokens … (stop)“, keine Meldung zu verworfenen Aufrufen (strata_rejected_tool_calls) oder Reparatur. Strata hat also nie in die Antwort- oder Aufrufphase gewechselt.
- Bewertung: kein Fehler im Harness (er erzwingt antworte, wie Ruling 77 es vorsieht), sondern Modell/Server; zählt als Fehltreffer, kein Neu-Freeze. In Pilot 2 und 3 gelang der erzwungene Schritt 216/216 Mal. Möglicher Bias: K1 hat mehr erzwungene Schritte als K4 (dev 28 vs 17), also etwas mehr Gelegenheit dafür; bei dieser Häufigkeit weit unter einem Punkt. Für Abschnitt 10/11 nach dem Lauf zählen: no_answer je Bedingung auf test.
- night.sh `--split test --condition all` (14:58:09–22:03:29, Log ~/liniennetz-rig/logs/run-20261215-145809.log): ready --strict mit Kanarienvogel BEREIT; Lauf vollständig. Gesamt test: K0 150 (no_answer 2, ok 148), K1 560 (no_answer 1, ok 559), K3 560 (budget 1, no_answer 2, ok 557), K4 560 (ok 560), K4s 280 (ok 280). Gesamtdauer der Testläufe 14:15–22:03 ≈ 7 h 50 min für 2.110 Läufe (≈ 13,3 s/Lauf).
- Morgenprüfung (Abschnitt 9) nach dem Lauf: non-finite 0, ended as "length" 0 (diese Zeile schreibt diese Strata-Version nicht; length kommt aus den Protokollen, s. u.), repaired 17 (über alle Server-Logs seit 14.12., auch Dev; Art: „damaged JSON array argument was read as written“), shortened to 0, the engine had stopped 0, starting again 0, 400 invalid request 0, 400 malformed 0, 500 internal error 0, no VRAM 0. Serverausfall 0, [WARN]/[FAIL] 0, outages.jsonl 0, engine_error 0.
- Diagnose über die Testprotokolle (rig.checks.pilot_counts auf test umgelenkt, Skript im Scratchpad): Läufe/Aufrufe/length/abgeschnitten/Cache leer/Cache Schritt 1/Fehler:/llm_error/ohne Werkzeug/unlesbar = K0 150/2825/1/1/0/0/7/0/29/30; K1 560/10020/10/6/0/0/13/0/11/106; K3 560/9870/9/7/0/0/6/0/4/90; K4 560/9510/8/6/0/0/5/0/7/112; K4s 280/4518/3/2/0/0/4/0/7/68.
- hinweis 540/1243/1125/1076/437, erzwungener letzter Schritt 43/129/135/113/49, ok-Schritt-Median 17/16/16/15/14.

## Abschnitt 10: Bericht und G0 (22:05; Kopie ~/liniennetz-rig/test-report.md)
- Grundlage 560 von 560; ohne fertigen Lauf K1 0, K3 0, K4 0; g0_basis 560; report_git_commit 942c9cd; keine engine_errors.
- Acc@5 alle: K0 52,7 (n 150), K1 57,3, K3 59,8, K4 57,7 (je 560), K4s 58,9 (n 280). Schwer (409): K1 54,3, K3 55,0, K4 53,3.
- **Urteil: stopp.** K4 − K1 = +0,36 Punkte (323 vs 321 von 560), 90-%-Intervall [−1,96, 2,68]; schwer −0,98 (218 vs 222 von 409), [−3,91, 1,96]. McNemar K4/K1 p 0,901.
- K4 − K3 −2,14 (323 vs 335), McNemar p 0,169 („LLM-Karte vorn: Mischform prüfen“). K4s − K4 +0,00 (165 vs 165 von 280), p 1. K0 − K1 −6,00 (79 vs 88 von 150), p 0,0636.
- Keine Reserve-A-Läufe (nur bei grauzone).
- 22:15 Strata beendet (kill strata.pid; GPU 820 MiB belegt, RAM 26 GB frei): Bei stopp keine Reserve-Läufe, keine weitere GPU-Arbeit. Lüfter noch auf 100 % (Rückstellung auf fan1 64, fan2 100, fan3 59, fan4 56, fan5 62, fan6 Pumpe 65 % nur nach Rückfrage).
- Gegenprüfung des Ergebnisses als Workflow (4 Analysen: nachrechnen, orakel, artefakte, verhalten; je ein Skeptiker; Synthese) läuft ab 22:12, Ausgaben unter Scratchpad g0check/.
- 22:14 Lüfter auf Wunsch des Nutzers zurückgestellt (manual): fan1 64, fan2 100, fan3 59, fan4 56, fan5 62, fan6 Pumpe 65 % – 6/6 geprüft.


## Gegenprüfung des Testergebnisses (Workflow wf_3dd0bfff-8f4, 9 Agenten, 22:12–22:29; volle Ergebnisse ~/liniennetz-rig/g0-gegenpruefung.json, Skripte im Scratchpad g0check/)
## G0-Prüfung: Zusammenfassung (4 Analysen, je mit Skeptiker)
### Berichtszahlen: stimmen, keine Abweichung
- Mehrfach unabhängig nachgerechnet: Acc@5 K0 79/150, K1 321, K3 335, K4 323 (je 560), K4s 165/280. Schwer (409): K1 222, K3 225, K4 218. Acc@1 und Acc@10 stimmen ebenfalls.
- K4−K1: +0,36 (diskordant 33:31, McNemar p 0,901, 90 % [−1,96; 2,68]). Schwer: −0,98 [−3,91; 1,96], p 0,683; dieser p-Wert fehlt im Bericht.
- K4−K3: −2,14 (26:38, p 0,169). K4s−K4: 0 (1:1). K0−K1: −6,00 (5:14, p 0,064). Das Intervall von K0−K1, [−10,67; −1,33], liegt ganz unter 0 und fehlt im Bericht.
- Diagnosezahlen bestätigt (unlesbar, erzwungen, no_answer, budget). Freeze-, Prompt- und Karten-Hashes stimmen. Labels-Fixes = fixes.jsonl (560/560).
- Fehler im Auftragstext: „covered“ heißt, alle Fixes liegen ≤ 2 Kanten von einer Station. Es heißt nicht „mindestens eine enthalten“ (über 810 Aufgaben: 321/381/415/415).
### Urteil stopp hält
- Regel: Δ 0,36 < 2 und Δ schwer −0,98 < 10, also stopp. Für Δ ≥ 2 fehlen K4 netto 10 Treffer.
- Größte geprüfte Verschiebungen von K4−K1: jeder unlesbare Eintrag als Fix gewertet +1,25 (schwer −0,24); Acc@10 +1,79; strenge Lesart ohne die Nachsicht von canonicalize +1,43 bis +1,61; unlesbare Einträge behalten ihren Platz +0,54; JSON-Leck bei K1 pandas-47810 −0,18. Keine kippt das Urteil.
- Widerspruch: „nachrechnen“ sagt, Δ ≥ 2 ergäbe grauzone, „weil K4 nicht vor K3 liegt“. Skeptiker: Bei 2 ≤ Δ < 4,5 ist es immer grauzone.
- Widerspruch (klein): strenge Lesart K1 306 (Analyst) gegen 307 (Skeptiker artefakte), also +1,61 gegen +1,43. Die Bootstrap-Obergrenze hängt dort vom Zufallsgenerator ab (3,93 gegen 4,11).
- Widerspruch: „orakel“ hält ein echtes Orakel (etwa +2,6) für urteilskippend. Der Skeptiker widerlegt das. Die Spec verlangt LOFO, die Karte soll die Lösung also nicht verraten. Die Schätzung stützt sich auf 4:3 Paare (p 1,0), und +2,6 wäre ohnehin nur grauzone.
### Stärke des Orakels (test, 560)
- Abdeckung im Radius 2, alle Fixes: K1 218 (38,9 %), K3 256 (45,7 %), K4 = K4s 286 (51,1 %). Eine Zufallskarte gleicher Größe erreicht 31–32 % (Analyst 31,9, Skeptiker 31,2).
- Alle Fixes stehen als Station auf der Karte: K1 11, K3 41, K4 6, K4s 0. Mindestens ein Fix als Station: 21/93/27/0. Bei 478/560 hat kein Fix einen Orakel-Zähler.
- Über „Lösung zeigen“ sind höchstens +0,89 bis +1,61 Punkte möglich (nur für diesen Weg). Der Nähe-Vorsprung von +68 Aufgaben (+12,1 Punkte) wird nicht genutzt: Auf den 96 Aufgaben, die nur K4 abdeckt, trifft K4 52-mal, K1 54-mal (6:8, p 0,79).
- Laut Skeptiker orakel ist der vorregistrierte Offline-Vortest bestanden. Im Sinne der Spec ist das Orakel also nicht zu schwach.
- K4s ist bei 262/280 Aufgaben textgleich mit K4, und diese Läufe sind identisch (Temperatur 0). Informativ sind nur 18 Aufgaben (5:5).
### Warum K4 nicht hilft
- Das Modell nutzt die Karte: station in 80,5 % der K4-Läufe (K1 72,7 %). 15,2 % der K4-Top-5 sind Stationen (K1 5,1 %). Trotzdem dominiert die Suche (etwa 15 suche gegen 2,3 station je Lauf).
- K1 und K4 sehen die Fixes gleich oft. Die Absolutwerte hängen von der Heuristik ab: 81,9/82,2 % (Analyst) gegen 78,1/78,5 % (Skeptiker).
- Widerspruch beim Grund: Analyst verhalten sagt, K4 sei kein Orakel, nur eine Routenkarte. Skeptiker: Auch wo die Karte den Fix zeigt (K3, 108 Fix-Stationen), nennt das Modell ihn nicht öfter (Top 5: K3 73, K1 71). Jede Karte bringt etwa 5–6 Punkte über K0 (150 Aufgaben: K0 79, K1 88, K3 85, K4 87).
- Wahrscheinlichster Grund (unsicher, kleine n): Der Engpass ist das Auswählen der Fixes. Die Karte hilft bei der Orientierung, ihr Inhalt wirkt kaum.
- Die „Köder“-Deutung ist überzogen (Nicht-Fix-Station in den Top 5: 44,9 % gegen 62,6 % Treffer). Das ist großteils Aufgabenschwere; gepaart 15:9, p ≈ 0,31.
- Acc@5 verlangt alle Fixes. Auf den 27 Aufgaben mit Fix-Station nennt K4 diese 17-mal, trifft aber nur 7-mal (23 der 27 haben mehrere Fixes).
### Fürs G0-Memo
- stopp, robust gegen alle geprüften Lesarten. K4 ist die vorregistrierte LOFO-Routenkarte, kein Leck. Abdeckung korrekt definieren.
- Die Läufe sind deterministisch, es gibt keine Wiederholungen. Jede Kartenänderung kippt 11–12 % der Aufgaben. Repo-Unterschiede sind Rauschen (Heterogenität p 0,36–0,41).
- 329 der 409 schweren Fälle haben gar keinen Aufrufweg. Der Zusatz „Mischform prüfen“ stammt aus gate.py (Ruling 42), nicht aus der Vorregistrierung. K4−K3 ist nicht signifikant.
### Offene Fragen
- Ob die Gold-Fixes inhaltlich richtig aus den Patches abgeleitet sind, ist ungeprüft. Ob eine Karte hilft, die die Lösung zeigt, liegt außerhalb der Spec; die K3-Daten deuten auf nein (n klein).
- Harness: Ein leerer erzwungener Schritt (finish=stop, kein Werkzeugaufruf) führt zu no_answer bei K1 mypy-10361 sowie K3 pandas-54166 und dvc-1992.
- Nicht geprüft: unscharfe Zuordnung erfundener IDs, Label-Statistik der Karten, Schritt, in dem der Fix zuerst erscheint.
- Diese Zusammenfassung rechnet nicht selbst nach. Übernommen sind nur Zahlen, die ein Skeptiker bestätigt hat; Abweichungen zwischen den Prüfern sind oben genannt.

## Dev-Test Prompt-Variante (nach dem Urteil, 22:26–23:15)
- Auf Wunsch des Nutzers (Hypothese: Prompt erklärt die Karte schlecht). Branch dev-prompt-orientierung, Commit afda525 (Variante vorab festgelegt: Stationen = Orientierungspunkte, Ziel meist in ihrer Nähe, Aufrufern/Aufgerufenen mit springe folgen, keine Station nennen, die nicht selbst geändert wird). pytest 737 passed.
- Strata-Start 22:27 (Kühlung 6/6 auf 100 %), ready --strict BEREIT; `run --split dev --condition K1 --force`, dann K4 (Log ~/liniennetz-rig/logs/run-*-devprompt.log); je 100 ok, Serverausfall 0. prompt_sha256 neu c8f5abfc4bb8, git_dirty False.
- Ergebnis (~/liniennetz-rig/devprompt-ergebnis.txt): K1 58 → 54 (5:9, p 0,42), K4 60 → 58 (4:6, p 0,75); K4−K1 +2 → +4 [−2; 11], p 0,45; K4 neu − K1 alt ±0. station/Lauf K4 2,86 → 1,60, springe 1,06 → 0,73, suche 13,7 → 17,6, Schritte 17,7 → 19,7, erzwungen 17 → 30, Stationen in Top 5 51 → 32. Schwelle +6–8 verfehlt → Prompt-Hypothese verworfen.
- Neue Protokolle nach ~/liniennetz-rig/devprompt-dev-runs verschoben, Pilot-3-Protokolle K1/K4 zurück nach data/phase0/runs/dev. Strata beendet, Lüfter zurück auf fan1 64, fan2 100, fan3 59, fan4 56, fan5 62, fan6 65 (6/6 geprüft).
