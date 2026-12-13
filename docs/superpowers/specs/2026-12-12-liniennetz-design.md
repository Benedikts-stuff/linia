# Liniennetz – gelernte Code-Karten für lokale Modelle: Projektplan

Dec 12, 2026 · @Benedikt

## Kurzfassung

Liniennetz ist ein kleines, lokal laufendes Modell, das aus einer Codebase eine Karte im Stil eines U-Bahn-Plans zeichnet. Die Karte hat wenige Stationen (Anker-Funktionen), Linien entlang des Datenflusses und einen ständigen „Du bist hier“-Punkt. Coding-Agenten nutzen sie über MCP zum Navigieren, Menschen sehen sie im Browser.

- **Problem:** Lokale Modelle wie Qwen4 auf einer RTX 3090 verlieren sich in großen Repos. Mehr Kontext und Ähnlichkeitssuche helfen wenig, wenn Ursache und Symptom weit auseinanderliegen.
- **Kernthese:** Eine Karte, deren Stationen aus echtem Navigationsverhalten gelernt sind, hilft einem kleinen lokalen Modell mehr als jede Karte nach festen Regeln oder aus einem LLM.
- **Eigenes Modell:** Der Kartenzeichner ist ein Graph-Transformer mit 20–50 Mio. trainierbaren Parametern auf einem eingefrorenen Code-Encoder. Er lernt aus Lösungswegen und echten Fixes in über hundert Repos.
- **Messlatte:** Gemessen wird, wie oft die richtige Funktion unter den Top 5 landet (Acc@5) und wie viele Tokens das kostet. Gegner sind andere Karten im selben Aufbau sowie SweRank, RepoNavigator und ein Frontier-Agent.
- **Plan:** 16 Wochen bei 10–15 Stunden pro Woche, in vier Phasen: Orakel-Test (W1–3), Kartenzeichner (W4–9), Werkzeug und Messung (W10–13), Veröffentlichung (W14–16).
- **Entscheidungspunkte:** G0 nach Woche 3 prüft, ob eine ideale Karte überhaupt hilft. G1 nach Woche 9 prüft, ob das Modell genug davon lernt. G2 nach Woche 13 prüft die Zielwerte für den Release.
- **Ergebnis:** Modell, Datensatz und schwere Testfälle auf Hugging Face, das Werkzeug auf GitHub und ein Blogpost mit interaktiven Liniennetzen bekannter Repos.
- **Chancen:** Ein nützliches, veröffentlichtes Werkzeug mit eigenem Modell: etwa 85 %. Dass die gelernte Karte PageRank- und LLM-Karte schlägt: etwa 50 %, nach einem positiven Orakel-Test etwa 70 %. Der Orakel-Test selbst ist trennscharf: Ohne echten Vorteil gibt er in höchstens 5 % der Fälle grünes Licht, einen echten Vorsprung von 9 Punkten erkennt er zu 95–97 %.

## Ausgangslage und Motivation

In großen Repos fehlt Menschen und lokalen Modellen eine Karte. Dateibäume zeigen, wo Code liegt, und Ähnlichkeitssuche zeigt, was ähnlich klingt. Keins von beidem zeigt, wie Daten fließen und wo man gerade steht.

**Wie erfahrene Entwickler navigieren.** Sie merken sich wenige Checkpoint-Dateien, die den Datenfluss bestimmen, und darin die jeweils wichtigste Methode. Von dort folgen sie Aufrufen von Methode zu Methode. Sie kennen Anfang und Ende eines Flusses und wissen jederzeit, wo sie sind. Ein Feature setzen sie vom Einstieg aus stromabwärts an, einen Bug suchen sie vom Symptom aus stromaufwärts.

**Das entspricht einem klassischen Modell der Raumkognition.** Bei [Siegel und White (1975)](https://en.wikipedia.org/wiki/Spatial_cognition) entsteht Ortswissen in drei Stufen: Landmarken, dann Routen zwischen ihnen, dann eine Übersichtskarte, die auch Abkürzungen erlaubt. Spätere Studien zeigen, dass die Stufen sich überlappen können. Liniennetz bildet genau diese drei Ebenen ab: Stationen, Linien und den Standort auf der Karte.

**Warum jetzt:**

- Lokale Modelle sind stark genug: Qwen4 läuft auf einer RTX 3090 schnell, scheitert in großen Repos aber an der Orientierung. Das bindet viele an Cloud-Abos mit Nutzungsfenstern.
- Mehr Kontext löst das Problem nicht. In [CodeCompass](https://arxiv.org/abs/2602.20048) erledigten Agenten mit Graph-Navigation 99,4 % der Aufgaben mit versteckten Abhängigkeiten, ohne Graph waren es 76,2 %. Die Studie ist klein: 30 Aufgaben in einem Repo.
- Die Lernsignale liegen offen: Zehntausende echte Aufgaben mit Fixes und Agenten-Verläufen sind veröffentlicht (siehe Daten und Labels).
- Die Forschung fragt gerade genau danach: [Theory of Code Space](https://arxiv.org/abs/2603.00601) misst seit März 2026, ob Code-Agenten ein stimmiges Bild der Architektur aufbauen. Ein Modell, das diese Karte lernt, schlägt die Arbeit nicht vor.
- Lokal heißt auch: Der Code verlässt nie den Rechner. Das macht das Werkzeug für Firmen-Repos überhaupt erst nutzbar.

## Ziele, Nicht-Ziele und Rahmen

In vier Monaten soll ein eigenes, veröffentlichtes Modell stehen, das lokale Agenten in großen Repos messbar treffsicherer und sparsamer macht.

**Ziele**

1. Ein eigenes Modell auf Hugging Face: Der Kartenzeichner sagt für Repos, die er nie gesehen hat, Stationen, Linien und Richtung vorher.
2. Messbarer Nutzen: Lokales Qwen4 findet mit der Karte die richtige Funktion öfter und mit weniger Tokens als mit jeder Vergleichskarte (Zielwerte unter Evaluation).
3. Ein Werkzeug, das Kollegen in unter 10 Minuten auf dem eigenen Rechner ausprobieren: CLI, MCP-Server und Kartenansicht. Der Kartenbau läuft auch ohne GPU, nur langsamer.
4. Ein Ergebnis, über das man spricht: Datensatz, schwere Testfälle, ein Blogpost mit Karten bekannter Repos, optional ein Workshop-Paper.

**Nicht-Ziele**

- Kein eigener Coding-Agent und kein Erzeugen von Patches. Es geht um Orientierung und das Finden der richtigen Stelle.
- Kein Fine-Tuning eines Sprachmodells (Weg 2) und keine neue Attention-Architektur (Weg 3). Beide können später auf der Karte aufbauen.
- Kein Cloud-Dienst und kein IDE-Plugin über MCP und Browser-Ansicht hinaus.
- Python zuerst. Weitere Sprachen kommen erst nach dem Release, TypeScript als erste (siehe Offene Punkte).

**Anti-Ziele: gescheitert, auch wenn alles läuft, wenn …**

- die gelernte Karte nur eine hübschere PageRank-Liste ist und trotzdem als neu verkauft wird.
- Ergebnisse aus Datenlecks stammen: Test-Repos im Training oder Lösungswissen in der Karte.
- die Karte zur neuen Textwand wird (über etwa 3.000 Tokens) oder den Agenten nur beschäftigter macht, ohne dass er öfter trifft.
- das Werkzeug Code an einen Server schickt oder ohne GPU nicht startet.
- andere die Zahlen nicht nachrechnen können.

**Rahmenbedingungen**

| Bereich | Vorgabe |
| --- | --- |
| Zeit | 10–15 Stunden pro Woche neben Studium und Job |
| Hardware | RTX 3090 (24 GB), Ryzen 9 5950X, 32 GB RAM; optional Uni-Cluster mit 48 GB VRAM |
| Budget | 1.000 € |
| Navigator | Qwen4, lokal auf der 3090 |
| Betrieb | lokal und Open Source, keine Cloud nötig |
| Ethik | keine Überwachungs- oder Tracking-Funktionen; Telemetrie höchstens opt-in; nur Daten mit passender Lizenz |

## Positionierung

Karten für Code gibt es viele. Neu an Liniennetz ist, dass die Stationen aus echtem Navigationsverhalten gelernt werden und dass Karte, Richtung und Standort ein kleines lokales Modell führen.

| Ansatz | Was er macht | Was für unser Ziel fehlt |
| --- | --- | --- |
| [Windsurf Codemaps](https://cognition.com/blog/codemaps) (Cognition, Nov. 2025) | SWE-1.5 oder Claude Sonnet 4.5 zeichnet pro Aufgabe eine kommentierte Karte, vor allem für Menschen; Agenten können sie referenzieren | nicht aus Verhalten gelernt, pro Frage neu erzeugt, kein dauerhafter Standort |
| [Aider Repo-Map](https://aider.chat/docs/repomap.html) | Übersicht der wichtigsten Klassen und Funktionen, ausgewählt per Graph-Ranking, Standardbudget 1.000 Tokens | feste Regel; keine Linien, keine Richtung, kein Standort |
| [CodeMapper](https://github.com/VisualFinesse/codemap), [Repository Intelligence Graph](https://arxiv.org/abs/2601.10112) | deterministische Übersichten für Agenten (Module, Einstiege, Build-Struktur) | feste Regeln, nichts gelernt |
| [LocAgent](https://arxiv.org/abs/2503.09089) | ganzer gerichteter Graph aus Dateien, Klassen und Funktionen als Werkzeug; bis 92,7 % Treffer auf Dateiebene (SWE-bench Lite, Top 5) mit feinjustiertem Qwen2.5-Coder-32B | sucht im ganzen Graphen; keine Auswahl, kein Standort |
| [SweRank](https://arxiv.org/abs/2505.07849) | Suche nach Ähnlichkeit plus Reranking; beim 137M-Retriever liegt die Funktion auf SWE-bench Lite in rund drei von vier Fällen unter den Top 10 | findet Ähnliches, nicht Zusammenhängendes; keine Route |
| [RepoNavigator](https://arxiv.org/abs/2512.20957) (ICML 2026) | per RL trainierter Agent mit genau einem Werkzeug: Sprung zur Definition | starke Bewegung, aber keine Karte und kein Standort; eher Partner als Gegner |
| [LARGER](https://arxiv.org/abs/2605.16352), [RepoNav](https://arxiv.org/abs/2609.08355) | erweitern Suchtreffer im Graphen beziehungsweise ordnen Treffer pro Datei | pro Aufgabe, keine dauerhafte Karte |
| Key Class Identification, z. B. [iFit](https://conf.researchr.org/details/icse-2023/icse-2023-technical-track/29/Identifying-Key-Classes-for-Initial-Software-Comprehension-Can-We-Do-It-Better-) (ICSE 2023) | Rangliste wichtiger Klassen für Einsteiger aus Graph-Metriken | keine Richtung, kein Standort, nicht aus Navigation gelernt |
| [Theory of Code Space](https://arxiv.org/abs/2603.00601) (2026) | Benchmark: Bauen Agenten beim Erkunden ein stimmiges Architekturbild auf? | nur Messung, kein Modell; als Zusatzmessung nutzbar |

**Was neu ist**

1. Das Lernziel: Stationen sind die Stellen, durch die erfolgreiche Lösungswege tatsächlich laufen, nicht die Stellen, die zentral aussehen.
2. Die Struktur: Stationen, gerichtete Linien und ein Standort bilden zusammen ein Navigationsgerüst, das unter 3.000 Tokens bleibt, egal wie groß das Repo ist.
3. Die Messung: Jede Karte tritt im selben Aufbau gegen keine Karte, Regel-Karte, LLM-Karte und Ideal-Karte an.

**Gegenbelege, die wir ernst nehmen**

- Laut der [AGENTS.md-Studie](https://arxiv.org/abs/2602.11988) erhöhen Kontextdateien die Erfolgsquote meist nicht, verteuern Läufe aber um über 20 %. Repo-Übersichten halfen dort nicht. Liniennetz muss deshalb als Navigationswerkzeug wirken, nicht als Text im Prompt, und sich gegen "keine Karte" beweisen.
- In [CodeCompass](https://arxiv.org/abs/2602.20048) nutzten Agenten das Graph-Werkzeug in 58 % der Läufe gar nicht. Der Navigator-Aufbau muss die Karte deshalb sichtbar und verbindlich machen (siehe Navigator).

**Belege dafür:** Mit dem [Repository Intelligence Graph](https://arxiv.org/abs/2601.10112) beantworteten Claude Code, Cursor und Codex Strukturfragen zu acht Repos im Schnitt 12,2 % genauer und 53,9 % schneller. Strukturierte, verlässliche Karten helfen also, Prosa-Übersichten eher nicht.

## Lösungsansatz

Gebaut wird Weg 1: Ein kleines eigenes Modell zeichnet die Karte, und jeder Agent kann sie nutzen. Weg 2 und Weg 3 bleiben spätere Ausbaustufen, weil beide die Karte ohnehin brauchen.

| Weg | Wo das gelernte Modell sitzt | Stärke | Schwäche | Entscheidung |
| --- | --- | --- | --- | --- |
| 1 Kartenzeichner | in der Karte | schnell nützlich, läuft auf der 3090, jeder Agent kann die Karte nutzen | das navigierende Sprachmodell ist nicht das eigene | gewählt |
| 2 Lotse | in einem Navigator mit etwa 4B Parametern und konstantem Kontext | eigenes LLM mit klarer Botschaft | viel Daten- und Trainingsarbeit, starke Konkurrenz durch SweRank und RepoNavigator | später, auf Basis der Karte |
| 3 Ortssinn | in der Attention: Ortscodes der Karte statt Position im Prompt | am nächsten an „Gehirnfunktion wird Architektur“ | Mechanismus existiert allgemein ([WIRE](https://arxiv.org/abs/2509.22259), [Hippoformer](https://iclr.cc/virtual/2026/poster/10008006)); höchstes Risiko | später, als Forschungsexperiment |

**Systemüberblick**

&#91;embedded content: Systemüberblick · Bau und Nutzung der Karte\]

Die Lernsignale braucht nur das Training. Im Betrieb baut das Werkzeug die Karte nach jedem Commit in Sekunden neu; Agent und Ansicht greifen über den MCP-Server darauf zu.

| Komponente | Aufgabe | Technik | Zielzeit |
| --- | --- | --- | --- |
| Straßennetz-Bauer | alle Dateien, Klassen und Funktionen mit Kanten für Aufruf, Import, Vererbung und Enthalten | Python-ast und Jedi für Sprungziele; tree-sitter erst mit weiteren Sprachen; Referenz: [LocAgent](https://github.com/gersteinlab/LocAgent) | unter 60 s pro 1 Mio. Zeilen, danach nur geänderte Dateien |
| Merkmals-Rechner | Code-Embedding und Strukturmerkmale je Funktion | eingefrorener Code-Encoder, z. B. Qwen3-Embedding-0.6B | unter 60 s für 50.000 Funktionen auf der 3090 |
| Kartenzeichner | Stationswert je Funktion, Linienwert je Kante, Einstiege und Enden | PyTorch Geometric, Graph-Transformer | unter 10 s |
| Linienbauer | macht aus den Werten eine Karte mit k Stationen und gerichteten Linien | Algorithmus, keine Lernparameter | unter 5 s |
| Kartenspeicher | Karte als JSON, versioniert pro Commit | Ordner `.liniennetz/` im Repo-Cache | – |
| MCP-Server | Werkzeuge für Karte, Station, Sprung, Folgen und Standort | offizielles MCP-SDK für Python | Antwort unter 200 ms |
| Ansicht | Liniennetz im Browser mit Live-Standort des Agenten | elkjs-Schichtenlayout, optional Export nach LOOM | – |
| Messstand | gleiche Aufgaben und Werkzeuge, nur die Karte wechselt | eigener Harness, Qwen4 über einen llama.cpp-Server | Nachtläufe |

**Datenmodell der Karte**

Eine Karte besteht aus Stationen, Linien, Kanten und dem Standort. Die Zahl der Stationen startet bei k = √N, begrenzt auf 30 bis 200 (N = Zahl der Funktionen); Phase 1 stimmt k fein ab.

```json
{
  "meta": {"commit": "a1b2c3d", "model": "kartenzeichner-v0", "functions": 18432},
  "stations": [
    {"id": "S12", "symbol": "pricing/total.py::compute_total", "score": 0.98,
     "lines": ["L1", "L3"], "role": "umstieg", "events": {"fixes": 12, "last_change_days": 3}}
  ],
  "lines": [
    {"id": "L1", "name": "Bestellung", "start": "S01", "end": "S20", "stops": ["S01", "S07", "S12", "S15", "S20"]}
  ],
  "edges": [{"from": "S07", "to": "S12", "kind": "statisch", "weight": 0.91}],
  "position": {"at": "S12", "from": "S07", "visited": ["S01", "S07", "S12"]}
}
```

Die Richtung einer Linie folgt dem Datenfluss: vom Einstieg (Route, Job, CLI-Befehl, öffentliche API) zum Ende (Datenbank, Antwort, Datei). Eine Station auf zwei oder mehr Linien ist eine Umsteigestation.

## Daten und Labels

Alle Lernsignale sind öffentlich. Echte Fixes und Agenten-Verläufe zeigen, wo Lösungswege durch den Code laufen; Testläufe zeigen, wo Daten wirklich fließen.

| Quelle | Umfang | Rolle im Projekt | Hinweis |
| --- | --- | --- | --- |
| [SWE-Gym](https://arxiv.org/abs/2412.21139) | 2.438 echte Aufgaben aus 11 Python-Repos, mit Umgebung und Tests | Orakel-Test in Phase 0 und Messung von G1, nie Training | rund 200 Aufgaben pro Repo, genug für eine Ideal-Karte je Repo; fest geteilt in Dev, Test und zwei Reserven |
| [SWE-smith](https://arxiv.org/abs/2504.21798) | 50.000 Aufgaben aus 128 Python-Repos, je Repo eine Ausführungsumgebung | Hauptquelle für Labels und Testläufe ab Phase 1 | Fehler sind synthetisch erzeugt, deshalb mit echten Issues mischen |
| [SWE-smith-Verläufe](https://huggingface.co/datasets/SWE-bench/SWE-smith-trajectories) | 5.017 Verläufe von SWE-agent mit Claude 3.7 Sonnet, im Viewer 76.002 Zeilen in drei Formaten | welche Funktionen erfolgreiche Lösungswege besuchen | MIT-Lizenz |
| [SWE-rebench](https://arxiv.org/abs/2505.20411) | über 21.000 echte Python-Aufgaben mit Umgebung, laufend neue | echte Issues fürs Training, ohne die 11 SWE-Gym-Repos; frische Aufgaben für die Abschlussmessung | Lizenz vor Nutzung prüfen |
| [DyPyBench](https://arxiv.org/abs/2403.00539) | 50 lauffähige Python-Projekte, 681.000 Zeilen, 30.000 Tests | Laufzeit-Aufrufgraphen ohne eigenen Docker-Aufbau | ab Version 1 |
| SWE-bench Lite und Verified | 300 beziehungsweise 500 Aufgaben aus 12 Repos | nur Test, nie Training | bekannte Repos, Kontamination möglich |
| [Loc-Bench](https://arxiv.org/html/2503.09089v2) | 560 Aufgaben: 242 Bugs, 150 Features, 139 Performance, 29 Security | nur Test | Bug-Issues nach Oktober 2024 |
| [MULocBench](https://arxiv.org/abs/2509.25242) | 1.100 Issues aus 46 Projekten, auch Konfiguration und Doku | nur Test, schwerer Teil | beste Verfahren unter 40 % Acc@5 auf Dateiebene |

**Definitionen der Labels**

1. **Lösungsweg einer Aufgabe:** die Funktionen, die ein erfolgreicher Verlauf öffnet, in Reihenfolge, plus die Funktionen, die der echte Fix ändert. Ein angezeigter Ausschnitt zählt für eine Funktion, wenn mindestens die Hälfte ihrer Zeilen sichtbar war. Ohne Verlauf gilt der kürzeste gerichtete Pfad im Straßennetz vom Einstieg zur Fix-Funktion.
2. **Einstieg einer Aufgabe:** die erste Funktion, die das Issue nennt (Name oder Stacktrace). Fehlt sie, gilt die nächste öffentlich erreichbare Funktion über der Fix-Funktion.
3. **Stationswert einer Funktion:** der Anteil der Trainingsaufgaben ihres Repos, deren Lösungsweg sie berührt, umgerechnet in ein Rang-Perzentil zwischen 0 und 1 pro Repo.
4. **Linienwert einer Kante A→B:** der Anteil der Lösungswege, in denen B direkt auf A folgt, in Aufrufrichtung.
5. **Einstiege und Enden einer Linie:** Funktionen, die von außen erreichbar sind (Route, CLI-Befehl, Job, öffentliche API), beziehungsweise Funktionen, die Daten nach außen geben (Datenbank, Datei, Antwort). Zuerst per Regeln über Dekoratoren und Aufrufe, ab Version 1 bestätigt durch Testläufe.
6. **Laufzeitkanten (ab Version 1):** Aufrufpaare aus Testläufen mit Häufigkeit, erfasst mit `sys.monitoring` ab Python 3.12, sonst mit `sys.setprofile`. Kanten, die nur zur Laufzeit auftauchen, sind das Lernziel für die Kantenvorhersage.

**Splits und Schutz vor Datenlecks**

- Getrennt wird nach Repos: SWE-smith-Repos werden fest per Hash des Namens aufgeteilt, 100 für Training, 14 für Validierung, 14 für Test.
- Repos aus SWE-Gym, SWE-bench, Loc-Bench und MULocBench kommen nie ins Training; an den SWE-Gym-Repos werden G0 und G1 gemessen. Eine Namensliste prüft das automatisch vor jedem Trainingslauf.
- SWE-Gym wird fest und nach Repo geschichtet geteilt: 100 Dev-Aufgaben zum Abstimmen von Prompt und Harness, 560 Testaufgaben, Reserve A mit 150 Aufgaben für eine Grauzone bei G0 und Reserve B mit 150 Aufgaben für eine Wiederholung bei G1. Testaufgaben laufen erst nach dem Freeze (siehe Statistik und Protokoll).
- Die Ideal-Karte für eine Aufgabe nutzt nur Lösungswege anderer Aufgaben desselben Repos, die keine ihrer Fix-Funktionen berühren (leave-one-function-out). So kann die Karte das Ziel nicht über ähnliche Aufgaben verraten.
- Die Abschlussmessung nutzt zusätzlich nur Aufgaben, die nach dem Release von Qwen4 (4. Dezember 2026) entstanden sind.
- Drei automatische Tests laufen bei jedem Datenbau: keine Überschneidung der Repo-Listen, keine Aufgabe nutzt ihren eigenen Fix, Stichtag eingehalten.
- Ablation zur Herkunft: Labels nur aus synthetischen Fehlern gegen Labels aus synthetischen und echten Issues.

## Modell: Kartenzeichner

Der Kartenzeichner bewertet jede Funktion und jede Kante eines Repos in einem Durchgang. Ein fester Algorithmus, der Linienbauer, macht daraus die Karte. Alle Zahlen unten sind Startwerte, die Phase 1 abstimmt.

**Eingabe**

- **Graph:** Knoten sind Funktionen und Methoden, dazu Klassen und Dateien als Gruppenknoten. Kanten sind Aufruf, Import, Vererbung und Enthalten, ab Version 1 auch Laufzeitkanten.
- **Code-Embedding:** aus Signatur, Docstring und den ersten 256 Tokens des Rumpfs, mit eingefrorenem Encoder (768–1.024 Dimensionen), einmal vorberechnet.
- **Pfad- und Namensmerkmale:** Verzeichnistiefe, Ordnertypen wie `api/`, `cli/`, `tests/`, Dekoratoren.
- **Strukturmerkmale:** Ein- und Ausgrad, PageRank, Abstand zu Einstiegen und Enden, Zahl erreichbarer Funktionen, Zeilen.
- **Git-Merkmale (optional):** Zahl der Fix-Commits und Änderungen der letzten 12 Monate.
- **Positionscodes:** 16 Dimensionen Random-Walk-Kodierung (RWSE).

**Architektur**

- Aufbau nach GraphGPS: 8 Schichten mit Breite 512, jede mit lokalem Message Passing (GATv2) und globaler linearer Attention. Das ergibt rund 30 Mio. trainierbare Parameter.
- Große Repos werden im Training in Teilgraphen von etwa 20.000 Knoten mit Randzone zerlegt (METIS). Die Inferenz läuft auf dem ganzen Graphen.
- Warum ein Graph-Modell: Es sieht das ganze Repo auf einmal und lernt Muster wie „liegt zwischen Einstieg und Datenbank“, die in keinem Einzelmerkmal stecken.

**Ausgaben**

1. Stationswert je Funktion zwischen 0 und 1.
2. Linienwert je Kante zwischen 0 und 1.
3. Rolle je Funktion: Einstieg, Ende oder Durchgang.
4. Ab Version 1: Wahrscheinlichkeit einer versteckten Laufzeitkante für Kandidatenpaare.

**Training**

- Verlust: ListNet-Ranking für Stationswerte pro Repo plus gewichtete Kreuzentropie für Kanten und Rollen, Gewichte 1 : 0,5 : 0,25.
- AdamW mit Lernrate 3e-4 und Cosine-Abfall, höchstens 30 Epochen, Early Stopping auf NDCG@k der Validierungs-Repos.
- Zeitbedarf: Embeddings für alle Repos einmalig 1–2 Stunden, ein Training unter 3 Stunden auf der 3090.

**Pflicht-Baselines im Modellbau**

- PageRank-Wert als reine Regel.
- LightGBM auf denselben Merkmalen, ohne Graph-Netz. Schlägt das Graph-Modell LightGBM nicht deutlich, wird LightGBM ausgeliefert: Es ist ebenfalls ein eigenes Modell und schneller.

**Linienbauer (Dekodierung)**

1. Wähle die k Funktionen mit dem höchsten Stationswert. Direkte Nachbarn werden zu einer Station zusammengelegt, außer beide liegen über 0,9.
2. Starte an jedem vorhergesagten Einstieg eine Beam-Suche mit Breite 4 entlang der Kanten mit dem höchsten Linienwert, bis ein Ende erreicht ist.
3. Fasse Pfade, die sich zu mehr als 60 % überdecken, zu einer Linie zusammen; behalte höchstens 12 Linien.
4. Eine Station auf zwei oder mehr Linien wird Umsteigestation. Stationen ohne Linie hängen als Abzweig an der nächsten Linie.
5. Gib die Karte als JSON und als Text mit höchstens 3.000 Tokens aus.

**Prüfung ohne Agent** (vor jedem Navigationstest)

- NDCG@k der Stationswerte gegen die Ideal-Karte.
- Abdeckung: Anteil der Fix-Funktionen, die höchstens zwei Kanten von einer Station entfernt liegen. Startziel: mindestens 80 %.

## Navigator, Werkzeuge und MCP-Schnittstelle

Im Messstand und im fertigen Werkzeug nutzt der Agent dieselben Werkzeuge. Karte und Standort stehen in jedem Schritt im Kontext, damit der Agent sie nicht übersehen kann.

**Navigator im Messstand**

- **Modell:** Qwen4 (35B-A3B), quantisiert, über einen llama.cpp-Server mit OpenAI-kompatibler API. Temperatur 0, Prompt-Caching an. Werkzeugaufrufe laufen nativ über die Option --jinja; liefert eine Probe weniger als 19 von 20 gültige Aufrufe, nutzen alle Bedingungen ein Textprotokoll.
- **Budget pro Aufgabe:** höchstens 30 Schritte und 64.000 Tokens Kontext.
- **Ausgabe:** eine Rangliste von bis zu 10 Funktionen im Format `datei.py::Klasse.methode`, je Treffer eine Zeile Begründung.
- **Basiswerkzeuge in allen Bedingungen:** `oeffne(datei, von, bis)`, `suche(text)` mit ripgrep und höchstens 20 Treffern, `springe(symbol)` als Sprung zur Definition über Jedi.
- **Zusätzlich in Kartenbedingungen:** die Karte im System-Prompt, die Kartenwerkzeuge unten und die Zeile „Du bist hier: …“ in jeder Werkzeug-Antwort.
- **Fairness:** Jede Karte bekommt dasselbe Budget von höchstens 3.000 Tokens und dasselbe Textformat. Die Bedingung „keine Karte“ nutzt denselben Prompt ohne Kartenteil.
- **Gegen das Ignorieren der Karte:** Der Prompt verlangt, zuerst die Karte zu lesen und den Weg über Stationen zu begründen. Der Harness zählt Kartenzugriffe je Lauf und weist Läufe ohne Kartenzugriff getrennt aus.

**Werkzeuge der MCP-Schnittstelle**

| Werkzeug | Eingabe | Antwort |
| --- | --- | --- |
| `karte` | Zoom: Linien oder Stationen | Liniennetz als Text mit IDs, höchstens 3.000 Tokens |
| `station` | Stations-ID | Hauptfunktion (höchstens 80 Zeilen), Linien, Nachbarn davor und danach, Git-Ereignisse |
| `gehe_zu` | Station oder Symbol | setzt den Standort und liefert die Station |
| `folge` | Linie, Richtung (stromab oder stromauf), Zahl der Schritte | die nächsten Stationen auf der Linie samt Zwischenfunktionen |
| `wo_bin_ich` | – | Standort, Herkunft und besuchte Stationen |
| `finde_station` | Freitext | die 5 passendsten Stationen als Einstiegshilfe |

Phase 0 nutzt davon nur `station`; die Karte selbst steht im System-Prompt. Die übrigen Werkzeuge kommen mit dem Werkzeugbau in Phase 2.

**Betrieb als Werkzeug**

- **CLI:** `liniennetz build` baut die Karte, `liniennetz serve` startet MCP-Server und Ansicht, `liniennetz update` läuft als Git-Hook.
- **Einbindung:** kopierbare Konfiguration für Claude Code, Qwen Code und OpenCode im README.
- **Live-Ansicht:** Der MCP-Server teilt den Standort per WebSocket mit der Browser-Ansicht, sodass man dem Agenten beim Navigieren zusieht.
- **Aktualisierung:** Nach einem Commit werden nur geänderte Dateien neu geparst und eingebettet. Das Modell läuft danach einmal über den ganzen Graphen, in unter 10 s.

## Evaluation

Das Projekt gilt als Erfolg, wenn die gelernte Karte im selben Aufbau die Regel-Karte um mindestens 5 Punkte Acc@5 auf Funktionsebene schlägt und mit der LLM-Karte mindestens gleichzieht. Fällt G0 nur knapp positiv aus, gelten niedrigere Schwellen, die ebenfalls schon feststehen (siehe Zielwerte). Alle Schwellen stehen hier vorab fest und werden nach den Ergebnissen nicht verschoben.

**Vergleichsbedingungen** (gleicher Navigator, gleiche Basiswerkzeuge, gleiches Kartenbudget)

| Kürzel | Bedingung | Zweck | ab Phase |
| --- | --- | --- | --- |
| K0 | keine Karte | Untergrenze; in Phase 0 auf 150 der 560 Testaufgaben | 0 |
| K1 | Regel-Karte: Ausgabe von aider --show-repo-map mit 3.000 Tokens, pro Aufgabe am Basis-Commit gebaut | wichtigster Gegner | 0 |
| K2 | ganzer Graph als Werkzeug, wie bei LocAgent | Struktur ohne Auswahl | 2 |
| K3 | LLM-Karte: Qwen4 wählt die Stationen aus Dateizusammenfassungen; Stichprobe auch mit einem Frontier-Modell | zweiter Hauptgegner, Baukosten mitmessen | 0 |
| K4 | Ideal-Karte aus Lösungswegen anderer Aufgaben ohne gemeinsame Fix-Funktionen | Obergrenze, nur wo Verläufe existieren | 0 |
| K4s | Ideal-Karte wie K4, aber ohne die Fix-Funktionen der Aufgabe | prüft, ob die Karte bei der Orientierung hilft oder nur die Lösung zeigt; Nebenanalyse auf 280 Testaufgaben | 0 |
| K5 | gelernte Karte | unser System | 1 |
| K6 | gelernte Karte mit LightGBM statt Graph-Modell | Ablation des Modells | 1 |

**So entsteht die LLM-Karte K3:** Qwen4 fasst jede Datei einmal pro Repo in höchstens zwei Sätzen (bis 120 Tokens) zusammen. Danach wählt es aus den Zusammenfassungen und den Funktionslisten k Stationen, im selben JSON-Format wie K5; die Linien baut wie bei allen Karten der Linienbauer. Weil sich ein Repo zwischen den Aufgaben verändert, wählt Qwen4 die Stationen pro Zeitabschnitt neu, drei Abschnitte je Repo. Fehlen nach dem Abgleich mit dem Commit einer Aufgabe mehr als 10 % der Stationen, wählt es für diese Aufgabe neu. Bauzeit und verbrauchte Tokens werden mitgemessen.

**Testmengen**

- **Phase 0:** 560 echte Testaufgaben aus den 11 Repos von SWE-Gym, etwa gleich viele pro Repo, dazu 100 Dev-Aufgaben und zwei Reserven mit je 150 (siehe Splits); vorab ausgeschlossen werden Aufgaben ohne Fix-Funktion oder mit mehr als fünf Fix-Funktionen, weil Acc@5 dort nicht erreichbar ist. G1 misst auf denselben 560 Testaufgaben.
- **Phase 2 (Abschluss):** Loc-Bench (560), eine Stichprobe von 300 Aufgaben aus MULocBench mit Funktionsbezug, die 14 Test-Repos aus SWE-smith und 100–200 frische Aufgaben nach dem 4. Dezember 2026.
- **Schwere Fälle:** Aufgaben, deren Fix-Funktion mindestens drei Aufrufkanten vom Einstieg entfernt liegt oder deren Issue keine Funktion nennt.
- **Externe Referenzen:** veröffentlichte Zahlen von SweRank und RepoNavigator auf denselben Benchmarks; ein Frontier-Agent auf einer Stichprobe von 100 Aufgaben über die API.

**Metriken**

- **Primär:** Acc@5 auf Funktionsebene. Ein Fall zählt nur, wenn alle geänderten Funktionen unter den ersten fünf Treffern liegen.
- **Sekundär:** Acc@1 und Acc@10 auf Funktionsebene, Acc@5 auf Dateiebene, Tokens pro Aufgabe (gesendete plus erzeugte Tokens, Cache-Treffer mitgezählt), Schritte, Laufzeit, Anteil der Läufe mit Kartennutzung.
- **Werkzeug:** Bauzeit pro 1 Mio. Zeilen, Zeit für ein Update, Kartengröße in Tokens, Speicherbedarf.
- **Karte ohne Agent:** NDCG@k gegen die Ideal-Karte und Abdeckung der Fix-Funktionen.

**Zielwerte**

| Ziel | Vergleich | Schwelle |
| --- | --- | --- |
| Muss 1 | K5 gegen K1, alle Testaufgaben | mindestens +5 Punkte, 95-%-Intervall komplett über 0 |
| Muss 2 | K5 gegen K1, schwere Fälle | mindestens +10 Punkte |
| Muss 3 | K5 gegen K3 | höchstens 1 Punkt schlechter, mindestens 20-mal schneller gebaut |
| Muss 4 | K5 gegen K0 | mindestens +5 Punkte bei höchstens gleich vielen Tokens |
| Schlagzeile | K5 gegen Frontier-Agent, 100 Aufgaben | höchstens 5 Punkte Rückstand bei höchstens 10 % der Tokens |
| Werkzeug | Bau, Update, Größe | unter 2 Minuten pro 1 Mio. Zeilen, unter 10 s, höchstens 3.000 Tokens |

Endet G0 mit „weiter mit angepassten Zielen“, gelten diese vorab festgelegten Schwellen: Muss 1 mindestens +3 Punkte, Muss 2 mindestens +6 Punkte. Alle übrigen Zielwerte bleiben.

**Statistik und Protokoll**

- Alle Bedingungen laufen auf denselben Aufgaben, also gepaart. Unterschiede prüft ein McNemar-Test; dazu kommt ein Bootstrap-Intervall mit 10.000 Ziehungen, für G0 mit 90 %, für die Zielwerte mit 95 %.
- Trennschärfe von G0, geprüft mit 20.000 simulierten Durchläufen: Mit 560 Testaufgaben gibt die Regel ohne echten Vorteil in 2–5 % der Fälle grünes Licht. Bei einem echten Vorsprung von 9 Punkten fällt sie zu 95–97 % positiv aus, bei 6 Punkten zu 70–74 %. 700 Aufgaben brächten kaum mehr. Auf den schweren Fällen (geschätzt 200 Aufgaben) reicht deshalb erst ein Vorsprung von 15 Punkten allein für ein Weiter.
- Vorregistrierung: Abgestimmt wird nur auf Dev-Aufgaben, mit höchstens zwei Änderungen am Prompt. Vor dem ersten Testlauf friert ein Commit Testliste, Prompt, Code, Modelldatei und Serverstart per Hash ein; der Harness verweigert Testläufe, sobald sich davon etwas ändert. Ein Fehler im Harness heißt: beheben, neu einfrieren, alle Testläufe von vorn.
- Temperatur 0, ein Lauf pro Aufgabe. Vor dem Freeze läuft K0 zweimal auf 30 Dev-Aufgaben; die Übereinstimmung soll mindestens 90 % betragen. Ab Phase 2 läuft zusätzlich eine Stichprobe von 50 Aufgaben mit drei Seeds bei Temperatur 0,7, um die Streuung zu schätzen.
- Jeder Lauf wird vollständig als JSONL protokolliert, auch abgebrochene. Ausgeschlossen wird nichts nachträglich. Fällt der Server aus, bricht der Lauf ab und setzt später fort; ein Ausfall zählt nie als Fehltreffer.
- Rechenaufwand in Phase 0: etwa 2.100 Testläufe und 800 Dev-Läufe. Der Dev-Pilot misst die Zeit pro Lauf; passt die Hochrechnung nicht in zehn Nächte, greift die Streichliste für Phase 0, nie bei K1, K3 und K4 auf den Testaufgaben.

## Umsetzungsplan

Der Plan umfasst 16 Wochen mit etwa 200 Stunden, aufgeteilt in vier Phasen. Jede Woche endet mit einem prüfbaren Ergebnis. Einen Umsetzungsplan auf Aufgabenebene gibt es immer nur für die nächste Phase; für Phase 0 liegt er als eigene Datei vor. Die Einrichtung aus W1 lässt sich in die Feiertage vorziehen. Beispielkalender: Start am Montag, 4. Januar 2027, Launch am 25. April 2027; mit zwei Pufferwochen für Prüfungen am 9. Mai 2027.

&#91;embedded content: Roadmap · vier Phasen, drei Entscheidungspunkte\]

G0 ist der wichtigste Punkt: Er kostet drei Wochen und entscheidet, ob die restlichen dreizehn in ein gelerntes Modell fließen.

**Phase 0: Orakel-Test (W1–3, etwa 40 Stunden)**

| Woche | Arbeitspaket | Fertig, wenn |
| --- | --- | --- |
| W1 | Projektgerüst mit uv, pytest und GitHub Actions | die Tests laufen grün, auch in der CI |
| W1 | Qwen4 über llama-server mit --jinja für Werkzeugaufrufe, OpenAI-API und Prompt-Caching; Durchsatz mit einem und mit zwei Slots verglichen | in 20 Probeläufen sind mindestens 19 Werkzeugaufrufe gültig, sonst gilt das Textprotokoll; Tokens pro Sekunde gemessen |
| W1 | Aufteilung von SWE-Gym, nach Repo geschichtet: 100 Dev-, 560 Test- und zweimal 150 Reserveaufgaben; alle Aufgaben mit Fix-Funktionen speisen die Ideal-Karte | die Listen liegen mit Hash im Repo |
| W1 | Straßennetz mit Python-ast und Jedi, Export als JSON | mindestens 95 % der vom Patch geänderten Python-Dateien lassen sich parsen; Jedi bestätigt mindestens 80 % der Kanten; ein Repo baut in unter 60 s |
| W2 | Fixes auf Funktionen abbilden, Einstieg aus dem Issue lesen, Lösungsweg ableiten | 20 Dev-Aufgaben von Hand geprüft, mindestens 90 % korrekt |
| W2 | Ideal-Karten K4 und K4s (leave-one-function-out) und Linienbauer v0 | Leck-Test grün; ein Offline-Vortest zeigt, ob die Ideal-Karte mehr Fix-Funktionen abdeckt als die Regel-Karte |
| W2 | Regel-Karte K1 pro Aufgabe per aider --show-repo-map, LLM-Karte K3 mit Qwen4 pro Zeitabschnitt | Karten für alle Dev-, Test- und Reserve-A-Aufgaben gebaut, Bauzeiten gemessen |
| W2 | Harness mit Basis- und Kartenwerkzeugen, Standortzeile und JSONL-Protokoll; Dev-Pilot auf 100 Aufgaben mit höchstens zwei Prompt-Änderungen | Dev-Läufe in allen Bedingungen ohne Absturz; Zeit pro Lauf gemessen; Determinismus-Check mit mindestens 90 % Übereinstimmung |
| W3 | Freeze: Vorregistrierung mit Hashes von Testliste, Prompt, Code, Modelldatei und Serverstart | Vorregistrierung im Repo; der Harness verweigert Testläufe bei Abweichungen |
| W3 | Nachtläufe: K1, K3 und K4 auf 560 Testaufgaben, K0 auf 150, K4s auf 280; Zwischenhalt nach 50 Aufgaben nur zur Fehlersuche | alle Läufe protokolliert |
| W3 | Auswertung mit gepaarter Statistik und schweren Fällen; bei Grauzone Reserve A; Ergebnis-Memo auf zwei Seiten | Entscheidung G0 ist mit Zahlen begründet |

**Phase 1: Kartenzeichner v0 (W4–9, etwa 75 Stunden)**

| Woche | Arbeitspaket | Fertig, wenn |
| --- | --- | --- |
| W4 | Label-Pipeline für die SWE-smith-Repos plus echte Issues aus SWE-rebench, ohne die 11 SWE-Gym-Repos; Splits per Hash | Datensatzkarte geschrieben, drei Leck-Tests grün |
| W5 | Merkmale: Embeddings vorberechnen, Strukturmerkmale, RWSE; Datensätze für PyTorch Geometric | jedes Repo lädt in unter 5 s |
| W6 | Baselines PageRank und LightGBM, Graph-Modell v0 mit GATv2; Mini-Navigationstest mit der LightGBM-Karte auf drei Validierungs-Repos | NDCG@k aller drei in einer Tabelle und ein erstes Navigationssignal; schließt LightGBM schon zwei Drittel der Lücke, wird W7 zum Puffer |
| W7 | Graph-Transformer mit ListNet; Suche über Breite, Schichten und Lernrate in höchstens 12 Läufen | beste Konfiguration fest eingecheckt |
| W8 | Linienbauer final, Textformat der Karte, Prüfung ohne Agent | Abdeckung der Fix-Funktionen mindestens 80 % |
| W9 | Navigationstest mit K5 und K6 auf den 560 Testaufgaben aus Phase 0, gepaart mit den eingefrorenen Läufen von K1, K3 und K4; Modellauswahl vorher nur auf Validierungs-Repos | Entscheidung G1 ist mit Zahlen begründet |

**Phase 2: Werkzeug und Messung (W10–13, etwa 50 Stunden)**

| Woche | Arbeitspaket | Fertig, wenn |
| --- | --- | --- |
| W10 | MCP-Server mit sechs Werkzeugen, CLI und inkrementelles Update | Claude Code und Qwen Code nutzen die Werkzeuge in einem Test-Repo; ein Update dauert unter 10 s |
| W11 | Browser-Ansicht mit elkjs und Live-Standort; Demo-Karten für Django, FastAPI und PyTorch | Ansicht lädt in unter 2 s, Standort aktualisiert sich live |
| W12 | Abschlussläufe aller Bedingungen, Frontier-Stichprobe über die API, Ablationen (k, ohne Embeddings, ohne Git, nur synthetische Labels) | alle Läufe protokolliert |
| W13 | Auswertung und Ergebnistabelle; Probelauf mit 3–6 Kollegen (je zwei Aufgaben in einem fremden Repo, mit und ohne Karte) | Entscheidung G2 ist mit Zahlen begründet |

**Phase 3: Veröffentlichung (W14–16, etwa 35 Stunden)**

| Woche | Arbeitspaket | Fertig, wenn |
| --- | --- | --- |
| W14 | Hugging Face: Modell, Datensatz und schwere Fälle mit Karten; Lizenzen geprüft. GitHub: README mit GIF, Installation per pip oder `uvx`, MCP-Konfigurationen | eine fremde Person installiert und nutzt es nach README in unter 10 Minuten |
| W15 | Technischer Bericht (6–8 Seiten) und Blogpost mit interaktiven Karten | beide gegengelesen |
| W16 | Launch auf Hacker News, r/LocalLLaMA, X, Bluesky und LinkedIn; Autoren verwandter Arbeiten anschreiben | alles live; `make reproduce` erzeugt die Ergebnistabelle neu |

## Entscheidungspunkte

Drei feste Entscheidungspunkte sorgen dafür, dass ein Scheitern spätestens nach drei Wochen sichtbar und billig ist. Die Schwellen gelten so, wie sie hier stehen.

| Punkt | Termin | Weiter, wenn | Grauzone | Sonst |
| --- | --- | --- | --- | --- |
| G0 | Ende W3 (24. Januar 2027) | Ideal-Karte liegt auf den 560 Testaufgaben mindestens 7,5 Punkte vor der Regel-Karte, die untere Grenze des gepaarten 90-%-Intervalls liegt über 0, und sie liegt vor der LLM-Karte. Mit angepassten Zielen (Muss 1: +3, Muss 2: +6) geht es weiter bei 4,5 bis 7,5 Punkten unter denselben Bedingungen oder bei mindestens 15 Punkten auf den schweren Fällen | jeder andere Ausgang: Reserve A mit 150 Aufgaben laufen lassen und einmal mit allen Daten neu entscheiden; bleibt es Grauzone, gilt „Sonst“. Liegt die LLM-Karte vorn, ist Ausweichpfad 4 der erste Kandidat | Vorsprung unter 2 Punkten und auf schweren Fällen unter 10: kein gelerntes Modell, weiter mit einem der Ausweichpfade unten |
| G1 | Ende W9 (7. März 2027) | gelernte Karte schließt auf den 560 Testaufgaben mindestens zwei Drittel der Lücke zwischen Regel- und Ideal-Karte; die Läufe von K1 und K4 aus Phase 0 gelten weiter, solange Harness, Prompt und Modelldatei unverändert sind, sonst werden sie neu gerechnet | ein bis zwei Drittel: Laufzeitkanten und mehr echte Issues als Labels nachziehen (zwei Wochen), dann auf Reserve B neu messen | unter einem Drittel: LightGBM-Variante ausliefern, Graph-Modell als Forschungsvorschau |
| G2 | Ende W13 (4. April 2027) | Muss 1 bis 4 und die Werkzeugziele sind erfüllt | teilweise erfüllt: Release als Forschungsvorschau mit ehrlichen Zahlen | Muss 1 verfehlt: nicht als neu verkaufen; Bericht veröffentlichen, Werkzeug als Hilfsmittel |

**Ausweichpfade nach einem negativen G0**

1. **Werkzeug ohne gelerntes Modell:** Regel-Karte plus Linien, Standort und Live-Ansicht. Kleiner, aber sofort nützlich und in vier Wochen fertig.
2. **Befund veröffentlichen:** ein Kurzbericht, dass Landmarken über Graph-Ranking hinaus nichts bringen. Das ist ein ehrliches, zitierbares Ergebnis.
3. **Anderer Hebel:** prüfen, ob Linien und Richtung allein helfen, auch wenn die Auswahl der Stationen nichts bringt.
4. **LLM-Karte als Lehrer, wenn sie vorn liegt:** Ein kleines Modell lernt, die Stationswahl von Qwen4 nachzubilden. Das Werkzeug liefert dann die Qualität der LLM-Karte lokal und ohne Wartezeit, mit eigenem Modell.

**Wenn die Zeit knapp wird**

Termine werden nicht verschoben, stattdessen schrumpft der Umfang. Gestrichen wird in dieser Reihenfolge:

1. Kollegen-Probelauf in W13
2. Bedingung K2 (ganzer Graph)
3. Laufzeitkanten (auf Version 1.1 verschoben)
4. MULocBench-Stichprobe von 300 auf 150 Aufgaben
5. Technischer Bericht (nur Blogpost und Ergebnistabelle)

Innerhalb von Phase 0 gilt eine eigene Reihenfolge: K4s von 280 auf 140 Aufgaben, K0 von 150 auf 75, Dev-Pilot von 100 auf 50 Aufgaben. K1, K3 und K4 auf den 560 Testaufgaben werden nie gekürzt.

## Risiken und Gegenmaßnahmen

Das größte Risiko ist, dass auch eine ideale Karte kaum hilft. Genau das prüft der Orakel-Test zuerst.

| Risiko | Wahrscheinlichkeit | Gegenmaßnahme | Frühwarnzeichen |
| --- | --- | --- | --- |
| Ideal-Karte hilft kaum | mittel | Orakel-Test vor jedem Modellbau, Ausweichpfade bei G0 | Vorsprung unter 2 Punkten nach W3 |
| Ideal-Karte gewinnt nur, weil sie die Lösung zeigt | mittel | leave-one-function-out; Nebenbedingung K4s ohne die Fix-Funktionen der Aufgabe | K4 klar vorn, K4s kaum besser als K1 |
| Abstimmen auf der Testmenge schönt G0 | mittel | Dev-Split zum Abstimmen, Vorregistrierung per Hash vor dem ersten Testlauf, Reserve B für G1 | Änderungen am Messstand nach dem Freeze; der Harness bricht dann ab |
| LLM-Karte ist gleich gut | mittel | Botschaft „gleich gut, aber lokal, 20-mal schneller, immer aktuell“; Mischform: Modell wählt Stationen, LLM benennt sie; Ausweichpfad 4 | K3 mindestens gleichauf mit K4 in G0 oder mit K5 in G1 |
| Agent ignoriert die Karte | mittel | Karte im Prompt, Standortzeile in jeder Antwort, Begründung über Stationen verlangt; Kartennutzung wird gemessen | weniger als 70 % der Läufe greifen auf die Karte zu |
| Werkzeugaufrufe von Qwen4 unzuverlässig | niedrig bis mittel | Probe mit 20 Aufrufen; sonst Textprotokoll für alle Bedingungen | weniger als 19 von 20 gültigen Aufrufen |
| Benchmarks gesättigt oder kontaminiert | hoch auf Dateiebene | Funktionsebene, schwere Fälle, MULocBench und Aufgaben nach dem 4. Dezember 2026; in Phase 0 vorab festgelegt: Liegt K0 auf Dev über 75 %, entscheidet G0 nur auf den schweren Fällen | K0 liegt auf einer Testmenge schon über 75 % |
| Synthetische Fehler verzerren die Labels | mittel | Orakel-Test auf echten Issues (SWE-Gym); echte Issues aus SWE-rebench beimischen; Ablation synthetisch gegen gemischt | großer Unterschied zwischen beiden Varianten in W9 |
| Statische Analyse verfehlt Python-Dynamik | mittel | Jedi für Namensauflösung und Kantenprüfung, Laufzeitkanten ab Version 1 | weniger als 95 % der geänderten Dateien parsen, oder Jedi bestätigt unter 80 % der Kanten |
| Messläufe dauern zu lange | mittel | Prompt-Caching, zwei Server-Slots, Uni-Cluster, Streichliste für Phase 0 | Hochrechnung aus dem Dev-Pilot passt nicht in zehn Nächte |
| Serverausfall in Nachtläufen | mittel | Lauf bricht ab, statt Fehltreffer zu zählen; Neustart-Schleife; Fortsetzen ab der offenen Aufgabe | Abbrüche mit „Server nicht erreichbar“ |
| Läufe nicht reproduzierbar | niedrig | Temperatur 0, fester Seed, Determinismus-Check vor dem Freeze, gepaarte Auswertung | Übereinstimmung unter 90 % bei 30 Dev-Aufgaben |
| Zeitmangel durch Studium, Prüfungen und Job | hoch | Streichliste, zwei Pufferwochen, wöchentliche Durchsicht | zwei Wochen in Folge unter 8 Stunden |
| Jemand veröffentlicht vorher Ähnliches | niedrig bis mittel | Orakel-Ergebnis nach G0 als kurzen Blogpost veröffentlichen und so den Zeitpunkt sichern | neues Paper mit gelernten Stationen: abgrenzen und zitieren |
| Lizenzen der Daten | niedrig | vor dem Release prüfen; nur abgeleitete Labels veröffentlichen, keine Rohverläufe | Lizenz unklar |
| Kollegen arbeiten nicht in Python | hoch | Parser über tree-sitter sprachneutral halten; TypeScript als erste Erweiterung | Feedback im Probelauf in W13 |

## Ressourcen

Das Projekt kommt mit der vorhandenen Hardware aus und braucht vom Budget von 1.000 € voraussichtlich höchstens 700 €.

**Zeit**

- Wochenrhythmus: zwei Abende mit je etwa 2,5 Stunden plus ein Block von 5–7 Stunden am Wochenende.
- Messläufe laufen nachts und kosten keine Arbeitszeit, nur Planung.
- Jeden Sonntag 30 Minuten Durchsicht: Stand gegen Plan, nächste Woche festlegen, Streichliste prüfen.

**Hardware**

- **RTX 3090:** tagsüber Entwicklung und Training, nachts Messläufe mit Qwen4. Beides gleichzeitig geht nicht, weil Qwen4 den Großteil des Grafikspeichers belegt. Phase 0 braucht etwa 2.900 Läufe, bei 60–90 s pro Lauf also fünf bis acht Nächte; mit zwei Server-Slots weniger.
- **Ryzen 9 5950X mit 32 GB RAM:** Parsen, Graphbau, LightGBM und Testläufe für Laufzeitkanten.
- **Uni-Cluster mit 48 GB VRAM (optional):** parallele Messläufe in Phase 2. Der Zugang wird in W1 geklärt.
- **Speicher:** grob 200–500 GB freier SSD-Platz für Daten, Embeddings und Umgebungen (Schätzung, in W1 prüfen). Phase 0 braucht davon etwa 50–100 GB für die Arbeitsbäume der rund 1.000 SWE-Gym-Aufgaben.

**Budget**

| Posten | Betrag | Zweck |
| --- | --- | --- |
| API: Frontier-Agent auf 100 Aufgaben | 150–250 € | Vergleich für die Schlagzeile |
| API: LLM-Karten mit einem Frontier-Modell für 5–10 Repos | 100–200 € | fairer Vergleich mit K3 |
| Cloud-CPU für Testläufe, nur ohne Uni-Cluster | 0–150 € | Laufzeitkanten |
| Strom für etwa 30 Nachtläufe | rund 50 € | Messläufe auf der 3090 |
| Reserve | mindestens 300 € | Wiederholungsläufe und Unvorhergesehenes |

## Veröffentlichung und Sichtbarkeit

Sichtbar wird das Projekt durch Bilder, die man teilt, und durch Zahlen, die man nachrechnen kann. Die Kernbotschaft lautet: Gib deinem lokalen Modell einen U-Bahn-Plan für deine Codebase.

**Release-Paket (W14–16)**

| Ort | Inhalt |
| --- | --- |
| Hugging Face, Modell | Gewichte des Kartenzeichners, Modellkarte mit Zahlen, Grenzen und Lizenz |
| Hugging Face, Datensatz | Stationen und Linien für die Trainings-Repos, schwere Testfälle mit Definition |
| Hugging Face, Space | interaktive Karte eines Beispiel-Repos, vorberechnet, läuft ohne GPU |
| GitHub | Werkzeug mit README und GIF, Installation per pip oder `uvx`, MCP-Konfigurationen, `make reproduce` |
| Blog (Deutsch und Englisch) | Geschichte von der Stadt zur Codebase, interaktive Karten von Django, FastAPI und PyTorch, Ergebnistabelle, Grenzen |
| arXiv | technischer Bericht mit 6–8 Seiten |

**Launch-Plan**

1. **Nach G0 (Ende Januar):** kurzer Blogpost „Wie viel hilft eine ideale Karte?“ mit dem Orakel-Ergebnis. Das sichert den Zeitpunkt und baut Publikum auf.
2. **Launch-Tag (W16):** Blog, GitHub und Hugging Face gehen gleichzeitig live. Dazu Show HN und ein Beitrag auf r/LocalLLaMA mit dem Fokus auf lokale Modelle, sofern die Zahlen ihn tragen.
3. **Gleiche Woche:** Thread auf X und Bluesky mit dem GIF eines Agenten, der über die Karte fährt; LinkedIn-Beitrag auf Deutsch für das KIT- und Job-Netzwerk.
4. **Danach:** die Autoren von LocAgent, SweRank, RepoNavigator, Theory of Code Space und Aider anschreiben und die Karte als Werkzeug oder Benchmark anbieten.
5. **Paper:** in W12 einen Workshop mit Deadline zwischen Mai und Juli 2027 auswählen und den Bericht dorthin einreichen.

**Ziele nach 30 Tagen** (zur Orientierung, keine Vorhersage): mindestens 300 GitHub-Sterne, 1.000 Modell-Downloads und zwei Erwähnungen außerhalb des eigenen Netzwerks.

## Arbeitsweise für Tempo und Präzision

Kein Plan kann Erfolg garantieren. Dieser Plan sichert aber drei Dinge: Jede Woche entsteht ein prüfbares Ergebnis, jede Entscheidung fällt anhand vorher festgelegter Zahlen, und ein Scheitern wird spätestens nach drei Wochen sichtbar.

**Regeln**

1. **Messstand zuerst:** Harness und Auswertung stehen in W2 und ändern sich danach nur mit neuer Versionsnummer. Jede Zahl im Bericht stammt aus einem protokollierten Lauf. Abgestimmt wird nur auf Dev-Aufgaben; vor jedem Testlauf friert eine Vorregistrierung den Messstand per Hash ein.
2. **Kleinster Durchstich zuerst:** erst ein Repo von Anfang bis Ende, dann 25, dann alle. Kein Schritt wird für alle Repos gebaut, bevor er für eines funktioniert.
3. **Wiederverwenden statt neu bauen:** Aiders Repo-Map als K1, llama.cpp, Jedi, PyTorch Geometric, elkjs und das MCP-SDK; LocAgent dient als Referenz.
4. **Tests, wo Fehler still sind:** Datenpipeline und Leck-Schutz bekommen automatische Tests. Modellcode wird über Metriken geprüft, nicht über Unit-Tests.
5. **Feste Grundlagen:** feste Seeds, feste Splits, Testlisten mit Hash im Repo.
6. **Experiment-Logbuch:** pro Lauf ein Eintrag in `docs/log.md` mit Frage, Git-Hash der Konfiguration, Ergebnis und Entscheidung.
7. **KI-Hilfe mit Leitplanken:** Coding-Agenten schreiben Code gegen bestehende Tests oder mit Stichprobenprüfung. Auswertungscode wird von Hand gelesen, weil ein Fehler dort jedes Ergebnis verfälscht.
8. **Fertig heißt belegt:** Ein Arbeitspaket ist erst fertig, wenn der Nachweis aus der Spalte „Fertig, wenn“ im Repo liegt.
9. **Sonntags 30 Minuten:** Stand gegen Plan, Streichliste prüfen, die Frage der nächsten Woche festlegen.

**Repo-Struktur**

```text
liniennetz/
  graph/      Straßennetz bauen (Python-ast, Jedi)
  labels/     Lösungswege, Stationswerte, Splits, Leck-Tests
  model/      Merkmale, Kartenzeichner, Baselines
  lines/      Linienbauer
  maps/       Kartenformate K1, K3, K4, K5
  harness/    Navigator, Werkzeuge, Protokoll
  eval/       Metriken, Statistik, Berichte
  mcp/        MCP-Server und CLI
  viewer/     Browser-Ansicht
  docs/log.md Experiment-Logbuch
```

## Entscheidungen und offene Punkte

Die Richtung ist entschieden. Offen sind vier Punkte, die vor oder in W1 geklärt werden; für jeden gibt es einen Standard, der gilt, solange nichts anderes entschieden ist.

**Von Benedikt entschieden**

- Ein eigenes Modell mit Release auf Hugging Face, das Kollegen lokal ausprobieren können.
- Zielgruppe: vor allem Entwickler und Informatikstudierende.
- Etwas Neues statt einer Übertragung bekannter Ideen auf andere Hardware.
- Keine Überwachungstechnik.
- Weg 1, der Kartenzeichner (im Gespräch gewählt, als Mock und Bauplan angefragt).

**Als Vorschlag gesetzt, bitte prüfen**

- Zielwerte und Schwellen der Evaluation und der Entscheidungspunkte, auch die gestufte G0-Regel und die Aufteilung von SWE-Gym.
- Python zuerst, Qwen4 als Navigator, die gewählten Benchmarks.
- Architektur des Modells, Zeitplan mit Start am 4. Januar 2027, Aufteilung des Budgets.
- Arbeitstitel „Liniennetz“.

**Offene Punkte**

- [ ] Sprache der Kollegen: Arbeiten sie vor allem in TypeScript? Standard: Python zuerst, TypeScript direkt nach dem Release (etwa zwei Wochen extra).
- [ ] Startdatum und Wochenstunden bestätigen. Standard: 4. Januar 2027, 10–15 Stunden.
- [ ] Zugang zum Uni-Cluster klären. Standard: alles auf der 3090, Messumfang entsprechend kleiner.
- [ ] Englischer Name für den Release, bis W13. Standard: Liniennetz bleibt Arbeitstitel.

**Frei für den Umsetzer, ohne Rückfrage**

- Hyperparameter, Feinabstimmung von k, Wortlaut der Prompts und Textformat der Karte.
- Wahl des Code-Encoders (Qwen3-Embedding-0.6B oder ein Code-Retriever wie SweRankEmbed, je nach Lizenz und Messwert).
- Layout der Ansicht mit elkjs oder Export nach LOOM.
- Lizenz des Werkzeugs (MIT oder Apache-2.0).

## Quellen

Alle Seiten wurden für diesen Plan geöffnet; Stand 12. Dezember 2026.

**Kognition**

- [Spatial cognition (Wikipedia)](https://en.wikipedia.org/wiki/Spatial_cognition): Siegel und White (1975), Landmarke, Route, Übersicht

**Verwandte Arbeiten**

- [Windsurf Codemaps (Cognition)](https://cognition.com/blog/codemaps)
- [Aider: Repository map](https://aider.chat/docs/repomap.html)
- [CodeMapper](https://github.com/VisualFinesse/codemap)
- [Repository Intelligence Graph](https://arxiv.org/abs/2601.10112)
- [LocAgent](https://arxiv.org/abs/2503.09089), [Volltext mit Loc-Bench](https://arxiv.org/html/2503.09089v2), [Code](https://github.com/gersteinlab/LocAgent)
- [SweRank](https://arxiv.org/abs/2505.07849), [Volltext mit Ergebnistabellen](https://arxiv.org/html/2505.07849v1)
- [RepoNavigator: One Tool Is Enough](https://arxiv.org/abs/2512.20957)
- [LARGER](https://arxiv.org/abs/2605.16352)
- [RepoNav](https://arxiv.org/abs/2609.08355)
- [iFit, Key Class Identification (ICSE 2023)](https://conf.researchr.org/details/icse-2023/icse-2023-technical-track/29/Identifying-Key-Classes-for-Initial-Software-Comprehension-Can-We-Do-It-Better-)
- [Theory of Code Space](https://arxiv.org/abs/2603.00601)
- [CodeCompass: Navigating the Navigation Paradox](https://arxiv.org/abs/2602.20048)
- [Evaluating AGENTS.md](https://arxiv.org/abs/2602.11988)
- [WIRE: Rotary Position Encodings for Graphs](https://arxiv.org/abs/2509.22259)
- [Hippoformer (ICLR 2026)](https://iclr.cc/virtual/2026/poster/10008006)

**Daten und Benchmarks**

- [SWE-smith](https://arxiv.org/abs/2504.21798) und [SWE-smith-Verläufe](https://huggingface.co/datasets/SWE-bench/SWE-smith-trajectories)
- [SWE-rebench](https://arxiv.org/abs/2505.20411)
- [DyPyBench](https://arxiv.org/abs/2403.00539)
- [MULocBench](https://arxiv.org/abs/2509.25242)

**Werkzeuge**

- [LOOM, Universität Freiburg](https://github.com/ad-freiburg/loom)
