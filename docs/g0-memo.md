# G0-Memo: Liniennetz Phase 0

Stand 2026-12-15. Messstand eingefroren auf Commit 06a4d8c, Vorregistrierung 942c9cd. Qwen4-35B-A3B
(GSQ-RCO IQ3_XXS trunk40) auf Strata a72b5ff (0.1.75.2), deterministisch, Temperatur 0, ein Slot.
Alle Zahlen stehen ausführlich in den Arbeitsnotizen ([`phase0-notizen.md`](phase0-notizen.md)).

## Urteil: stopp

| Bedingung | n | Acc@1 | Acc@5 | Acc@10 | Datei-Acc@5 | Schritte | Kartennutzung |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| K0 ohne Karte | 150 | 36,7 | 52,7 | 53,3 | 72,7 | 18,8 | 0 |
| K1 Aider | 560 | 37,5 | 57,3 | 58,6 | 78,2 | 17,9 | 72,7 |
| K3 LLM-Karte | 560 | 38,6 | 59,8 | 60,4 | 77,9 | 17,6 | 79,5 |
| K4 Ideal-Karte | 560 | 37,7 | 57,7 | 60,4 | 78,0 | 17,0 | 80,4 |
| K4s strenge Ideal-Karte | 280 | 38,9 | 58,9 | 61,1 | 77,1 | 16,1 | 78,9 |

- K4 − K1: **+0,36 Punkte** (323 gegen 321 von 560; diskordant 33:31), 90-%-Intervall [−1,96; 2,68], McNemar p 0,901.
- Schwere Fälle (409): −0,98 (218 gegen 222), [−3,91; 1,96], p 0,683.
- K4 − K3: −2,14 (323 gegen 335), p 0,169. K4s − K4: 0,00 (165 gegen 165 von 280). K0 − K1: −6,00 (79 gegen 88
  von 150), p 0,064, Intervall [−10,67; −1,33].
- Regel der Vorregistrierung: Δ < 2 und Δ schwer < 10, also **stopp**. Grundlage 560 von 560, keine Reserve-Läufe.

## Gegenprüfung

Vier unabhängige Analysen mit je einem Skeptiker haben alle Zahlen mit eigenen Skripten nachgerechnet; sie stimmen
exakt. Keine geprüfte Lesart kippt das Urteil. Die größten Verschiebungen von K4 − K1: jeder unlesbare Eintrag als
Treffer gewertet +1,25; Acc@10 statt Acc@5 +1,79; strenge Lesart ohne die Nachsicht von `canonicalize` +1,43 bis
+1,61; ein JSON-Leck in einer K1-Antwort (pandas-47810) −0,18. Freeze-, Prompt- und Kartenhashes stimmen.

## Was der Test zeigt

- **K4 ist die vorregistrierte Ideal-Karte.** Sie zählt, über welche Funktionen die Lösungswege der anderen Aufgaben
  desselben Repos laufen, ohne Aufgaben mit gemeinsamer Fix-Funktion (leave-one-function-out). Sie zeigt die Lösung
  also absichtlich nicht. Bei 478 von 560 Testaufgaben liegt keine Fix-Funktion auf einem fremden Lösungsweg.
- **Abdeckung heißt Nähe.** „Abgedeckt“ bedeutet: alle Fix-Funktionen höchstens 2 Aufrufkanten von einer Station.
  Test: K1 218 (38,9 %), K3 256 (45,7 %), K4 = K4s 286 (51,1 %); eine Zufallskarte gleicher Größe ~32 %. Alle
  Fix-Funktionen als Station: K1 11, K3 41, K4 6; mindestens eine: 21 / 93 / 27. Der Offline-Vortest (K4 deckt mehr
  ab als K1) ist bestanden.
- **Die Nähe wird nicht in Treffer umgesetzt.** Auf den 96 Aufgaben, die nur K4 abdeckt, trifft K4 52-mal, K1 54-mal.
- **Jede Karte hilft etwa gleich, ihr Inhalt kaum.** Auf den 150 K0-Aufgaben: K0 79, K1 88, K3 85, K4 87 Treffer
  (nicht signifikant; K1 gegen K0 p 0,064).
  Auch wo eine Karte die Fix-Funktion als Station zeigt (K3, 108 Fix-Stationen), steht sie nicht öfter in den Top 5
  (K3 73, K1 71, K4 69). Das Modell nutzt die Karte (station in 80 % der K4-Läufe, meist ab Schritt 1), findet die
  Lösung aber über die Textsuche (~15 suche gegen 2,3 station je Lauf).
- **Vermutlich liegt der Engpass beim Auswählen** (unsicher). Die Fix-Funktionen kommen in K1 und K4 gleich oft im
  Lauf vor (~80 %) und werden gleich oft nicht genannt (~21 %).

## Abdeckung, Labels und Dev-Pilot

- Abdeckung über alle 810 Aufgaben (Abschnitt 5): Aufgaben / Fix-Funktionen K1 39,6 / 46,3 %, K3 47,0 / 54,5 %,
  K4 51,2 / 57,8 %, K4s 51,2 / 57,9 %, K4-Vergangenheit 46,4 / 52,6 %.
- Labels: schwer 682 von 960 (71 %; Spec schätzte ~36 %), auf Test 409 von 560; 329 der 409 ohne jeden Aufrufweg
  vom Issue. Handprüfung nach zwei Runden geschärfter Einstiegsregeln 18 von 20 (Kriterium ≥ 18), unberührte
  Stichprobe 17 von 20; Fix-Funktionen und Wege 60/60. Bekannte Grenzen: Ausgaben in Codeblöcken, Re-Exporte,
  Vererbung, Accessoren, zitierte Tracebacks.
- Dev-Pilot 1: deterministische Schleifen, no_answer 41–53 %. Formatänderung 1 (Ruling 77: Hinweis nach
  Wiederholung, letzter Schritt erzwingt `antworte`), danach 500/500 ok. Formatänderung 2 blieb ungenutzt. Vor dem
  Freeze: mehrzeilige `suche` (Ruling 78), verschachtelte Funktionen im Bericht (Ruling 79).

| Diagnose | K0 | K1 | K3 | K4 | K4s |
| --- | ---: | ---: | ---: | ---: | ---: |
| ohne Werkzeug, Pilot 3 / Test | 38 / 29 | 0 / 11 | 3 / 4 | 2 / 7 | 2 / 7 |
| unlesbar, Pilot 3 / Test | 47 / 30 | 17 / 106 | 10 / 90 | 12 / 112 | 12 / 68 |
| Cache Schritt 1, Pilot 3 / Test | 0 / 0 | 0 / 0 | 0 / 0 | 0 / 0 | 0 / 0 |

## Determinismus und Kanarienvogel

- `check-determinism --n 30`: Übereinstimmung **1,00** (60/60, zweiter Durchgang in umgekehrter Reihenfolge). Ein
  Cache-Treffer im ersten Schritt nur an der Nahtstelle (modin-6575 ist letzte Aufgabe von a und erste von b), mit
  gleichem Ergebnis. Pilot 3 gleicht Pilot 2 in 495 von 500 Läufen Schritt für Schritt; die 5 übrigen weichen genau
  ab dem Schritt der reparierten mehrzeiligen Suche ab.
- Kanarienvogel (sha256 bda653ba6865): gleich nach /unload und /load und bei jeder Bereitschaftsprüfung mit Referenz.

## K4s

K4s − K4 = 0,00 ist kaum aussagekräftig: 262 der 280 K4s-Karten sind textgleich mit K4, und bei Temperatur 0 laufen
diese identisch. Informativ sind nur 18 Aufgaben (je 5 Treffer, 1:1 diskordant).

## Abweichungen vom Plan

- Ein Slot statt des Vergleichs mit zwei (Abschnitt 3); natives Werkzeugprotokoll; `primary all` (K0 auf Dev 54 %);
  keine Streichliste.
- Straßennetze mit Jedi statt Namensresolver: `check-edges` mittlere Präzision 0,58, nur 3 von 11 Repos über der
  Schwelle. `time-jedi` 33 s (pydantic) bis 916 s (pandas) je Checkout; Neubau 7 h; 1.049.248 Jedi-Fehler an
  Aufrufstellen in 954 von 960 Netzen, als unaufgelöst gezählt.
- K1: Aider 0.86.2 für alle 810 Aufgaben, PageRank 0. K3: nach dem Fix für abgeschnittene Auswahllisten (3b99816)
  eine Auswahl mit zu wenigen Stationen (dask, 50 von 51).

## Engine-Details

- Strata a72b5ff, Engine-Binary, CMake-Flags und Pakete in `~/liniennetz-rig/record` (gehasht im Freeze); `nvcc`
  /usr/local/cuda-13.4; memlock unlimited (prlimit auf den Prozess, der Strata startet).
- Reparaturen von Werkzeugaufrufen: 17 („damaged JSON array argument was read as written“) über alle Server-Logs.
- Testläufe: 0 Ausfälle, 0 Neustarts, 0 `engine_error`, keine [WARN]/[FAIL] der Bereitschaftsprüfungen.
- Sechs Läufe ohne gewertete Antwort, alle als Fehltreffer gezählt: Drei Mal kam der erzwungene letzte Schritt leer
  zurück (finish stop, weder Text noch Aufruf; K1 mypy-10361, K3 pandas-54166, dvc-1992), zwei Mal rief K0 dort
  `antworte` ohne Funktionsliste auf (conan-12086, mypy-15624), und K3 mypy-10415 lief nach sechs Schritten mit je
  rund 40 parallelen Suchen über das Kontextbudget.
- Bei jedem Start die Warnung zu RLIMIT_RTTIME; kein Abbruch beobachtet.
- PLE-Frage: Die Konfiguration nutzt Shard 2 von UD-IQ4_XS als `--ple-gguf`; das Strata-README lädt für GSQ-RCO
  eine eigene ngram-Datei. Eingefroren ist die Konfiguration; gleich für alle Bedingungen.

## Nächster Schritt

Phase 1 (Training des Kartenzeichners) beginnt laut Spec nur bei `weiter` oder `weiter-angepasst`; sie entfällt.
Von den Ausweichpfaden der Spec empfohlen: **Pfad 2, den Befund veröffentlichen** („Wie viel hilft eine ideale
Karte?“). Nicht empfohlen: Pfad 1 (Werkzeug mit Regel-Karte), weil keine Karte dem LLM mehr bringt als Aiders;
Pfad 3 (Linien und Richtung allein), weil schon die Nähe zur Lösung nicht hilft; Pfad 4 (LLM-Karte als Lehrer),
weil K3 nur +2,5 vor K1 und +2,1 vor K4 liegt, beides nicht signifikant.

## Nachtrag: Dev-Test einer Prompt-Variante (nach dem Urteil)

Hypothese: Der Prompt stellt Stationen als „wichtige Funktionen“ dar, und das Modell nutzt ihre Nachbarn nicht. Eine
vorab festgelegte Variante (Tag `dev-prompt-orientierung`, afda525) erklärt Stationen als Orientierungspunkte mit
dem Ziel meist in ihrer Nähe und verlangt, Aufrufern und Aufgerufenen mit `springe` zu folgen. Nur K1 und K4 auf den
100 Dev-Aufgaben, gepaart gegen Pilot 3; explorativ, Phase 0 bleibt davon unberührt.

- Acc@5: K1 58 → 54 (5:9, p 0,42), K4 60 → 58 (4:6, p 0,75). K4 − K1 +2 → +4 [−2; 11], p 0,45, nur weil K1
  stärker fällt; K4 neu gegen K1 alt ±0.
- Das Verhalten änderte sich anders als gewollt: weniger `station` (K4 2,86 → 1,60 je Lauf) und weniger `springe`
  (1,06 → 0,73), mehr `suche` (13,7 → 17,6), mehr Schritte (17,7 → 19,7), mehr erzwungene Antworten (17 → 30).
  Stationen in den Top 5 sanken wie gewollt (K4 51 → 32).
- Die vorab genannte Schwelle für einen Folgetest (+6 bis +8 Punkte) ist weit verfehlt. Die Prompt-Erklärung trägt
  nicht; das Urteil stopp bleibt.
