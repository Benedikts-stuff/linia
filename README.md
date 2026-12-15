# Liniennetz

**Hilft eine Codekarte im Stil eines U-Bahn-Plans einem KI-Coding-Agenten, die richtige Stelle im Code zu finden?**
Ein Coding-Agent ist ein Sprachmodell, das selbständig in mehreren Schritten Code durchsucht, Dateien öffnet und
Änderungen vorschlägt. Dieses Repo enthält den Versuch, der die Frage vor dem eigentlichen Projekt klären sollte.

Die Antwort war **nein**. Selbst eine Karte, die mit Wissen über die echten Bugfixes eines Repos gebaut ist, hilft
dem getesteten Modell nicht messbar. Mit ihr bekommt es die richtigen Funktionen genauso oft zu sehen wie mit einer
gewöhnlichen Karte und lässt sie genauso oft liegen. Darum ist das Projekt beendet.

## Die Idee

Bevor ein Agent einen Fehler beheben kann, muss er herausfinden, *welche* Funktionen er ändern muss. In großen
Repositorys wie pandas oder mypy mit Tausenden von Funktionen ist das oft der schwierigste Teil, und der Agent sucht
viele Schritte lang per Textsuche.

Liniennetz sollte ihm eine Übersicht mitgeben, so wie ein U-Bahn-Plan eine Stadt vereinfacht. **Stationen** sind
ausgewählte Funktionen. **Linien** sind Aufrufketten: `S2 > S3` heißt, S2 ruft S3 auf, direkt oder über andere
Funktionen. Eine **Umsteigestation** (◉) liegt auf mehreren Linien, **Einzelstationen** auf keiner. Die Karte steht
im Prompt, und der Agent kann jede Station mit einem Werkzeug ansehen: Code, Aufrufer, Aufgerufene. Ein Ausschnitt aus
einer echten Karte für pydantic:

```text
Karte: 39 Stationen, 6 Linien (◉ = Umsteigestation)
L1: S7 dataclass [pydantic/dataclasses.py] > S22 complete_dataclass [pydantic/_internal/_dataclasses.py] > …
L4: S31 ModelMetaclass.__new__ [pydantic/_internal/_model_construction.py] > S6 complete_model_class […]
L5: S37 GenerateJsonSchema.model_schema [pydantic/json_schema.py] > ◉S36 GenerateJsonSchema.generate_inner […]
Einzelstationen: S1 Field [pydantic/fields.py], S9 collect_model_fields [pydantic/_internal/_fields.py], …
```

Welche Funktionen Stationen werden, ist der Kern: Geplant war, ein kleines Modell zu trainieren, das diese Auswahl
aus echten Bugfixes lernt. Vorher sollte ein günstiger Test klären, ob sich das lohnt: Hilft eine Karte, die direkt
aus den echten Lösungen anderer Issues desselben Repos gebaut ist? Mehr könnte ein Modell, das aus solchen Lösungen
lernt, kaum erreichen. Hilft schon sie nicht, lohnt sich das Training nicht. Das ist Phase 0, und nur sie wurde
umgesetzt.

## Der Test

- **Aufgaben:** 560 echte GitHub-Issues aus dem Datensatz [SWE-Gym](https://arxiv.org/abs/2412.21139), der Issues
  zusammen mit dem Fix enthält, der sie gelöst hat. Sie stammen aus 11 Python-Projekten (pandas, mypy, pydantic, dask,
  modin, moto, MONAI, dvc, conan, bokeh, hydra). Zu jedem Issue ist also bekannt, welche Funktionen geändert wurden.
- **Agent:** das Sprachmodell Qwen4-35B-A3B, lokal auf einer GPU und deterministisch (gleiche Eingabe, gleiche
  Antwort). Er hat höchstens 30 Schritte und fünf Werkzeuge, ohne Karte vier: Text suchen, Datei öffnen, zur
  Definition springen, Station ansehen und die Antwort abgeben, eine Rangliste von bis zu 10 Funktionen.
- **Maß:** Acc@5, der Anteil der Issues, bei denen *alle* tatsächlich geänderten Funktionen unter den ersten fünf
  Antworten stehen.
- **Bedingungen:** derselbe Agent mit verschiedenen Karten im Prompt. Alle Karten haben dasselbe Format und höchstens
  3.000 Tokens. Sie unterscheiden sich nur darin, welche Funktionen Stationen sind.

| Bedingung | Welche Funktionen Stationen sind |
| --- | --- |
| K0 | keine Karte |
| K1 | die wichtigsten Funktionen nach der Repo-Map von [Aider](https://aider.chat), einem verbreiteten Open-Source-Coding-Werkzeug. Das ist der Vergleichsmaßstab |
| K3 | vom Sprachmodell selbst gewählt, aus Kurzzusammenfassungen aller Dateien und ohne das Issue zu kennen |
| K4 | die **Ideal-Karte**: die Funktionen, über die die Lösungswege der *anderen* Issues desselben Repos am häufigsten laufen. Ein Lösungsweg führt von der im Issue genannten Funktion zur geänderten. Issues, die eine geänderte Funktion mit dem aktuellen teilen, zählen nicht mit. Die Karte nutzt also Wissen, das kein echtes Werkzeug hätte. Die Lösung des aktuellen Issues zeigt sie nur, wenn sie zufällig auf einem fremden Weg liegt (bei 27 von 560 Issues) |
| K4s | wie K4, aber die Funktionen des aktuellen Fixes dürfen nie Station sein |

K0 und K4s liefen aus Zeitgründen nur auf 150 bzw. 280 der 560 Issues. Verglichen werden sie deshalb nur auf
denselben Issues. Die Nummern folgen dem Gesamtplan; K2 (der ganze Aufrufgraph) war erst für später vorgesehen.

**Regel.** Sie wurde vorab festgelegt und mit Hashes eingefroren ([Vorregistrierung](data/phase0/preregistration.md)).
Verglichen wird Acc@5 der Ideal-Karte K4 mit Aiders Karte K1 auf denselben Issues:
- **weiter**, wenn K4 mindestens 7,5 Prozentpunkte vorn liegt. Mit abgesenkten Projektzielen reichen 4,5 Punkte oder
  15 Punkte auf den schweren Fällen. In jedem Fall muss das gepaarte 90-%-Intervall ganz über 0 liegen und K4 auch vor
  der LLM-Karte K3.
- **stopp**, wenn K4 weniger als 2 Punkte vorn liegt und auf den schweren Fällen weniger als 10.
- dazwischen: Nachmessung auf 150 weiteren Issues und eine neue Entscheidung; bleibt es unklar, gilt stopp.

Schwer ist ein Issue, wenn es keine Funktion nennt, von der ein Aufrufweg zur geänderten führt, oder wenn dieser Weg
mindestens drei Aufrufe lang ist. Das trifft auf 409 der 560 Issues zu.

## Ergebnis: stopp (2026-12-15)

| Bedingung | Issues | Acc@5 |
| --- | ---: | ---: |
| K0 ohne Karte | 150 | 52,7 % |
| K1 Aider | 560 | 57,3 % |
| K3 LLM-Karte | 560 | 59,8 % |
| K4 Ideal-Karte | 560 | 57,7 % |
| K4s strenge Ideal-Karte | 280 | 58,9 % |

- **Die Ideal-Karte bringt nichts Messbares, also greift die Stopp-Regel.** K4 liegt nur +0,36 Punkte vor Aiders
  Karte (323 gegen 321 Treffer; Schwelle für stopp: unter 2), 90-%-Intervall [−1,96; 2,68]. Auf den schweren Fällen
  liegt sie −0,98 Punkte zurück (Schwelle: unter 10). Vier unabhängige Nachrechnungen bestätigen die Zahlen; keine
  andere Lesart der Antworten kippt das Urteil.
- **Am besten schneidet die LLM-Karte ab, aber nicht signifikant.** K3 liegt +2,5 Punkte vor K1 (335 gegen 321,
  McNemar p 0,12) und +2,1 vor K4 (p 0,17).
- **Irgendeine Karte hilft etwas, ihr Inhalt kaum.** Auf den 150 Issues, auf denen auch K0 lief: ohne Karte 79
  Treffer, Aider 88, LLM-Karte 85, Ideal-Karte 87. Auch das ist nicht signifikant (K1 gegen K0 p 0,064).
- **Nähe zur Lösung wird nicht genutzt.** Bei 96 Issues liegen alle zu ändernden Funktionen höchstens zwei Aufrufe
  von einer Station der Ideal-Karte entfernt, von Aiders Karte aber weiter. Trotzdem trifft das Modell dort mit der
  Ideal-Karte 52-mal, mit Aiders Karte 54-mal. Die LLM-Karte zeigt 108 zu ändernde Funktionen sogar direkt als
  Station. Mit ihr nennt das Modell 73 davon unter den ersten fünf, mit Aiders Karte, auf der sie meist fehlen, 71
  (kleine Stichprobe).
- **Die Karte ändert nicht, wie oft das Modell die richtigen Funktionen sieht und nennt.** Von allen zu ändernden
  Funktionen bekommt es etwa jede fünfte nie zu sehen, weder in Suchergebnissen noch in geöffnetem Code. Ein weiteres
  gutes Fünftel sieht es, nennt sie aber nicht unter den ersten fünf. Mit Aiders Karte und mit der Ideal-Karte ist
  beides gleich. Die Ideal-Karte lenkt nur mehr Antworten auf ihre eigenen Stationen (15 % der Top-5-Einträge gegen
  5 % bei Aider). Ein anderer Prompt, der die Stationen als Orientierungspunkte erklärt, half in einem kleinen Nachtest
  auch nicht (K1 58 → 54, K4 60 → 58 von 100 Issues; Tag `dev-prompt-orientierung`).

Damit entfällt das gelernte Kartenmodell. Ausführlich stehen die Ergebnisse im [G0-Memo](docs/g0-memo.md) (zwei
Seiten), jeder Schritt in den [Arbeitsnotizen](docs/phase0-notizen.md).

## Was im Repo liegt

| Pfad | Inhalt |
| --- | --- |
| `src/liniennetz/` | Aufrufgraphen der Repos, Labels (welche Funktionen ein Fix ändert, welche Issues schwer sind), Karten K1–K4s, der Agent mit seinen Werkzeugen, die Auswertung |
| `rig/` | Start und Prüfung des lokalen Modellservers, Nachtläufe |
| `docs/g0-memo.md` | Ergebnis und Entscheidung |
| `docs/runbook-phase0.md` | jeder Schritt der Messung, zum Nachmachen |
| `docs/phase0-entscheidungen.md` | alle Entscheidungen zum Messstand |
| `docs/superpowers/` | ursprüngliche Spec und Plan des Gesamtprojekts |
| `docs/commit-hashes.md` | Zuordnung alter und neuer Commit-Hashes nach einer Bereinigung der History |

## Selbst ausprobieren

```bash
uv sync --locked   # Umgebung genau nach uv.lock
make test          # alle Tests, ohne GPU
```

Die Befehle der Messung zeigt `uv run liniennetz --help`. Eine vollständige Messung braucht eine GPU mit dem lokalen
Server Strata und den Qwen4-Modelldateien und dauert rund einen Tag. Laufdaten, Karten und Repo-Kopien liegen nicht im
Git (`data/phase0/`, `cache/`); das [Runbook](docs/runbook-phase0.md) baut sie neu auf.
