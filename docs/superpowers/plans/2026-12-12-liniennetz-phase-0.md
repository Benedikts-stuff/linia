# Liniennetz Phase 0 (Orakel-Test) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Einen Messstand bauen, der Entscheidungspunkt G0 belastbar beantwortet: Findet lokales Qwen4 mit einer idealen Stationskarte die richtigen Funktionen deutlich öfter als mit Aiders Regel-Karte und mit einer LLM-Karte, gemessen auf 560 echten SWE-Gym-Testaufgaben?

**Architecture:** Pro Aufgabe wird das Repo am Basis-Commit ausgecheckt und mit Python-`ast` in ein Straßennetz aus Funktionen und Aufrufen übersetzt. Die Bedingungen unterscheiden sich nur in der Auswahl der Stationen (keine, Aider, LLM, Ideal, Ideal ohne Ziel); Linienbauer, Textformat, Budget, Stationszahl und Werkzeuge sind für alle gleich. Abgestimmt wird nur auf Dev-Aufgaben; vor dem ersten Testlauf friert eine Vorregistrierung Testliste, Prompts, Code und Entscheidungsregel per Hash ein.

**Tech Stack:** Python 3.11, uv, pytest, networkx, jedi, unidiff, datasets, openai, numpy, scipy, ripgrep, aider-chat (separates CLI-Werkzeug), llama.cpp `llama-server`.

**Spec:** Projektplan „Liniennetz – Projektplan“ (Claude Doc: https://claude.ai/artifact/JnyKV6yjJkrjQNDGwaAbqG), Abschnitte „Daten und Labels“, „Navigator, Werkzeuge und MCP-Schnittstelle“, „Evaluation“, „Umsetzungsplan“ (Phase 0) und „Entscheidungspunkte“ (G0). Für Agenten den Doc als Markdown nach `docs/superpowers/specs/2026-12-12-liniennetz-design.md` exportieren.

## Änderungen gegenüber der Fassung vom 12.12.2026, 22:53

> **Für die ausführende Session:** Dieser Plan ersetzt die Fassung von 22:53. Lies ihn vollständig neu, bevor du weitermachst. Hast du schon Tasks umgesetzt, gleiche sie mit dieser Liste ab. Bei Widersprüchen zwischen Spec und Plan gilt der Plan.
>
> **Nachtrag 13.12.2026, 00:15:** Die Spec unter `docs/superpowers/specs/` ist jetzt auf demselben Stand wie dieser Plan; bitte neu lesen. Im Plan kam nur ein Satz dazu: Bleibt G0 nach der Nachmessung mit Reserve A in der Grauzone, gilt `stopp` (Global Constraints, T15 Step 12). Am Code ändert das nichts; bereits erzeugte Task-Briefs bleiben gültig, nur der Runbook-Schritt in Task 15 bekommt diesen Satz.

- **Messdesign**
  - Aufteilung Dev 100 · Test 560 · Reserve A 150 · Reserve B 150 statt 400 Testaufgaben (T1 Konstanten; T5 `Selection`, `select_tasks`, neu `subsample`).
  - Abgestimmt wird nur auf Dev. Vor den Testläufen friert eine Vorregistrierung Code, Prompt, Listen und Serverstart per Hash ein (T14 `freeze` und Schutz in `run`; T15 Step 8 bis 11).
  - G0 gestuft in `weiter`, `weiter-angepasst`, `grauzone`, `stopp` mit `G0_FULL = 7.5`, `G0_REDUCED = 4.5`, `G0_STOP = 2.0`, `G0_HARD = 15.0`; eine Grauzone wird einmal mit Reserve A nachgemessen, danach gilt sie als `stopp` (T1; T13 `g0_decision` und Tests; T15 Step 12).
  - K0 nur noch auf 150 Testaufgaben; neue Nebenbedingung K4s (Ideal-Karte ohne die Fix-Funktionen der Aufgabe) auf 280 (T1 `CONDITIONS`; T8 `strict`; T14).
  - K1 pro Aufgabe statt pro Repo, `--map-tokens` 3.000, 6.000, 12.000 (T1 `AIDER_MAP_TOKENS`; T9 `run_aider_map(repo_root, map_tokens)` ohne Standardwert; T14).
  - K3 mit Zusammenfassungen einmal pro Repo und Stationsauswahl pro Zeitabschnitt, Neuwahl bei unter 90 % überlebenden Stationen (T7 `bucket_commits` und `survival` statt `reference_commit`; T10 `llm_scores(..., summaries=None)`; T14).
  - Offline-Vortest zusätzlich mit einer Ideal-Karte nur aus früheren Aufgaben (T8 `allowed_ids`).
- **Robustheit**
  - `ServerDown`: Ein Serverausfall bricht den Lauf ab, statt Fehltreffer zu zählen; unfertige Protokolle werden beim Neustart gelöscht (T10, T12, T14, je mit Test).
  - `TextToolAdapter` als Ausweg, falls die Probe weniger als 19 von 20 gültigen Werkzeugaufrufen liefert; CLI-Option `--tool-protocol` (T10, T14).
  - Optionaler `JediResolver` und `jedi_precision`; `build_graph(repo_root, resolver="name")`, Kantentest für beide Resolver (T4).
  - Werkzeuge werfen nie, jede Exception wird zur Fehlermeldung (T11).
  - System-Prompt als Datei `harness/prompts/system.md`, sein Hash wird eingefroren (T12 `prompt_hash`).
  - `.gitignore` für `cache/` und `data/phase0/` (T1).
- **Auswertung:** Bericht mit Tabelle je Repo und Metadaten (T13 `build_report(..., repo_of, meta)`); `check-determinism` und `agreement` (T14); `--primary hard` als vorab festgelegter Ausweg, falls K0 auf Dev über 75 % liegt (T14, T15).
- **Runbook (T15):** 13 statt 11 Steps: Durchsatztest mit einem oder zwei Slots, Dev-Pilot mit höchstens zwei Prompt-Änderungen, Determinismus-Check, Freeze, Testläufe in einer Neustart-Schleife, Reserve A nur bei Grauzone, Streichliste.

Unverändert: T2, T3 und T6 sowie Linienbauer, Kartentext, Werkzeuge und Fixtures.

## Global Constraints

- Nur Python-Repos. Das Werkzeug selbst läuft mit Python 3.11; `uv.lock` wird committet.
- Aufteilung aus SWE-Gym, nach Repo geschichtet, Seed 0: 100 Dev, 560 Test, 150 Reserve A (G0-Grauzone), 150 Reserve B (G1-Wiederholung). Vorab ausgeschlossen: Aufgaben ohne Fix-Funktion oder mit mehr als 5 Fix-Funktionen. Alle Listen mit SHA-256 im Repo.
- Dev-Aufgaben dienen dem Abstimmen von Prompts, Format und Harness. Testaufgaben laufen erst nach dem Freeze-Commit; nach dem Freeze ändert sich nichts mehr am Messstand.
- Bedingungen: K0 keine Karte (150 Testaufgaben) · K1 Auswahl aus `aider --show-repo-map`, pro Aufgabe gebaut · K3 Stationen von Qwen4 gewählt · K4 Ideal-Karte (leave-one-function-out) · K4s Ideal-Karte ohne die Fix-Funktionen der Aufgabe (280 Testaufgaben, Nebenanalyse). K1, K3 und K4 laufen auf allen 560 Testaufgaben.
- Kartenbudget: höchstens 3.000 Tokens pro Kartentext, gezählt mit dem Tokenizer von Qwen4 (`/tokenize` von llama-server). Stationszahl k = √N, begrenzt auf 30 bis 200 (N = Zahl der Nicht-Test-Funktionen), für alle Karten gleich. Testfunktionen sind nie Stationen.
- K1: `--map-tokens` 3.000, bei weniger als k geparsten Symbolen 6.000, dann 12.000. K3: Datei-Zusammenfassungen einmal pro Repo; Stationsauswahl pro Zeitabschnitt (3 je Repo); fehlen nach der Projektion mehr als 10 % der Stationen, wird für diese Aufgabe neu gewählt.
- Navigator: Qwen4 (35B-A3B) über `llama-server --jinja`, Temperatur 0, Seed 0, höchstens 30 Schritte, höchstens 64.000 Tokens Kontext. Liefert das native Werkzeugformat in der Probe weniger als 19 von 20 gültigen Aufrufen, läuft alles mit dem Textprotokoll.
- Basiswerkzeuge in allen Bedingungen: `oeffne(datei, von, bis)`, `suche(text)` (ripgrep, höchstens 20 Treffer), `springe(symbol)`, `antworte(funktionen, begruendung)`. Zusätzlich mit Karte: Kartentext im System-Prompt, Werkzeug `station(id)`, Zeile „Du bist hier: …“ am Ende jeder Werkzeug-Antwort außer `antworte`.
- Ausgabe: bis zu 10 Funktionen im Format `datei.py::Klasse.methode` beziehungsweise `datei.py::funktion`.
- Primärmetrik: Acc@5 auf Funktionsebene; ein Fall zählt nur, wenn alle Fix-Funktionen unter den ersten fünf Treffern liegen. Tokens pro Aufgabe = Summe von `prompt_tokens` und `completion_tokens` aller Aufrufe.
- Schwere Fälle: kein Einstieg im Issue gefunden, oder Abstand vom Einstieg zur Fix-Funktion mindestens 3 Aufrufkanten.
- G0 (Differenzen K4 − K1 in Prozentpunkten, gepaarte 90-%-Intervalle): **weiter** bei Δ ≥ 7,5 mit Intervall über 0 und K4 vor K3; **weiter-angepasst** bei 4,5 ≤ Δ < 7,5 mit Intervall über 0 und K4 vor K3, oder bei Δ auf schweren Fällen ≥ 15 mit Intervall über 0 und K4 vor K3; **stopp** bei Δ < 2 und Δ auf schweren Fällen < 10; sonst **grauzone**. Grauzone: Reserve A laufen lassen und einmal mit allen Daten neu entscheiden; bleibt es Grauzone, gilt stopp.
- Jeder Lauf wird vollständig als JSONL protokolliert, auch abgebrochene. Nichts wird nachträglich ausgeschlossen; Fehler zählen als Fehltreffer. Der Bericht nennt llama.cpp-Version, SHA-256 der GGUF-Datei, Git-Commit, Prompt-Hash und Hash der Testliste.

## Review Focus

1. **Patches ohne Funktionsänderung** (nur Modulcode, Klassenattribute oder neue Funktionen): Solche Aufgaben haben keine Fix-Funktion und werden bei der Auswahl sichtbar ausgeschlossen und gezählt, nie still verloren. Test in Task 5.
2. **Antworten im falschen Format** (Präfixe `a/` oder `./`, absolute Pfade, Backticks, Methode ohne Klasse, nur der Name): werden kanonisiert; Unlesbares zählt als Fehltreffer, ohne Abbruch. Test in Task 13.
3. **Kaputte Werkzeugaufrufe und Serverfehler** (ungültiges JSON, unbekanntes Werkzeug, Timeout, Modell ohne natives Werkzeugformat): Fehlermeldung an das Modell, kein Absturz; nach drei LLM-Fehlern in Folge Status `error`; Textprotokoll als Ausweg; der Gesamtlauf ist fortsetzbar. Tests in Task 10, 11, 12 und 14.
4. **Dateien, die sich nicht parsen lassen** (Python-2-Syntax, Encoding-Fehler): werden übersprungen und gezählt; das Runbook prüft, dass mindestens 95 % der vom Patch geänderten Dateien parsen. Test in Task 3.
5. **Mehrdeutige Aufrufnamen** (derselbe Methodenname in vielen Klassen): Mit mehr als 5 Kandidaten wird keine Kante gezogen; das Ergebnis ist deterministisch; Jedi steht als genauerer Resolver bereit. Tests in Task 4.

---

## Dateistruktur

```text
pyproject.toml, uv.lock
.github/workflows/test.yml
src/liniennetz/
  config.py              Konstanten aus der Spec
  tokens.py              TokenCounter, Kürzen auf Tokenbudget
  data/tasks.py          Task, Laden aus JSONL und Hugging Face
  data/repos.py          Spiegel klonen, am Commit auschecken, Dateien lesen
  data/select.py         Eignung, Aufteilung, Teilstichproben, SHA-256
  graph/model.py         FunctionNode, CodeGraph, JSON
  graph/build.py         Funktionsindex und Aufrufstellen mit ast
  graph/resolve.py       NameResolver, JediResolver, Jedi-Stichprobe
  labels/gold.py         Patch → Fix-Funktionen
  labels/anchors.py      Issue → Einstiege, Abstand, schwer
  labels/routes.py       TaskLabels, Lösungswege
  maps/model.py          Station, Line, StationMap, Kartentext mit Budget
  maps/lines.py          Linienbauer v0
  maps/project.py        Projektion, Überlebensrate, Zeitabschnitte
  maps/oracle.py         K4, K4s und Offline-Vortest
  maps/aider_map.py      K1 und PageRank-Ersatz
  maps/llm_map.py        K3
  harness/llm.py         LLMClient, OpenAIClient, FakeLLM, TextToolAdapter, Token-Zähler
  harness/prompts/system.md  System-Prompt-Vorlage (Hash wird eingefroren)
  harness/position.py    Standort
  harness/tools.py       Werkzeuge und Schemas
  harness/log.py         JSONL-Protokoll
  harness/agent.py       Agentenschleife
  eval/answer.py         Antworten kanonisieren
  eval/metrics.py        Acc@k
  eval/stats.py          Bootstrap, McNemar
  eval/gate.py           G0-Urteil
  eval/report.py         Ergebnistabelle
  pipeline.py            Läufe, Werkzeug-Probe, Vorregistrierung, Übereinstimmung
  cli.py                 Befehle für das Runbook
tests/
  __init__.py, helpers.py
  fixtures/minirepo/     kleines Paket mit bekanntem Aufrufgraph
  fixtures/patches/      drei Patches
  fixtures/issues/       zwei Issue-Texte
  fixtures/aider_sample.txt
  test_*.py
```

Arbeitsverzeichnis der Läufe (nicht im Git außer `SHA256SUMS` und `preregistration.md`): `data/phase0/` mit `dev.jsonl`, `test.jsonl`, `reserve_a.jsonl`, `reserve_b.jsonl`, `excluded.jsonl`, `SHA256SUMS`, `fixes.jsonl`, `graphs/`, `labels/`, `maps/{K1,K3,K4,K4s}/`, `runs/{split}/{Bedingung}/`, `report.md`, `preregistration.md`; Repo-Cache unter `cache/`.

---

### Task 1: Projektgerüst, Konstanten und Aufgaben laden

**Files:**
- Create: `pyproject.toml` (über `uv init`), `.gitignore`, `.github/workflows/test.yml`, `src/liniennetz/config.py`, `src/liniennetz/tokens.py`, `src/liniennetz/data/__init__.py`, `src/liniennetz/data/tasks.py`, `tests/__init__.py`
- Test: `tests/test_tasks.py`

**Interfaces:**
- Produces: alle Konstanten in `config.py` (siehe Step 4); `TokenCounter = Callable[[str], int]`, `truncate_to_tokens(text: str, max_tokens: int, count: TokenCounter) -> str`; `Task(instance_id: str, repo: str, base_commit: str, problem_statement: str, patch: str)` (frozen dataclass); `load_tasks_jsonl(path: Path) -> list[Task]`; `save_tasks_jsonl(tasks: list[Task], path: Path) -> None`; `load_swe_gym(split: str = "train") -> list[Task]`.

- [ ] **Step 1: Projekt anlegen und Abhängigkeiten installieren**

```bash
uv init --package --python 3.11 liniennetz && cd liniennetz
uv add networkx jedi unidiff datasets openai numpy scipy
uv add --dev pytest
```

In `pyproject.toml` ergänzen:

```toml
[tool.pytest.ini_options]
testpaths = ["tests"]
norecursedirs = ["fixtures"]
pythonpath = ["."]
```

`.github/workflows/test.yml`: auf `ubuntu-latest` `sudo apt-get install -y ripgrep`, dann `astral-sh/setup-uv`, `uv sync --locked`, `uv run pytest -q`.

`.gitignore` (zusätzlich zu dem, was `uv init` anlegt):

```text
cache/
data/phase0/*
!data/phase0/SHA256SUMS
!data/phase0/preregistration.md
```

- [ ] **Step 2: Failing test schreiben**

```python
from liniennetz import config
from liniennetz.data.tasks import Task, load_tasks_jsonl, save_tasks_jsonl
from liniennetz.tokens import truncate_to_tokens

def words(text: str) -> int:
    return len(text.split())

def test_config_values():
    assert config.MAP_TOKEN_BUDGET == 3000
    assert (config.K_MIN, config.K_MAX) == (30, 200)
    assert (config.MAX_STEPS, config.MAX_CONTEXT_TOKENS) == (30, 64_000)
    assert config.SPLIT_SIZES == {"dev": 100, "test": 560, "reserve_a": 150, "reserve_b": 150}
    assert (config.K0_SUBSAMPLE, config.K4S_SUBSAMPLE) == (150, 280)
    assert (config.G0_FULL, config.G0_REDUCED, config.G0_STOP, config.G0_HARD) == (7.5, 4.5, 2.0, 15.0)
    assert config.CONDITIONS == ("K0", "K1", "K3", "K4", "K4s")

def test_tasks_roundtrip(tmp_path):
    tasks = [Task("o__r-1", "o/r", "abc123", "Issue", "diff --git a/x b/x")]
    path = tmp_path / "t.jsonl"
    save_tasks_jsonl(tasks, path)
    assert load_tasks_jsonl(path) == tasks

def test_truncate_to_tokens_keeps_whole_lines():
    assert truncate_to_tokens("a b\nc d\ne f", 4, words) == "a b\nc d"
```

- [ ] **Step 3: Test ausführen, er muss fehlschlagen**

Run: `uv run pytest tests/test_tasks.py -v`
Expected: FAIL mit `ModuleNotFoundError: No module named 'liniennetz.config'`

- [ ] **Step 4: `config.py`, `tokens.py` und `data/tasks.py` implementieren**

`config.py` exakt:

```python
MAP_TOKEN_BUDGET = 3000
K_MIN, K_MAX = 30, 200
MAX_STEPS = 30
MAX_CONTEXT_TOKENS = 64_000
MAX_ANSWER_FUNCTIONS = 10
SEARCH_MAX_HITS = 20
OPEN_MAX_LINES = 200
STATION_MAX_CODE_LINES = 80
HARD_MIN_DISTANCE = 3
MAX_FIX_FUNCTIONS = 5
AMBIGUOUS_MAX_CANDIDATES = 5
STATION_LINK_DEPTH = 4
POSITION_SNAP_DEPTH = 3
MAX_LINES = 12
COVERAGE_RADIUS = 2
LLM_ERROR_LIMIT = 3
SUMMARY_FILE_TOKENS = 6000
SUMMARY_MAX_TOKENS = 120
SELECTION_BATCH_TOKENS = 40_000
AIDER_MAP_TOKENS = (3000, 6000, 12000)
N_BUCKETS = 3
MIN_SURVIVAL = 0.9
SPLIT_SIZES = {"dev": 100, "test": 560, "reserve_a": 150, "reserve_b": 150}
K0_SUBSAMPLE, K4S_SUBSAMPLE = 150, 280
CI_LEVEL = 0.90
G0_FULL, G0_REDUCED, G0_STOP, G0_HARD = 7.5, 4.5, 2.0, 15.0
SEED = 0
SWE_GYM_DATASET = "SWE-Gym/SWE-Gym"
CONDITIONS = ("K0", "K1", "K3", "K4", "K4s")
```

`truncate_to_tokens`: ganze Zeilen von vorn aufnehmen, solange `count` der Verbindung mit `\n` höchstens `max_tokens` ergibt. `load_swe_gym`: `datasets.load_dataset(config.SWE_GYM_DATASET, split=split)` und die Felder `instance_id`, `repo`, `base_commit`, `problem_statement`, `patch` abbilden.

- [ ] **Step 5: Test ausführen, er muss bestehen**

Run: `uv run pytest tests/test_tasks.py -v`
Expected: PASS (3 Tests)

- [ ] **Step 6: Datensatz prüfen**

Run: `uv run python -c "from liniennetz.data.tasks import load_swe_gym; t = load_swe_gym(); print(len(t), len({x.repo for x in t}))"`
Expected: etwa `2438 11`. Weichen Datensatz-ID oder Feldnamen ab, `SWE_GYM_DATASET` beziehungsweise die Abbildung anpassen und den Befehl wiederholen.

- [ ] **Step 7: Commit**

```bash
git add -A && git commit -m "Projektgerüst, Konstanten und Aufgaben laden"
```

---

### Task 2: Repos klonen und am Commit auschecken

**Files:**
- Create: `src/liniennetz/data/repos.py`
- Test: `tests/test_repos.py`

**Interfaces:**
- Produces: `github_url(repo: str) -> str` (`"https://github.com/{repo}.git"`); `checkout(repo_url: str, commit: str, cache_dir: Path) -> Path`; `show_file(repo_url: str, commit: str, path: str, cache_dir: Path) -> str | None`; `commit_time(repo_url: str, commit: str, cache_dir: Path) -> int` (Unix-Zeit).

- [ ] **Step 1: Failing test schreiben**

```python
import subprocess
from liniennetz.data.repos import checkout, commit_time, show_file

def make_repo(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    def git(*args):
        subprocess.run(["git", "-C", str(src), *args], check=True, capture_output=True)
    git("init", "-q"); git("config", "user.email", "t@t"); git("config", "user.name", "t")
    (src / "a.py").write_text("x = 1\n"); git("add", "."); git("commit", "-qm", "one")
    first = subprocess.run(["git", "-C", str(src), "rev-parse", "HEAD"],
                           capture_output=True, text=True, check=True).stdout.strip()
    (src / "a.py").write_text("x = 2\n"); git("commit", "-qam", "two")
    return src.as_uri(), first

def test_checkout_is_a_git_tree_at_commit(tmp_path):
    url, first = make_repo(tmp_path)
    root = checkout(url, first, tmp_path / "cache")
    assert (root / "a.py").read_text() == "x = 1\n"
    assert (root / ".git").exists()

def test_checkout_is_idempotent(tmp_path):
    url, first = make_repo(tmp_path)
    assert checkout(url, first, tmp_path / "cache") == checkout(url, first, tmp_path / "cache")

def test_show_file_and_commit_time(tmp_path):
    url, first = make_repo(tmp_path)
    assert show_file(url, first, "a.py", tmp_path / "cache") == "x = 1\n"
    assert show_file(url, first, "missing.py", tmp_path / "cache") is None
    assert commit_time(url, first, tmp_path / "cache") > 0
```

- [ ] **Step 2: Test ausführen, er muss fehlschlagen**

Run: `uv run pytest tests/test_repos.py -v`
Expected: FAIL mit `ModuleNotFoundError`

- [ ] **Step 3: `repos.py` implementieren**

Spiegel unter `cache_dir/mirrors/<owner>__<name>.git` per `git clone --mirror` (einmalig). Arbeitsbaum unter `cache_dir/trees/<owner>__<name>@<commit[:12]>` per `git clone --shared --no-checkout <mirror> <dir>` und `git -C <dir> checkout --detach <commit>`. Ein echter Git-Baum ist nötig, weil Aider nur verfolgte Dateien in die Repo-Map nimmt. Danach eine Markerdatei `.liniennetz-ok` schreiben; existiert sie, sofort zurückgeben. `show_file` nutzt `git --git-dir <mirror> show <commit>:<path>` und gibt bei Fehlern `None` zurück. `commit_time` nutzt `git --git-dir <mirror> show -s --format=%ct <commit>`.

- [ ] **Step 4: Test ausführen, er muss bestehen**

Run: `uv run pytest tests/test_repos.py -v`
Expected: PASS (3 Tests)

- [ ] **Step 5: Commit**

```bash
git add -A && git commit -m "Repos spiegeln und am Commit auschecken"
```

---

### Task 3: Straßennetz-Datenmodell und Funktionsindex

**Files:**
- Create: `src/liniennetz/graph/__init__.py`, `src/liniennetz/graph/model.py`, `src/liniennetz/graph/build.py`, `tests/helpers.py`, Fixture-Dateien unter `tests/fixtures/minirepo/`
- Test: `tests/test_graph_index.py`

**Interfaces:**
- Produces: `node_id(path: str, qualname: str) -> str` (`f"{path}::{qualname}"`); `FunctionNode(id, path, qualname, start_line, end_line, is_test)` (frozen); `CodeGraph(nodes: dict[str, FunctionNode], edges: dict[str, set[str]], skipped_files: list[str])` (Standard für `skipped_files`: leere Liste) mit `callees(id) -> set[str]`, `callers(id) -> set[str]`, `node_at(path: str, line: int) -> FunctionNode | None`, `by_name(name: str) -> list[str]`, `non_test_ids() -> list[str]`, `to_json() -> dict`, `from_json(data: dict) -> CodeGraph`; in `build.py`: `is_test_path(path: str) -> bool`, `index_source(path: str, source: str) -> dict[str, FunctionNode]`, `index_functions(repo_root: Path) -> tuple[dict[str, FunctionNode], list[str]]`; in `tests/helpers.py`: `FIX`, `FIXDIR`, `words`.

- [ ] **Step 1: Fixture anlegen**

`tests/fixtures/minirepo/shop/__init__.py`: leer.

`tests/fixtures/minirepo/shop/api.py`:

```python
from shop.service import OrderService

def create_order(payload):
    service = OrderService()
    return service.place(payload["items"], payload.get("code"))
```

`tests/fixtures/minirepo/shop/service.py`:

```python
from shop.pricing import compute_total
from shop.repo import save_order

class OrderService:
    def place(self, items, code=None):
        total = compute_total(items, code)
        return save_order(items, total)
```

`tests/fixtures/minirepo/shop/pricing.py`:

```python
def apply_discount(total, code):
    if code == "TEN":
        return total * 0.9
    return total

def compute_total(items, code=None):
    total = sum(item["price"] for item in items)
    return apply_discount(total, code)
```

`tests/fixtures/minirepo/shop/repo.py`:

```python
def save_order(items, total):
    return {"items": items, "total": total}
```

`tests/fixtures/minirepo/shop/billing.py`:

```python
from shop.pricing import compute_total

def build_lines(items):
    return [compute_total([item]) for item in items]

def render_pdf(items):
    lines = build_lines(items)
    return "\n".join(str(line) for line in lines)
```

`tests/fixtures/minirepo/shop/broken.py`: `def oops(:` plus Zeilenumbruch und `    pass`.

`tests/fixtures/minirepo/tests/test_api.py`:

```python
from shop.api import create_order

def test_create_order():
    assert create_order({"items": [{"price": 10}]})["total"] == 10
```

`tests/helpers.py`:

```python
from pathlib import Path

FIXDIR = Path(__file__).parent / "fixtures"
FIX = FIXDIR / "minirepo"

def words(text: str) -> int:
    return len(text.split())
```

- [ ] **Step 2: Failing test schreiben**

```python
import json
from liniennetz.graph.build import index_functions
from liniennetz.graph.model import CodeGraph
from tests.helpers import FIX

def test_index_finds_functions_and_methods():
    nodes, skipped = index_functions(FIX)
    assert sorted(nodes) == [
        "shop/api.py::create_order",
        "shop/billing.py::build_lines",
        "shop/billing.py::render_pdf",
        "shop/pricing.py::apply_discount",
        "shop/pricing.py::compute_total",
        "shop/repo.py::save_order",
        "shop/service.py::OrderService.place",
        "tests/test_api.py::test_create_order",
    ]
    assert skipped == ["shop/broken.py"]

def test_node_fields():
    nodes, _ = index_functions(FIX)
    n = nodes["shop/pricing.py::compute_total"]
    assert (n.path, n.qualname, n.start_line, n.end_line, n.is_test) == (
        "shop/pricing.py", "compute_total", 6, 8, False)
    assert nodes["tests/test_api.py::test_create_order"].is_test

def test_graph_lookup_and_json_roundtrip():
    nodes, skipped = index_functions(FIX)
    g = CodeGraph(nodes=nodes,
                  edges={"shop/api.py::create_order": {"shop/service.py::OrderService.place"}},
                  skipped_files=skipped)
    g2 = CodeGraph.from_json(json.loads(json.dumps(g.to_json())))
    assert (g2.nodes, g2.edges, g2.skipped_files) == (g.nodes, g.edges, g.skipped_files)
    assert g.node_at("shop/pricing.py", 7).id == "shop/pricing.py::compute_total"
    assert g.node_at("shop/pricing.py", 5) is None
    assert g.by_name("place") == ["shop/service.py::OrderService.place"]
    assert g.callers("shop/service.py::OrderService.place") == {"shop/api.py::create_order"}
```

- [ ] **Step 3: Test ausführen, er muss fehlschlagen**

Run: `uv run pytest tests/test_graph_index.py -v`
Expected: FAIL mit `ModuleNotFoundError`

- [ ] **Step 4: `graph/model.py` und `index_functions` implementieren**

Indexiert werden Funktionen auf Modulebene und Methoden in Klassen (auch verschachtelten Klassen). Verschachtelte Funktionen in Funktionen sind kein eigener Knoten, sie gehören zur umschließenden Funktion. `start_line` = kleinste Zeile aus Dekoratoren und `def`, `end_line` = `end_lineno`. Durchlaufen werden alle `*.py` außer in Ordnern, die mit `.` beginnen, sowie `venv`, `env`, `build`, `dist`, `node_modules`, `site-packages` und `__pycache__`. `SyntaxError`, `ValueError` und `UnicodeDecodeError` führen zu einem Eintrag in `skipped_files` (relativer POSIX-Pfad, sortiert). `is_test_path`: ein Pfadteil heißt `tests` oder `test`, oder der Dateiname beginnt mit `test_`, endet auf `_test.py` oder ist `conftest.py`. `by_name(name)` liefert sortiert alle IDs, deren `qualname` gleich `name` ist oder auf `"." + name` endet. `to_json` sortiert Knoten und Kantenlisten, damit die Ausgabe deterministisch ist.

- [ ] **Step 5: Test ausführen, er muss bestehen**

Run: `uv run pytest tests/test_graph_index.py -v`
Expected: PASS (3 Tests)

- [ ] **Step 6: Commit**

```bash
git add -A && git commit -m "Funktionsindex und Graph-Datenmodell"
```

---

### Task 4: Aufrufe auflösen und Straßennetz bauen

**Files:**
- Create: `src/liniennetz/graph/resolve.py`
- Modify: `src/liniennetz/graph/build.py`
- Test: `tests/test_graph_build.py`

**Interfaces:**
- Consumes: `index_functions`, `CodeGraph` aus Task 3.
- Produces: `CallSite(name: str, line: int, col: int, receiver: str | None)` (frozen; `col` zeigt bei Attributaufrufen auf den Attributnamen); `extract_calls(repo_root: Path, nodes: dict[str, FunctionNode]) -> dict[str, list[CallSite]]`; `module_imports(repo_root: Path, path: str) -> set[str]`; `NameResolver(nodes: dict[str, FunctionNode], imports: dict[str, set[str]])` und `JediResolver(repo_root: Path, nodes: dict[str, FunctionNode])`, beide mit `resolve(caller: FunctionNode, site: CallSite) -> set[str]`; `build_graph(repo_root: Path, resolver: str = "name") -> CodeGraph` (`"name"` oder `"jedi"`); `jedi_precision(repo_root: Path, graph: CodeGraph, sample: int = 100, seed: int = 0) -> float`.

- [ ] **Step 1: Failing test schreiben**

```python
import pytest
from liniennetz.graph.build import build_graph
from tests.helpers import FIX

EXPECTED = [
    ("shop/api.py::create_order", "shop/service.py::OrderService.place"),
    ("shop/billing.py::build_lines", "shop/pricing.py::compute_total"),
    ("shop/billing.py::render_pdf", "shop/billing.py::build_lines"),
    ("shop/pricing.py::compute_total", "shop/pricing.py::apply_discount"),
    ("shop/service.py::OrderService.place", "shop/pricing.py::compute_total"),
    ("shop/service.py::OrderService.place", "shop/repo.py::save_order"),
    ("tests/test_api.py::test_create_order", "shop/api.py::create_order"),
]

def edges(g):
    return sorted((a, b) for a, bs in g.edges.items() for b in bs)

@pytest.mark.parametrize("resolver", ["name", "jedi"])
def test_build_graph_edges(resolver):
    assert edges(build_graph(FIX, resolver=resolver)) == EXPECTED

def test_ambiguous_names_link_nothing(tmp_path):
    pkg = tmp_path / "p"
    pkg.mkdir()
    classes = "".join(f"class C{i}:\n    def run(self):\n        pass\n\n" for i in range(6))
    (pkg / "many.py").write_text(classes + "def main(x):\n    x.run()\n")
    assert build_graph(tmp_path).callees("p/many.py::main") == set()

def test_build_is_deterministic():
    assert build_graph(FIX).to_json() == build_graph(FIX).to_json()
```

- [ ] **Step 2: Test ausführen, er muss fehlschlagen**

Run: `uv run pytest tests/test_graph_build.py -v`
Expected: FAIL mit `ImportError: cannot import name 'build_graph'`

- [ ] **Step 3: Aufrufstellen, Resolver und `build_graph` implementieren**

`extract_calls`: jedes `ast.Call` im Rumpf einer indexierten Funktion (verschachtelte Funktionen eingeschlossen). Bei `ast.Name` sind Name, Zeile und Spalte die von `func`; bei `ast.Attribute` ist der Name `func.attr`, die Zeile `func.end_lineno` und die Spalte `func.end_col_offset - len(func.attr)`; `receiver` = `func.value.id`, wenn `func.value` ein `ast.Name` ist. `module_imports` bildet `import x.y` und `from x.y import z` auf Repo-Dateien `x/y.py` oder `x/y/__init__.py` ab, sofern vorhanden.

`NameResolver.resolve`, in dieser Reihenfolge:
1. Kandidaten = Knoten, deren letzter `qualname`-Teil gleich `site.name` ist; Testknoten nur, wenn der Aufrufer selbst ein Test ist.
2. Ist `receiver == "self"` und gibt es den Kandidaten `<Klasse des Aufrufers>.<name>`, nur diesen nehmen.
3. Sonst Kandidaten in derselben Datei bevorzugen, sonst Kandidaten in importierten Dateien, sonst alle.
4. Mehr als `AMBIGUOUS_MAX_CANDIDATES` übrig: leere Menge.

`JediResolver.resolve`: `jedi.Script(path=..., project=jedi.Project(repo_root)).goto(site.line, site.col, follow_imports=True)`; jede Definition, deren Datei und Zeile im Bereich eines Knotens liegt, ergibt diesen Knoten; Definitionen außerhalb des Repos (Standardbibliothek, installierte Pakete) werden ignoriert. Ein `Script` pro Datei wiederverwenden. `jedi_precision`: zufällige Stichprobe der Kanten des Namens-Graphen (Seed `seed`); Treffer, wenn `JediResolver` für die Aufrufstelle den Zielknoten liefert; Rückgabe = Treffer / Stichprobe.

- [ ] **Step 4: Test ausführen, er muss bestehen**

Run: `uv run pytest tests/test_graph_build.py -v`
Expected: PASS (4 Tests)

- [ ] **Step 5: Commit**

```bash
git add -A && git commit -m "Aufrufe auflösen und Straßennetz bauen"
```

---

### Task 5: Fix-Funktionen aus Patches und Aufteilung der Aufgaben

**Files:**
- Create: `src/liniennetz/labels/__init__.py`, `src/liniennetz/labels/gold.py`, `src/liniennetz/data/select.py`, `tests/fixtures/patches/discount.diff`, `tests/fixtures/patches/module_only.diff`, `tests/fixtures/patches/inside_body.diff`
- Test: `tests/test_gold_select.py`

**Interfaces:**
- Consumes: `index_source` aus Task 3, `Task` aus Task 1.
- Produces: `touched_files(patch: str) -> set[str]`; `fix_functions(patch: str, sources: dict[str, str]) -> set[str]`; `Selection(dev: list[Task], test: list[Task], reserve_a: list[Task], reserve_b: list[Task], excluded: list[Task])` (frozen); `eligible(fixes: set[str]) -> bool`; `select_tasks(tasks: list[Task], fixes: dict[str, set[str]], sizes: dict[str, int] = SPLIT_SIZES, seed: int = SEED) -> Selection`; `subsample(tasks: list[Task], n: int, seed: int = SEED) -> list[Task]`; `write_selection(sel: Selection, outdir: Path) -> None`.

- [ ] **Step 1: Patch-Fixtures anlegen**

`discount.diff`:

```diff
diff --git a/shop/pricing.py b/shop/pricing.py
--- a/shop/pricing.py
+++ b/shop/pricing.py
@@ -1,4 +1,4 @@
 def apply_discount(total, code):
-    if code == "TEN":
+    if code in ("TEN", "ten"):
         return total * 0.9
     return total
```

`module_only.diff`:

```diff
diff --git a/shop/repo.py b/shop/repo.py
--- a/shop/repo.py
+++ b/shop/repo.py
@@ -1,2 +1,4 @@
+MAX_ITEMS = 100
+
 def save_order(items, total):
     return {"items": items, "total": total}
```

`inside_body.diff`:

```diff
diff --git a/shop/repo.py b/shop/repo.py
--- a/shop/repo.py
+++ b/shop/repo.py
@@ -1,2 +1,3 @@
 def save_order(items, total):
+    assert total >= 0
     return {"items": items, "total": total}
```

- [ ] **Step 2: Failing test schreiben**

```python
import hashlib
from collections import Counter
from liniennetz.data.select import select_tasks, subsample, write_selection
from liniennetz.data.tasks import Task
from liniennetz.labels.gold import fix_functions, touched_files
from tests.helpers import FIX, FIXDIR

SIZES = {"dev": 3, "test": 12, "reserve_a": 3, "reserve_b": 3}

def patch(name):
    return (FIXDIR / "patches" / name).read_text()

def sources(*paths):
    return {p: (FIX / p).read_text() for p in paths}

def test_changed_lines_map_to_function():
    assert touched_files(patch("discount.diff")) == {"shop/pricing.py"}
    assert fix_functions(patch("discount.diff"), sources("shop/pricing.py")) == {"shop/pricing.py::apply_discount"}

def test_module_level_change_has_no_fix_function():
    assert fix_functions(patch("module_only.diff"), sources("shop/repo.py")) == set()

def test_added_line_inside_body_counts():
    assert fix_functions(patch("inside_body.diff"), sources("shop/repo.py")) == {"shop/repo.py::save_order"}

def make_tasks():
    tasks, fixes = [], {}
    for r in range(3):
        for i in range(10):
            tid = f"r{r}-{i}"
            tasks.append(Task(tid, f"o/r{r}", "c", "issue", "patch"))
            fixes[tid] = set() if i == 0 else ({f"f{j}" for j in range(6)} if i == 1 else {"f"})
    return tasks, fixes

def test_splits_are_stratified_disjoint_and_deterministic():
    tasks, fixes = make_tasks()
    sel = select_tasks(tasks, fixes, SIZES, seed=0)
    assert Counter(t.repo for t in sel.test) == {"o/r0": 4, "o/r1": 4, "o/r2": 4}
    for part in (sel.dev, sel.reserve_a, sel.reserve_b):
        assert Counter(t.repo for t in part) == {"o/r0": 1, "o/r1": 1, "o/r2": 1}
    ids = [t.instance_id for part in (sel.dev, sel.test, sel.reserve_a, sel.reserve_b) for t in part]
    assert len(ids) == len(set(ids)) == 21
    assert {t.instance_id for t in sel.excluded} == {"r0-0", "r0-1", "r1-0", "r1-1", "r2-0", "r2-1"}
    assert select_tasks(tasks, fixes, SIZES, seed=0) == sel

def test_subsample_is_stratified_and_deterministic():
    tasks, fixes = make_tasks()
    test = select_tasks(tasks, fixes, SIZES, seed=0).test
    sub = subsample(test, 6, seed=0)
    assert Counter(t.repo for t in sub) == {"o/r0": 2, "o/r1": 2, "o/r2": 2}
    assert subsample(test, 6, seed=0) == sub

def test_write_selection_hashes(tmp_path):
    tasks, fixes = make_tasks()
    write_selection(select_tasks(tasks, fixes, SIZES, seed=0), tmp_path)
    digest = hashlib.sha256((tmp_path / "test.jsonl").read_bytes()).hexdigest()
    assert f"{digest}  test.jsonl" in (tmp_path / "SHA256SUMS").read_text()
```

- [ ] **Step 3: Test ausführen, er muss fehlschlagen**

Run: `uv run pytest tests/test_gold_select.py -v`
Expected: FAIL mit `ModuleNotFoundError`

- [ ] **Step 4: `gold.py` und `select.py` implementieren**

`fix_functions` mit `unidiff.PatchSet`: neu angelegte Dateien und Dateien ohne Eintrag in `sources` überspringen; Funktionen der Datei über `index_source`. Entfernte Zeilen zählen zur innersten Funktion, die ihre `source_line_no` enthält. Eine eingefügte Zeile zählt zur Funktion der vorangehenden Quellzeile im Hunk, wenn sie nicht leer ist und tiefer eingerückt ist als deren `def`-Zeile; ohne vorangehende Quellzeile zählt sie nicht.

Verteiler `allocate(eligible_by_repo, n)`: Quote = `n // Zahl der Repos`, den Rest reihum an die Repos mit den meisten verfügbaren Aufgaben (Gleichstand: Repo-Name); fehlt einem Repo etwas, das Defizit reihum (Repos alphabetisch) an Repos mit Reserve geben. `select_tasks`: geeignet heißt `1 <= len(fixes) <= MAX_FIX_FUNCTIONS`; pro Repo die geeigneten Aufgaben nach `instance_id` sortieren und mit einem einzigen `random.Random(seed)` in alphabetischer Repo-Reihenfolge mischen; dann nacheinander `dev`, `test`, `reserve_a`, `reserve_b` mit `allocate` aus den noch freien Aufgaben ziehen; jede Liste sortiert nach `(repo, instance_id)`. `subsample` mischt pro Repo mit `random.Random(seed)` und zieht mit `allocate`. `write_selection` schreibt `dev.jsonl`, `test.jsonl`, `reserve_a.jsonl`, `reserve_b.jsonl`, `excluded.jsonl` und `SHA256SUMS` im Format von `sha256sum`.

- [ ] **Step 5: Test ausführen, er muss bestehen**

Run: `uv run pytest tests/test_gold_select.py -v`
Expected: PASS (6 Tests)

- [ ] **Step 6: Commit**

```bash
git add -A && git commit -m "Fix-Funktionen aus Patches und Aufteilung der Aufgaben"
```

---

### Task 6: Einstiege, Abstände und Lösungswege

**Files:**
- Create: `src/liniennetz/labels/anchors.py`, `src/liniennetz/labels/routes.py`, `tests/fixtures/issues/discount.md`, `tests/fixtures/issues/vague.md`
- Test: `tests/test_labels.py`

**Interfaces:**
- Consumes: `CodeGraph`, `build_graph`.
- Produces: `extract_mentions(text: str) -> list[str]`; `find_anchors(text: str, graph: CodeGraph) -> list[str]`; `distance(graph: CodeGraph, anchors: list[str], fixes: set[str]) -> int | None`; `is_hard(dist: int | None) -> bool`; `TaskLabels(instance_id: str, repo: str, anchors: tuple[str, ...], fixes: frozenset[str], route: tuple[str, ...], distance: int | None, hard: bool)` (frozen) mit `to_json()`/`from_json()`; `shortest_route(graph, anchors, fixes) -> list[str]`; `label_task(instance_id: str, repo: str, issue: str, fixes: set[str], graph: CodeGraph) -> TaskLabels`.

- [ ] **Step 1: Issue-Fixtures anlegen**

`discount.md`:

```text
Discount code "ten" (lowercase) is ignored when calling `create_order`.

Traceback (most recent call last):
  File "shop/api.py", line 5, in create_order
```

`vague.md`: `Prices look wrong sometimes.`

- [ ] **Step 2: Failing test schreiben**

```python
from liniennetz.graph.build import build_graph
from liniennetz.labels.anchors import distance, extract_mentions, find_anchors, is_hard
from liniennetz.labels.routes import label_task, shortest_route
from tests.helpers import FIX, FIXDIR

TEXT = ('Calling `create_order` fails.\n'
        '  File "shop/api.py", line 5, in create_order\n'
        'Also OrderService.place(x) misbehaves.')
FIXES = {"shop/pricing.py::apply_discount"}

def test_extract_mentions_in_text_order():
    assert extract_mentions(TEXT) == ["create_order", "shop/api.py::create_order", "OrderService.place"]

def test_find_anchors_maps_and_dedupes():
    assert find_anchors(TEXT, build_graph(FIX)) == [
        "shop/api.py::create_order", "shop/service.py::OrderService.place"]

def test_distance_route_and_hard():
    g = build_graph(FIX)
    assert distance(g, ["shop/api.py::create_order"], FIXES) == 3
    assert shortest_route(g, ["shop/api.py::create_order"], FIXES) == [
        "shop/api.py::create_order", "shop/service.py::OrderService.place",
        "shop/pricing.py::compute_total", "shop/pricing.py::apply_discount"]
    assert is_hard(3) and not is_hard(2) and is_hard(None)

def test_falls_back_to_undirected_distance():
    g = build_graph(FIX)
    assert distance(g, ["shop/pricing.py::apply_discount"], {"shop/pricing.py::compute_total"}) == 1

def test_label_task_from_fixture_issues():
    g = build_graph(FIX)
    lab = label_task("t1", "o/shop", (FIXDIR / "issues" / "discount.md").read_text(), FIXES, g)
    assert (lab.anchors, lab.distance, lab.hard) == (("shop/api.py::create_order",), 3, True)
    vague = label_task("t2", "o/shop", (FIXDIR / "issues" / "vague.md").read_text(), FIXES, g)
    assert (vague.anchors, vague.distance, vague.hard, vague.route) == ((), None, True, ("shop/pricing.py::apply_discount",))
```

- [ ] **Step 3: Test ausführen, er muss fehlschlagen**

Run: `uv run pytest tests/test_labels.py -v`
Expected: FAIL mit `ModuleNotFoundError`

- [ ] **Step 4: `anchors.py` und `routes.py` implementieren**

`extract_mentions` nutzt ein einziges `re.finditer` über diese Alternativen, in dieser Reihenfolge, und dedupliziert unter Erhalt der Reihenfolge:

```python
FRAME = r'File "(?P<file>[^"]+)", line \d+, in (?P<func>[A-Za-z_]\w*)'   # -> f"{file}::{func}"
TICK = r'`(?P<tick>[A-Za-z_][\w.]*)(?:\([^`]*\))?`'                      # -> tick
CALL = r'\b(?P<call>[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*)\('                  # -> call
DOTTED = r'\b(?P<dotted>[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+)\b'               # -> dotted
```

`find_anchors`: Erwähnung mit `::` → direkte ID, sonst Pfadende plus Name; Erwähnung mit Punkt → `by_name(letzter Teil)`, gefiltert auf `qualname`, das auf die Erwähnung endet; reiner Name → `by_name`. Übernommen wird nur ein eindeutiger Nicht-Test-Knoten; Ergebnis dedupliziert in Textreihenfolge.

`distance`: Liegt ein Einstieg in `fixes`, 0. Sonst Breitensuche vorwärts über `callees` bis zur nächsten Fix-Funktion; ohne Treffer Breitensuche ungerichtet; ohne Einstiege oder ohne Verbindung `None`. `shortest_route` liefert den Pfad derselben Suche. Ohne Einstiege oder ohne Verbindung ist die Route `sorted(fixes)`. `is_hard(d)` = `d is None or d >= HARD_MIN_DISTANCE`.

- [ ] **Step 5: Test ausführen, er muss bestehen**

Run: `uv run pytest tests/test_labels.py -v`
Expected: PASS (5 Tests)

- [ ] **Step 6: Commit**

```bash
git add -A && git commit -m "Einstiege, Abstände und Lösungswege"
```

---

### Task 7: Kartenmodell, Linienbauer, Kartentext und Projektion

**Files:**
- Create: `src/liniennetz/maps/__init__.py`, `src/liniennetz/maps/model.py`, `src/liniennetz/maps/lines.py`, `src/liniennetz/maps/project.py`
- Modify: `tests/helpers.py` (`SCORES` ergänzen)
- Test: `tests/test_maps.py`

**Interfaces:**
- Consumes: `CodeGraph`, `TokenCounter`.
- Produces: `Station(sid: str, node_id: str, score: float)`, `Line(lid: str, stops: tuple[str, ...])` (frozen); `StationMap(kind: str, stations: list[Station], lines: list[Line])` mit `interchanges() -> set[str]`, `station(sid: str) -> Station`, `by_node(node_id: str) -> Station | None`, `to_text(graph: CodeGraph) -> str`, `to_json()`/`from_json()`; `choose_k(n_functions: int) -> int`; `build_map(kind: str, scores: dict[str, float], graph: CodeGraph, count: TokenCounter, budget: int = MAP_TOKEN_BUDGET) -> StationMap`; `station_edges(graph: CodeGraph, station_nodes: list[str], depth: int = STATION_LINK_DEPTH) -> dict[str, set[str]]`; `build_lines(graph: CodeGraph, stations: list[Station]) -> list[Line]`; `project_scores(scores: dict[str, float], graph: CodeGraph) -> dict[str, float]`; `survival(scores: dict[str, float], graph: CodeGraph) -> float`; `bucket_commits(times: dict[str, int], n_buckets: int = N_BUCKETS) -> dict[str, str]`.

- [ ] **Step 1: `SCORES` in `tests/helpers.py` ergänzen**

```python
SCORES = {
    "shop/pricing.py::compute_total": 1.0,
    "shop/api.py::create_order": 0.9,
    "shop/service.py::OrderService.place": 0.8,
    "shop/pricing.py::apply_discount": 0.6,
    "shop/billing.py::build_lines": 0.5,
    "tests/test_api.py::test_create_order": 0.95,
    "shop/repo.py::save_order": 0.0,
}
```

- [ ] **Step 2: Failing test schreiben**

```python
from liniennetz.graph.build import build_graph
from liniennetz.maps.model import build_map, choose_k
from liniennetz.maps.project import bucket_commits, project_scores, survival
from tests.helpers import FIX, SCORES, words

def test_choose_k():
    assert (choose_k(7), choose_k(2500), choose_k(90_000)) == (30, 50, 200)

def test_build_map_selects_stations_and_lines():
    g = build_graph(FIX)
    m = build_map("K4", SCORES, g, words, budget=10_000)
    assert [s.node_id for s in m.stations] == [
        "shop/pricing.py::compute_total", "shop/api.py::create_order",
        "shop/service.py::OrderService.place", "shop/pricing.py::apply_discount",
        "shop/billing.py::build_lines"]
    assert [s.sid for s in m.stations] == ["S1", "S2", "S3", "S4", "S5"]
    assert [l.stops for l in m.lines] == [("S2", "S3", "S1", "S4"), ("S5", "S1", "S4")]
    assert m.interchanges() == {"S1", "S4"}

def test_text_format():
    g = build_graph(FIX)
    lines = build_map("K4", SCORES, g, words, budget=10_000).to_text(g).splitlines()
    assert lines[0] == "Karte: 5 Stationen, 2 Linien (◉ = Umsteigestation)"
    assert lines[1] == ("L1: S2 create_order [shop/api.py] > S3 OrderService.place [shop/service.py] > "
                        "◉S1 compute_total [shop/pricing.py] > ◉S4 apply_discount [shop/pricing.py]")

def test_budget_drops_lowest_scores_first():
    g = build_graph(FIX)
    m = build_map("K4", SCORES, g, words, budget=25)
    assert words(m.to_text(g)) <= 25
    assert [s.sid for s in m.stations] == ["S1", "S2", "S3", "S4"]

def test_projection_and_survival():
    g = build_graph(FIX)
    scores = {"shop/api.py::create_order": 1.0, "gone.py::x": 1.0, "tests/test_api.py::test_create_order": 1.0}
    assert project_scores(scores, g) == {"shop/api.py::create_order": 1.0}
    assert survival({"shop/api.py::create_order": 1.0, "gone.py::x": 0.5}, g) == 0.5

def test_bucket_commits_maps_to_lower_median():
    assert bucket_commits({"a": 1, "b": 2, "c": 3, "d": 4, "e": 5, "f": 6}, 3) == {
        "a": "a", "b": "a", "c": "c", "d": "c", "e": "e", "f": "e"}
```

- [ ] **Step 3: Test ausführen, er muss fehlschlagen**

Run: `uv run pytest tests/test_maps.py -v`
Expected: FAIL mit `ModuleNotFoundError`

- [ ] **Step 4: Kartenmodell, Linienbauer und Projektion implementieren**

`choose_k(n)` = `min(K_MAX, max(K_MIN, round(sqrt(n))))`. `build_map`: Nicht-Test-Knoten mit Wert > 0, sortiert nach `(-score, node_id)`, die ersten `choose_k(len(graph.non_test_ids()))` werden `S1`, `S2`, …; dann Linien bauen. Solange `count(to_text) > budget`: die Station mit dem niedrigsten Wert entfernen und Linien neu bauen (SIDs bleiben).

Linienbauer, exakt so:
1. `station_edges`: von jeder Station Breitensuche vorwärts bis Tiefe `STATION_LINK_DEPTH`; eine erreichte Station ergibt eine Kante und wird nicht weiter durchlaufen.
2. Einstiege = Stationen ohne eingehende Stationskante, sortiert nach `(-score, sid-Nummer)`. Gibt es keine, ist die Station mit dem höchsten Wert der einzige Einstieg.
3. Für jeden Einstieg: Pfad beginnt dort; wiederholt den Nachfolger mit dem höchsten Wert anhängen, der noch nicht in diesem Pfad ist (Gleichstand: kleinere SID-Nummer). Pfade mit mindestens 2 Stationen werden Linien `L1`, `L2`, …, höchstens `MAX_LINES`. Linien dürfen Stationen teilen.
4. Umsteigestation = Station auf mindestens zwei Linien.

Textformat: erste Zeile `Karte: {Stationen} Stationen, {Linien} Linien (◉ = Umsteigestation)`; dann je Linie `L{n}: ` plus die Stationen als `{◉ falls Umstieg}{sid} {qualname} [{path}]`, verbunden mit ` > `; zuletzt, falls vorhanden, `Einzelstationen: ` plus Stationen ohne Linie im selben Format, verbunden mit `, `.

`project_scores`: nur IDs behalten, die im Graph stehen und keine Tests sind. `survival`: Anteil der IDs mit Wert > 0, die im Graph als Nicht-Test-Knoten stehen. `bucket_commits`: Commits nach `(Zeit, Commit)` sortieren, in `n_buckets` aufeinanderfolgende, fast gleich große Gruppen teilen (die ersten Gruppen bekommen den Rest), Referenz jeder Gruppe = Element an Position `(len - 1) // 2`.

- [ ] **Step 5: Test ausführen, er muss bestehen**

Run: `uv run pytest tests/test_maps.py -v`
Expected: PASS (6 Tests)

- [ ] **Step 6: Commit**

```bash
git add -A && git commit -m "Kartenmodell, Linienbauer, Kartentext und Projektion"
```

---

### Task 8: Ideal-Karten K4 und K4s und Offline-Vortest

**Files:**
- Create: `src/liniennetz/maps/oracle.py`
- Test: `tests/test_oracle.py`

**Interfaces:**
- Consumes: `TaskLabels` aus Task 6, `StationMap`, `build_map` aus Task 7.
- Produces: `oracle_scores(target: TaskLabels, pool: list[TaskLabels], strict: bool = False, allowed_ids: set[str] | None = None) -> dict[str, float]`; `coverage(m: StationMap, graph: CodeGraph, fixes: set[str], radius: int = COVERAGE_RADIUS) -> bool`.

- [ ] **Step 1: Failing test schreiben**

```python
from liniennetz.graph.build import build_graph
from liniennetz.labels.routes import TaskLabels
from liniennetz.maps.model import build_map
from liniennetz.maps.oracle import coverage, oracle_scores
from tests.helpers import FIX, words

def lab(tid, fixes, route, repo="o/r"):
    return TaskLabels(tid, repo, (), frozenset(fixes), tuple(route), None, True)

def test_tasks_sharing_a_fix_function_are_left_out():
    target = lab("t", {"shop/pricing.py::apply_discount"}, [])
    a = lab("a", {"shop/pricing.py::compute_total"},
            ["shop/api.py::create_order", "shop/service.py::OrderService.place", "shop/pricing.py::compute_total"])
    b = lab("b", {"shop/pricing.py::apply_discount"}, ["shop/api.py::create_order", "shop/pricing.py::apply_discount"])
    other_repo = lab("c", {"shop/repo.py::save_order"}, ["shop/repo.py::save_order"], repo="o/other")
    assert oracle_scores(target, [target, a, b, other_repo]) == {
        "shop/api.py::create_order": 1.0,
        "shop/service.py::OrderService.place": 1.0,
        "shop/pricing.py::compute_total": 1.0}

def test_each_task_counts_once_per_node():
    target = lab("t", {"x.py::z"}, [])
    a = lab("a", {"shop/pricing.py::compute_total"},
            ["shop/api.py::create_order", "shop/api.py::create_order", "shop/pricing.py::compute_total"])
    b = lab("b", {"shop/repo.py::save_order"}, ["shop/api.py::create_order", "shop/repo.py::save_order"])
    s = oracle_scores(target, [a, b])
    assert (s["shop/api.py::create_order"], s["shop/pricing.py::compute_total"], s["shop/repo.py::save_order"]) == (1.0, 0.5, 0.5)

def test_strict_removes_the_targets_fix_functions():
    target = lab("t", {"shop/pricing.py::compute_total"}, [])
    a = lab("a", {"shop/repo.py::save_order"},
            ["shop/api.py::create_order", "shop/pricing.py::compute_total", "shop/repo.py::save_order"])
    s = oracle_scores(target, [a], strict=True)
    assert "shop/pricing.py::compute_total" not in s and s["shop/api.py::create_order"] == 1.0

def test_allowed_ids_restrict_the_pool():
    target = lab("t", {"x.py::z"}, [])
    a = lab("a", {"shop/repo.py::save_order"}, ["shop/repo.py::save_order"])
    b = lab("b", {"shop/api.py::create_order"}, ["shop/api.py::create_order"])
    assert oracle_scores(target, [a, b], allowed_ids={"a"}) == {"shop/repo.py::save_order": 1.0}

def test_coverage_radius():
    g = build_graph(FIX)
    m = build_map("K4", {"shop/api.py::create_order": 1.0}, g, words, budget=10_000)
    assert coverage(m, g, {"shop/service.py::OrderService.place"})
    assert not coverage(m, g, {"shop/pricing.py::apply_discount"})
```

- [ ] **Step 2: Test ausführen, er muss fehlschlagen**

Run: `uv run pytest tests/test_oracle.py -v`
Expected: FAIL mit `ModuleNotFoundError`

- [ ] **Step 3: `oracle.py` implementieren**

`oracle_scores`: berücksichtigt nur Pool-Einträge mit gleichem `repo`, anderer `instance_id`, leerer Schnittmenge `fixes ∩ target.fixes` und, falls gesetzt, `instance_id in allowed_ids`. Jeder Knoten zählt pro Aufgabe höchstens einmal; Rückgabe `count / max(count)`. Mit `strict=True` werden die Fix-Funktionen des Ziels vor dem Normieren entfernt. `coverage`: wahr, wenn jede Fix-Funktion ungerichtet höchstens `radius` Kanten von einem Stationsknoten entfernt liegt.

- [ ] **Step 4: Test ausführen, er muss bestehen**

Run: `uv run pytest tests/test_oracle.py -v`
Expected: PASS (5 Tests)

- [ ] **Step 5: Commit**

```bash
git add -A && git commit -m "Ideal-Karten K4 und K4s und Offline-Vortest"
```

---

### Task 9: Regel-Karte K1 über Aider

**Files:**
- Create: `src/liniennetz/maps/aider_map.py`, `tests/fixtures/aider_sample.txt`
- Test: `tests/test_aider_map.py`

**Interfaces:**
- Consumes: `CodeGraph`, `build_graph`.
- Produces: `run_aider_map(repo_root: Path, map_tokens: int) -> str`; `parse_aider_map(text: str) -> list[str]`; `aider_scores(text: str, graph: CodeGraph) -> dict[str, float]`; `pagerank_scores(graph: CodeGraph) -> dict[str, float]`.

- [ ] **Step 1: Aider installieren und Aufruf prüfen**

Run: `uv tool install aider-chat`, dann in einem ausgecheckten SWE-Gym-Repo `aider --show-repo-map --map-tokens 3000`
Expected: eine Repo-Map auf stdout, Exit-Code 0. Bricht Aider wegen eines fehlenden API-Schlüssels ab, für diesen Unterprozess einen Platzhalter wie `OPENAI_API_KEY=dummy` setzen und erneut prüfen; die Option beendet Aider vor jedem Modellaufruf. Klappt es dann noch nicht, gilt K1 = `pagerank_scores`, und der Bericht vermerkt `k1_source=pagerank`.

- [ ] **Step 2: Beispielausgabe im Aider-Format anlegen**

`tests/fixtures/aider_sample.txt`:

```text
shop/pricing.py:
⋮...
│def apply_discount(total, code):
⋮...
│def compute_total(items, code=None):
⋮...

shop/service.py:
⋮...
│class OrderService:
│    def place(self, items, code=None):
⋮...
```

- [ ] **Step 3: Failing test schreiben**

```python
import pytest
from liniennetz.graph.build import build_graph
from liniennetz.maps.aider_map import aider_scores, pagerank_scores, parse_aider_map
from tests.helpers import FIX, FIXDIR

SAMPLE = (FIXDIR / "aider_sample.txt").read_text()

def test_parse_keeps_order_and_qualnames():
    assert parse_aider_map(SAMPLE) == [
        "shop/pricing.py::apply_discount", "shop/pricing.py::compute_total",
        "shop/service.py::OrderService.place"]

def test_scores_fall_linearly():
    assert aider_scores(SAMPLE, build_graph(FIX)) == pytest.approx({
        "shop/pricing.py::apply_discount": 1.0,
        "shop/pricing.py::compute_total": 2 / 3,
        "shop/service.py::OrderService.place": 1 / 3})

def test_pagerank_covers_non_test_nodes():
    g = build_graph(FIX)
    s = pagerank_scores(g)
    assert set(s) == set(g.non_test_ids()) and all(v > 0 for v in s.values())
```

- [ ] **Step 4: Test ausführen, er muss fehlschlagen**

Run: `uv run pytest tests/test_aider_map.py -v`
Expected: FAIL mit `ModuleNotFoundError`

- [ ] **Step 5: `aider_map.py` implementieren**

`run_aider_map`: `subprocess.run(["aider", "--show-repo-map", "--map-tokens", str(map_tokens)], cwd=repo_root, input="", capture_output=True, text=True, timeout=600)`, bei Exit-Code ungleich 0 `RuntimeError` mit stderr. `parse_aider_map`: Zeilen der Form `pfad.py:` setzen die aktuelle Datei; Zeilen `│<einrückung>class Name` und `│<einrückung>(async )?def name` werden über einen Klassenstapel nach Einrückung zu `qualname`; `⋮`-Zeilen und alles andere ignorieren; dedupliziert in Reihenfolge. `aider_scores`: IDs, die nicht im Graph stehen, fallen zuerst weg; danach wird Position i von n zu `1 - i/n`. `pagerank_scores`: `networkx.pagerank` auf den Aufrufkanten ohne Testknoten.

- [ ] **Step 6: Test ausführen, er muss bestehen**

Run: `uv run pytest tests/test_aider_map.py -v`
Expected: PASS (3 Tests)

- [ ] **Step 7: Commit**

```bash
git add -A && git commit -m "Regel-Karte K1 über Aider"
```

---

### Task 10: LLM-Client, Textprotokoll und LLM-Karte K3

**Files:**
- Create: `src/liniennetz/harness/__init__.py`, `src/liniennetz/harness/llm.py`, `src/liniennetz/maps/llm_map.py`
- Test: `tests/test_llm.py`, `tests/test_llm_map.py`

**Interfaces:**
- Consumes: `CodeGraph`, `TokenCounter`, `truncate_to_tokens`, `choose_k`.
- Produces: `ServerDown(Exception)`; `ToolCall(id: str, name: str, arguments: str)`, `LLMReply(content: str | None, tool_calls: tuple[ToolCall, ...], prompt_tokens: int, completion_tokens: int)` (frozen); `LLMClient` (Protocol) mit `chat(messages: list[dict], tools: list[dict] | None = None, max_tokens: int = 1024) -> LLMReply`; `OpenAIClient(base_url: str, model: str = "qwen4", temperature: float = 0.0, seed: int = SEED, timeout: float = 300.0)`; `FakeLLM(replies: list[LLMReply | Exception])` mit Attribut `calls: list[dict]`; `TextToolAdapter(inner: LLMClient)` (selbst ein `LLMClient`); `llama_token_counter(server_url: str) -> TokenCounter`; `LLMMapStats(seconds: float, prompt_tokens: int, completion_tokens: int, files: int)`; `summarize_files(repo_root: Path, graph: CodeGraph, llm: LLMClient, count: TokenCounter) -> dict[str, str]`; `select_stations(summaries: dict[str, str], graph: CodeGraph, k: int, llm: LLMClient, count: TokenCounter, batch_tokens: int = SELECTION_BATCH_TOKENS) -> list[str]`; `llm_scores(repo_root: Path, graph: CodeGraph, llm: LLMClient, count: TokenCounter, summaries: dict[str, str] | None = None) -> tuple[dict[str, float], LLMMapStats]`.

- [ ] **Step 1: Failing tests schreiben**

`tests/test_llm.py`:

```python
import json
import pytest
from liniennetz.harness import llm as llm_mod
from liniennetz.harness.llm import FakeLLM, LLMReply, TextToolAdapter

def test_fake_llm_replays_and_records():
    fake = FakeLLM([LLMReply("hi", (), 5, 1), RuntimeError("down")])
    assert fake.chat([{"role": "user", "content": "x"}]).content == "hi"
    with pytest.raises(RuntimeError):
        fake.chat([])
    assert len(fake.calls) == 2

def test_token_counter_uses_tokenize_endpoint_and_caches(monkeypatch):
    calls = []
    def fake_post(url, payload):
        calls.append((url, payload))
        return {"tokens": [1, 2, 3]}
    monkeypatch.setattr(llm_mod, "_post_json", fake_post)
    count = llm_mod.llama_token_counter("http://localhost:8080")
    assert count("abc") == 3 and count("abc") == 3
    assert calls == [("http://localhost:8080/tokenize", {"content": "abc"})]

def test_text_tool_adapter_parses_a_json_tool_call():
    inner = FakeLLM([LLMReply('Ich suche jetzt.\n{"tool": "suche", "arguments": {"text": "x"}}\nFertig.', (), 5, 3)])
    tools = [{"type": "function", "function": {"name": "suche", "parameters": {}}}]
    reply = TextToolAdapter(inner).chat([{"role": "system", "content": "S"}, {"role": "user", "content": "U"}], tools=tools)
    assert [(c.name, json.loads(c.arguments)) for c in reply.tool_calls] == [("suche", {"text": "x"})]
    assert inner.calls[0]["tools"] is None
    assert "suche" in inner.calls[0]["messages"][0]["content"]
```

`tests/test_llm_map.py`:

```python
from liniennetz.graph.build import build_graph
from liniennetz.harness.llm import FakeLLM, LLMReply
from liniennetz.maps.llm_map import llm_scores
from tests.helpers import FIX, words

def test_llm_scores_summarizes_then_selects_valid_ids():
    summaries = [LLMReply(f"Summary {i}", (), 10, 2) for i in range(5)]
    pick = LLMReply('["shop/pricing.py::compute_total", "nope.py::x", "shop/api.py::create_order"]', (), 10, 2)
    scores, stats = llm_scores(FIX, build_graph(FIX), FakeLLM(summaries + [pick]), words)
    assert scores == {"shop/pricing.py::compute_total": 1.0, "shop/api.py::create_order": 0.5}
    assert (stats.files, stats.prompt_tokens, stats.completion_tokens) == (5, 60, 12)

def test_llm_scores_reuses_given_summaries():
    pick = LLMReply('["shop/repo.py::save_order"]', (), 10, 2)
    fake = FakeLLM([pick])
    scores, _ = llm_scores(FIX, build_graph(FIX), fake, words, summaries={"shop/repo.py": "Speichert."})
    assert scores == {"shop/repo.py::save_order": 1.0} and len(fake.calls) == 1
```

- [ ] **Step 2: Tests ausführen, sie müssen fehlschlagen**

Run: `uv run pytest tests/test_llm.py tests/test_llm_map.py -v`
Expected: FAIL mit `ModuleNotFoundError`

- [ ] **Step 3: `llm.py` implementieren**

`OpenAIClient` nutzt `openai.OpenAI(base_url=base_url, api_key="local", max_retries=2)` und `chat.completions.create(model, messages, tools, temperature, seed, max_tokens)`; `usage` wird in `prompt_tokens` und `completion_tokens` übernommen. `openai.APIConnectionError` (dazu gehört auch der Timeout) wird als `ServerDown` weitergereicht: Ein nicht erreichbarer Server ist kein Fehler des Modells und darf nie als Fehltreffer zählen. `FakeLLM.chat` hängt zuerst `{"messages": ..., "tools": ...}` an `calls` an und gibt dann die nächste Antwort zurück oder wirft die nächste Exception. `_post_json(url: str, payload: dict) -> dict` mit `urllib.request`. `llama_token_counter` ruft `{server_url}/tokenize` auf und cacht pro Text (`functools.lru_cache`).

`TextToolAdapter.chat`: Mit `tools` wird an die erste System-Nachricht eine Liste der Werkzeuge (Name, Beschreibung, Parameter) und die Anweisung angehängt, genau ein JSON-Objekt `{"tool": ..., "arguments": {...}}` auszugeben. Nachrichten mit Rolle `tool` werden zu User-Nachrichten `Ergebnis von {name}:\n{inhalt}`, und Tool-Aufrufe früherer Assistent-Nachrichten werden als dieses JSON in deren Text geschrieben. `inner.chat` läuft ohne `tools`. Aus der Antwort wird ab jedem `{` mit `json.JSONDecoder().raw_decode` das erste Objekt mit Schlüssel `tool` gelesen; daraus wird `ToolCall("t1", tool, json.dumps(arguments))`; ohne solches Objekt keine Tool-Aufrufe. Die Token-Zahlen gehen unverändert durch.

- [ ] **Step 4: `llm_map.py` implementieren**

`summarize_files`: jede Datei mit mindestens einer Nicht-Test-Funktion, sortiert; Inhalt mit `truncate_to_tokens(..., SUMMARY_FILE_TOKENS, count)`; Prompt verlangt höchstens zwei Sätze zur Rolle der Datei; `max_tokens=SUMMARY_MAX_TOKENS`. `select_stations`: Einträge `pfad: Zusammenfassung` plus die Nicht-Test-IDs der Datei, nur für Dateien mit Zusammenfassung; passen alle in `batch_tokens`, ein einziger Aufruf, der die k wichtigsten IDs zur Orientierung im Datenfluss als JSON-Liste verlangt. Sonst zuerst pro Batch `ceil(2k · Batch-Tokens / Gesamt-Tokens)` Kandidaten, danach ein Schlussaufruf über alle Kandidaten. Die JSON-Liste ist das erste `[...]` in der Antwort; ist es ungültig, einmal mit Fehlerhinweis nachfragen, danach leere Liste. Unbekannte IDs und Duplikate fallen weg. `llm_scores`: ohne `summaries` erst `summarize_files`; `k = choose_k(len(graph.non_test_ids()))`; Position i von n wird `1 - i/n`; misst Zeit und summiert die Tokens aller Aufrufe; `files` = Zahl der Zusammenfassungen.

- [ ] **Step 5: Tests ausführen, sie müssen bestehen**

Run: `uv run pytest tests/test_llm.py tests/test_llm_map.py -v`
Expected: PASS (5 Tests)

- [ ] **Step 6: Commit**

```bash
git add -A && git commit -m "LLM-Client, Textprotokoll und LLM-Karte K3"
```

---

### Task 11: Werkzeuge und Standort

**Files:**
- Create: `src/liniennetz/harness/position.py`, `src/liniennetz/harness/tools.py`
- Modify: `tests/helpers.py` (`make_box` ergänzen)
- Test: `tests/test_tools.py`

**Interfaces:**
- Consumes: `CodeGraph`, `StationMap`, `build_map`.
- Produces: `PositionTracker(graph: CodeGraph, m: StationMap)` mit `visit_location(path: str, line: int) -> None`, `visit_node(node_id: str) -> None`, `visit_station(sid: str) -> None`, `line() -> str`; `Toolbox(repo_root: Path, graph: CodeGraph, m: StationMap | None, tracker: PositionTracker | None)` mit `schemas() -> list[dict]`, `call(name: str, arguments: str) -> tuple[str, bool]`, Attributen `final_answer: list[str] | None`, `final_reasons: list[str] | None`, `map_calls: int`.

- [ ] **Step 1: `make_box` in `tests/helpers.py` ergänzen**

```python
def make_box(with_map: bool = True):
    from liniennetz.graph.build import build_graph
    from liniennetz.harness.position import PositionTracker
    from liniennetz.harness.tools import Toolbox
    from liniennetz.maps.model import build_map
    g = build_graph(FIX)
    m = build_map("K4", SCORES, g, words, budget=10_000) if with_map else None
    return Toolbox(FIX, g, m, PositionTracker(g, m) if m else None)
```

- [ ] **Step 2: Failing test schreiben**

```python
import json
import shutil
import pytest
from tests.helpers import make_box

def names(box):
    return [s["function"]["name"] for s in box.schemas()]

def test_schemas_per_condition():
    assert names(make_box(False)) == ["oeffne", "suche", "springe", "antworte"]
    assert names(make_box(True)) == ["oeffne", "suche", "springe", "station", "antworte"]

def test_oeffne_numbers_lines_and_appends_position():
    out, final = make_box().call("oeffne", json.dumps({"datei": "shop/pricing.py", "von": 6, "bis": 8}))
    assert "6: def compute_total(items, code=None):" in out and not final
    assert out.splitlines()[-1] == "Du bist hier: S1 compute_total [shop/pricing.py] · zuvor: –"

def test_position_snaps_to_nearest_station():
    out, _ = make_box().call("oeffne", json.dumps({"datei": "shop/repo.py", "von": 1, "bis": 2}))
    assert out.splitlines()[-1] == "Du bist hier: S3 OrderService.place [shop/service.py] · zuvor: –"

def test_station_shows_code_and_tracks_history():
    box = make_box()
    box.call("station", json.dumps({"id": "S2"}))
    out, _ = box.call("station", json.dumps({"id": "S3"}))
    assert "shop/service.py:5-7" in out
    assert out.splitlines()[-1] == "Du bist hier: S3 OrderService.place [shop/service.py] · zuvor: S2 create_order"
    assert box.map_calls == 2

def test_springe_finds_definition_by_name():
    out, _ = make_box(False).call("springe", json.dumps({"symbol": "save_order"}))
    assert "shop/repo.py::save_order" in out

@pytest.mark.skipif(shutil.which("rg") is None, reason="ripgrep fehlt")
def test_suche_limits_hits():
    out, _ = make_box(False).call("suche", json.dumps({"text": "def "}))
    assert 0 < len(out.splitlines()) <= 20

def test_errors_are_messages_not_exceptions():
    box = make_box()
    assert box.call("fliegen", "{}")[0].startswith("Fehler: unbekanntes Werkzeug")
    assert box.call("oeffne", "{kaputt")[0].startswith("Fehler: Argumente sind kein gültiges JSON")
    assert box.call("station", json.dumps({"id": "S99"}))[0].startswith("Fehler: unbekannte Station")

def test_antworte_ends_the_run():
    box = make_box()
    _, final = box.call("antworte", json.dumps({"funktionen": ["shop/pricing.py::apply_discount"], "begruendung": ["Rabatt"]}))
    assert final and box.final_answer == ["shop/pricing.py::apply_discount"]
```

- [ ] **Step 3: Test ausführen, er muss fehlschlagen**

Run: `uv run pytest tests/test_tools.py -v`
Expected: FAIL mit `ModuleNotFoundError`

- [ ] **Step 4: `position.py` und `tools.py` implementieren**

Standort: Ist der besuchte Knoten eine Station, wird sie der Standort. Sonst gilt die nächste Station per ungerichteter Breitensuche bis `POSITION_SNAP_DEPTH` (Gleichstand: kleinere SID-Nummer); ohne Treffer bleibt der Standort. Die Zeile lautet `Du bist hier: {sid} {qualname} [{path}] · zuvor: {sid qualname des vorherigen Standorts oder –}`, vor dem ersten Besuch `Du bist hier: noch nirgends · zuvor: –`.

Werkzeuge:
- `oeffne`: höchstens `OPEN_MAX_LINES` Zeilen im Format `{nr}: {text}`; besucht `(datei, von)`.
- `suche`: `rg --no-heading --line-number --fixed-strings --color never -- <text> .` im Repo, höchstens `SEARCH_MAX_HITS` Zeilen, jede auf 200 Zeichen gekürzt; ohne Treffer `Keine Treffer.`
- `springe`: exakte ID, sonst `by_name` beziehungsweise passender Punktname; bis zu 5 Treffer, Code des ersten mit höchstens `STATION_MAX_CODE_LINES` Zeilen; besucht den ersten Treffer. Ohne Treffer im Graph `jedi.Project(repo_root).search(symbol)` und die Fundstellen auflisten.
- `station`: ID, `{path}:{start}-{end}`, Code (höchstens `STATION_MAX_CODE_LINES` Zeilen), je Linie Vorgänger und Nachfolger, bis zu 10 Aufrufer und Aufgerufene; besucht die Station; `map_calls += 1`.
- `antworte`: speichert `funktionen` und `begruendung`, Rückgabe `("Antwort gespeichert.", True)`.

Fehlertexte: `Fehler: unbekanntes Werkzeug {name}`, `Fehler: Argumente sind kein gültiges JSON`, `Fehler: fehlendes Argument {name}`, `Fehler: unbekannte Station {id}`, `Fehler: Datei nicht gefunden: {datei}`. Jede andere Exception eines Werkzeugs wird zu `Fehler: {Text der Exception}`; `call` wirft nie. Mit Karte hängt jedes Ergebnis außer `antworte` die Standortzeile als letzte Zeile an.

- [ ] **Step 5: Test ausführen, er muss bestehen**

Run: `uv run pytest tests/test_tools.py -v`
Expected: PASS (8 Tests; der Suchtest wird ohne ripgrep übersprungen)

- [ ] **Step 6: Commit**

```bash
git add -A && git commit -m "Werkzeuge und Standort"
```

---

### Task 12: Agentenschleife, Prompt-Vorlage und Protokoll

**Files:**
- Create: `src/liniennetz/harness/log.py`, `src/liniennetz/harness/agent.py`, `src/liniennetz/harness/prompts/system.md`
- Modify: `tests/helpers.py` (`reply_tool`, `TASK` ergänzen)
- Test: `tests/test_agent.py`

**Interfaces:**
- Consumes: `Toolbox`, `LLMClient`, `LLMReply`, `ToolCall`, `TokenCounter`, `Task`.
- Produces: `RunLogger(path: Path)` mit `event(kind: str, **data) -> None` und `finished(path: Path) -> bool` (statisch); `RunConfig(condition: str, max_steps: int = MAX_STEPS, max_context: int = MAX_CONTEXT_TOKENS)`, `RunResult(instance_id: str, condition: str, answer: tuple[str, ...], status: str, steps: int, prompt_tokens: int, completion_tokens: int, map_calls: int, seconds: float)` (frozen, mit `to_json()`/`from_json()`); `system_prompt(condition: str, map_text: str | None) -> str`; `prompt_hash() -> str`; `run_task(task: Task, box: Toolbox, map_text: str | None, llm: LLMClient, logger: RunLogger, cfg: RunConfig, count: TokenCounter) -> RunResult`.

- [ ] **Step 1: Helfer ergänzen**

```python
def reply_tool(name, args, p=100, c=10):
    import json
    from liniennetz.harness.llm import LLMReply, ToolCall
    return LLMReply(None, (ToolCall("c1", name, json.dumps(args)),), p, c)

def _task():
    from liniennetz.data.tasks import Task
    return Task("t1", "o/shop", "c", (FIXDIR / "issues" / "discount.md").read_text(), "")

TASK = _task()
```

- [ ] **Step 2: Failing test schreiben**

```python
import pytest
from liniennetz.harness.agent import RunConfig, prompt_hash, run_task, system_prompt
from liniennetz.harness.llm import FakeLLM, ServerDown
from liniennetz.harness.log import RunLogger
from tests.helpers import TASK, make_box, reply_tool, words

ANSWER = {"funktionen": ["shop/pricing.py::apply_discount"], "begruendung": ["Rabatt"]}

def test_run_task_ok(tmp_path):
    llm = FakeLLM([reply_tool("station", {"id": "S1"}), reply_tool("antworte", ANSWER)])
    log = tmp_path / "r.jsonl"
    res = run_task(TASK, make_box(), "KARTE", llm, RunLogger(log), RunConfig("K4"), words)
    assert (res.status, res.steps, res.prompt_tokens, res.completion_tokens, res.map_calls) == ("ok", 2, 200, 20, 1)
    assert res.answer == ("shop/pricing.py::apply_discount",)
    assert RunLogger.finished(log)

def test_three_llm_errors_end_with_error(tmp_path):
    llm = FakeLLM([RuntimeError("down")] * 3)
    res = run_task(TASK, make_box(), "KARTE", llm, RunLogger(tmp_path / "r.jsonl"), RunConfig("K4"), words)
    assert (res.status, res.answer) == ("error", ())

def test_step_limit_gives_no_answer(tmp_path):
    llm = FakeLLM([reply_tool("suche", {"text": "total"})] * 3)
    res = run_task(TASK, make_box(False), None, llm, RunLogger(tmp_path / "r.jsonl"), RunConfig("K0", max_steps=3), words)
    assert (res.status, res.steps) == ("no_answer", 3)

def test_context_budget_stops_run(tmp_path):
    llm = FakeLLM([reply_tool("suche", {"text": "total"}, p=70_000)] * 2)
    res = run_task(TASK, make_box(False), None, llm, RunLogger(tmp_path / "r.jsonl"), RunConfig("K0"), words)
    assert (res.status, res.steps) == ("budget", 1)

def test_map_text_only_in_map_conditions():
    assert "KARTE-XYZ" in system_prompt("K4", "KARTE-XYZ")
    assert "KARTE-XYZ" not in system_prompt("K0", None)

def test_prompt_hash_is_a_stable_sha256():
    assert len(prompt_hash()) == 64 and prompt_hash() == prompt_hash()

def test_server_down_is_raised_not_counted(tmp_path):
    with pytest.raises(ServerDown):
        run_task(TASK, make_box(), "KARTE", FakeLLM([ServerDown("weg")]),
                 RunLogger(tmp_path / "r.jsonl"), RunConfig("K4"), words)
```

- [ ] **Step 3: Test ausführen, er muss fehlschlagen**

Run: `uv run pytest tests/test_agent.py -v`
Expected: FAIL mit `ModuleNotFoundError`

- [ ] **Step 4: `log.py`, Prompt-Vorlage und `agent.py` implementieren**

`RunLogger` schreibt pro Ereignis eine JSON-Zeile `{"kind": ..., **data}` im Anhängemodus; `finished` sucht eine Zeile mit `"kind": "result"`.

`prompts/system.md` ist die einzige Quelle des System-Prompts, mit zwei Abschnitten, getrennt durch eine Zeile `---KARTE---`: Der erste gilt immer, der zweite nur mit Karte und enthält den Platzhalter `{karte}`. Gelesen wird die Datei über `Path(__file__).parent / "prompts" / "system.md"`, ersetzt wird mit `str.replace`, weil der Prompt JSON-Beispiele mit geschweiften Klammern enthalten darf. Inhalt des ersten Teils: die Aufgabe (betroffene Funktionen finden, nichts ändern), das Antwortformat `datei.py::Klasse.methode`, höchstens 10 Funktionen, Abschluss nur über `antworte`. Inhalt des zweiten Teils: der Kartentext und die Anweisung, zuerst die Karte zu lesen und den Weg über Stationen zu begründen. Der Wortlaut wird nur auf Dev-Aufgaben abgestimmt und mit dem Freeze eingefroren. `prompt_hash` = SHA-256 der Datei.

`run_task`: Nachrichten = System, dann User mit `task.problem_statement`. Pro Schritt bis `cfg.max_steps`:
1. Liegt `prompt_tokens + completion_tokens` des letzten Aufrufs plus `count` der seither angehängten Nachrichten über `cfg.max_context`: Status `budget`.
2. `llm.chat`. `ServerDown` wird sofort weitergeworfen. Jede andere Exception zählt nicht als Schritt, aber zum Fehlerzähler; bei `LLM_ERROR_LIMIT` Fehlern in Folge Status `error`.
3. Antwort ohne Werkzeugaufruf: Hinweis „Bitte nutze ein Werkzeug oder `antworte`." anhängen; zählt als Schritt.
4. Sonst jeden Werkzeugaufruf über `box.call` ausführen, Ergebnis als `tool`-Nachricht anhängen; ist es final, Status `ok`.

Nach dem letzten Schritt ohne Antwort: `no_answer`. Jeder Aufruf und jedes Werkzeugergebnis wird protokolliert, zum Schluss das Ereignis `result` mit `RunResult.to_json()`.

- [ ] **Step 5: Test ausführen, er muss bestehen**

Run: `uv run pytest tests/test_agent.py -v`
Expected: PASS (7 Tests)

- [ ] **Step 6: Commit**

```bash
git add -A && git commit -m "Agentenschleife, Prompt-Vorlage und Protokoll"
```

---

### Task 13: Auswertung, Statistik und G0-Urteil

**Files:**
- Create: `src/liniennetz/eval/__init__.py`, `src/liniennetz/eval/answer.py`, `src/liniennetz/eval/metrics.py`, `src/liniennetz/eval/stats.py`, `src/liniennetz/eval/gate.py`, `src/liniennetz/eval/report.py`
- Test: `tests/test_eval.py`

**Interfaces:**
- Consumes: `CodeGraph`.
- Produces: `canonicalize(raw: str, repo_root: str, graph: CodeGraph) -> str | None`; `canonical_list(raws: list[str], repo_root: str, graph: CodeGraph, limit: int = MAX_ANSWER_FUNCTIONS) -> list[str]`; `acc_at_k(pred: list[str], gold: set[str], k: int) -> bool`; `file_of(node_id: str) -> str`; `file_acc_at_k(pred: list[str], gold: set[str], k: int) -> bool`; `paired_bootstrap(a: list[bool], b: list[bool], level: float = CI_LEVEL, n: int = 10_000, seed: int = SEED) -> tuple[float, float, float]` (Differenz in Prozentpunkten, untere, obere Grenze); `mcnemar_exact(a: list[bool], b: list[bool]) -> float`; `G0Result(verdict: str, diff_all: float, ci_all: tuple[float, float], diff_hard: float, ci_hard: tuple[float, float], diff_vs_llm: float, reason: str)` (frozen); `g0_decision(k4: list[bool], k1: list[bool], k3: list[bool], hard: list[bool]) -> G0Result`; `build_report(records: dict[str, list[dict]], hard: dict[str, bool], g0: G0Result | None, repo_of: dict[str, str] | None = None, meta: dict[str, str] | None = None) -> str`.

- [ ] **Step 1: Failing test schreiben**

```python
import pytest
from liniennetz.eval.answer import canonical_list, canonicalize
from liniennetz.eval.gate import g0_decision
from liniennetz.eval.metrics import acc_at_k, file_acc_at_k
from liniennetz.eval.report import build_report
from liniennetz.eval.stats import mcnemar_exact, paired_bootstrap
from liniennetz.graph.build import build_graph
from tests.helpers import FIX

ROOT = "/work/repo"
N = 400
K1 = [i < 160 for i in range(N)]
K3 = [i < 180 for i in range(N)]
HARD = [i % 2 == 0 for i in range(N)]

def verdict(k4, k1=K1, k3=K3, hard=HARD):
    return g0_decision(k4, k1, k3, hard).verdict

def test_canonicalize_variants():
    g = build_graph(FIX)
    assert canonicalize("`./shop/pricing.py::apply_discount`", ROOT, g) == "shop/pricing.py::apply_discount"
    assert canonicalize("a/shop/service.py::OrderService.place", ROOT, g) == "shop/service.py::OrderService.place"
    assert canonicalize("/work/repo/shop/api.py::create_order", ROOT, g) == "shop/api.py::create_order"
    assert canonicalize("shop/service.py::place", ROOT, g) == "shop/service.py::OrderService.place"
    assert canonicalize("apply_discount", ROOT, g) == "shop/pricing.py::apply_discount"
    assert canonicalize("nonsense", ROOT, g) is None

def test_canonical_list_dedupes_and_limits():
    g = build_graph(FIX)
    raws = ["apply_discount", "shop/pricing.py::apply_discount", "nonsense"] + ["create_order"] * 20
    assert canonical_list(raws, ROOT, g) == ["shop/pricing.py::apply_discount", "shop/api.py::create_order"]

def test_acc_at_k():
    assert acc_at_k(["a", "b", "c"], {"b"}, 2) and not acc_at_k(["a", "b", "c"], {"b"}, 1)
    assert not acc_at_k(["a", "b"], {"b", "x"}, 5)
    with pytest.raises(ValueError):
        acc_at_k(["a"], set(), 5)
    assert file_acc_at_k(["f.py::a", "f.py::b", "g.py::c"], {"g.py::z"}, 2)

def test_paired_bootstrap_and_mcnemar():
    a = [True, True, True, False] * 25
    b = [True, False, False, False] * 25
    diff, lo, hi = paired_bootstrap(a, b)
    assert diff == 50.0 and 0 < lo <= diff <= hi
    assert mcnemar_exact(a, b) < 1e-10 and mcnemar_exact(a, a) == 1.0

def test_g0_levels():
    assert verdict([i < 200 for i in range(N)]) == "weiter"
    assert verdict([i < 184 for i in range(N)]) == "weiter-angepasst"
    assert verdict([i < 172 for i in range(N)]) == "grauzone"
    assert verdict([i < 164 for i in range(N)]) == "stopp"

def test_g0_llm_map_ahead_is_grey():
    assert verdict([i < 200 for i in range(N)], k3=[i < 220 for i in range(N)]) == "grauzone"

def test_g0_hard_cases_can_carry_adjusted_targets():
    k1 = [100 <= i < 260 for i in range(N)]
    k4 = [(i < 16) or (104 <= i < 260) for i in range(N)]
    k3 = [200 <= i < 360 for i in range(N)]
    assert verdict(k4, k1=k1, k3=k3, hard=[i < 100 for i in range(N)]) == "weiter-angepasst"

def test_report_has_tables_and_metadata():
    rec = {"instance_id": "t1", "acc1": True, "acc5": True, "acc10": True, "facc5": True,
           "tokens": 1000, "steps": 4, "seconds": 30.0, "map_calls": 2, "status": "ok", "answer": []}
    md = build_report({"K4": [rec]}, {"t1": True}, None, repo_of={"t1": "o/shop"}, meta={"prompt_sha256": "abc"})
    assert ("| Bedingung | n | Acc@1 | Acc@5 | Acc@10 | Datei-Acc@5 | Tokens (Mittel) | "
            "Schritte (Mittel) | Sekunden (Mittel) | Kartennutzung |") in md
    assert "## Acc@5 nach Repo" in md and "## Metadaten" in md and "prompt_sha256: abc" in md
```

- [ ] **Step 2: Test ausführen, er muss fehlschlagen**

Run: `uv run pytest tests/test_eval.py -v`
Expected: FAIL mit `ModuleNotFoundError`

- [ ] **Step 3: Auswertung implementieren**

`canonicalize`, in dieser Reihenfolge: Leerraum und Backticks entfernen; Präfix `repo_root + "/"`, dann `./`, `a/`, `b/` entfernen; an `::` trennen, sonst am letzten `:`. Ohne Pfad: eindeutiger Treffer von `by_name`, sonst `None`. Mit Pfad: exakte ID, sonst ein eindeutiger Knoten derselben Datei mit gleichem letztem Namensteil, sonst `None`. `canonical_list` dedupliziert in Reihenfolge und kürzt auf `limit`.

`acc_at_k`: `ValueError` bei leerem `gold`, sonst `gold ⊆ set(pred[:k])`. `file_acc_at_k` vergleicht die Dateien (`file_of` = Teil vor `::`), Vorhersagedateien dedupliziert in Reihenfolge.

`paired_bootstrap`: Differenz = 100 · (Mittel a − Mittel b); Indizes mit `numpy.random.default_rng(seed)` ziehen; Perzentil-Intervall zum Niveau `level`. `mcnemar_exact`: diskordante Paare zählen; bei 0 diskordanten 1.0, sonst `scipy.stats.binomtest(n01, n01 + n10, 0.5).pvalue`.

`g0_decision`, exakt (Differenzen und Intervalle aus `paired_bootstrap(k4, k1)`, `_hard` auf den schweren Aufgaben, `diff_vs_llm` = 100 · (Mittel k4 − Mittel k3)):

```python
ahead = diff_vs_llm > 0
if ahead and ci_all[0] > 0 and diff_all >= G0_FULL:
    verdict = "weiter"
elif ahead and ci_all[0] > 0 and diff_all >= G0_REDUCED:
    verdict = "weiter-angepasst"
elif diff_all < G0_STOP and diff_hard < 10:
    verdict = "stopp"
elif ahead and ci_hard[0] > 0 and diff_hard >= G0_HARD:
    verdict = "weiter-angepasst"
else:
    verdict = "grauzone"
```

`reason` nennt das greifende Kriterium; liegt die LLM-Karte vorn, steht dort „LLM-Karte vorn: Mischform prüfen".

`build_report`: eine Tabelle mit der Kopfzeile aus dem Test, eine Zeile je Bedingung (Anteile in Prozent mit einer Nachkommastelle, Kartennutzung = Anteil der Läufe mit `map_calls > 0`), dieselbe Tabelle für die schweren Fälle, darunter `## Acc@5 nach Repo` (Zeile je Repo, Spalte je Bedingung), der G0-Block mit Urteil, Differenzen, Intervallen und `reason`, zuletzt `## Metadaten` mit den Einträgen `schlüssel: wert`, nach Schlüssel sortiert.

- [ ] **Step 4: Test ausführen, er muss bestehen**

Run: `uv run pytest tests/test_eval.py -v`
Expected: PASS (8 Tests)

- [ ] **Step 5: Commit**

```bash
git add -A && git commit -m "Auswertung, Statistik und G0-Urteil"
```

---

### Task 14: Pipeline, Freeze und CLI

**Files:**
- Create: `src/liniennetz/pipeline.py`, `src/liniennetz/cli.py`
- Modify: `pyproject.toml` (`[project.scripts] liniennetz = "liniennetz.cli:main"`)
- Test: `tests/test_pipeline.py`

**Interfaces:**
- Consumes: alle vorherigen Tasks.
- Produces: `TaskContext(root: Path, graph: CodeGraph, labels: TaskLabels, maps: dict[str, StationMap])`; `evaluate_run(result: RunResult, labels: TaskLabels, root: Path, graph: CodeGraph) -> dict` (Schlüssel wie im Report-Test plus `condition`; `answer` = kanonische Liste); `run_condition(condition: str, tasks: list[Task], ctx: dict[str, TaskContext], llm: LLMClient, outdir: Path, count: TokenCounter, limit: int | None = None, workers: int = 1) -> list[dict]`; `probe_tools(llm: LLMClient, n: int = 20) -> tuple[int, int]` (gültig, gesamt); `agreement(a: list[dict], b: list[dict]) -> float`; `preregistration_text(meta: dict[str, str]) -> str`; `main(argv: list[str] | None = None) -> int`.

- [ ] **Step 1: Failing test schreiben**

```python
import pytest
from liniennetz.cli import main
from liniennetz.data.tasks import Task
from liniennetz.graph.build import build_graph
from liniennetz.harness.llm import FakeLLM, LLMReply, ServerDown
from liniennetz.labels.routes import label_task
from liniennetz.maps.model import build_map
from liniennetz.pipeline import TaskContext, agreement, preregistration_text, probe_tools, run_condition
from tests.helpers import FIX, FIXDIR, SCORES, reply_tool, words

ISSUE = (FIXDIR / "issues" / "discount.md").read_text()
FIXES = {"shop/pricing.py::apply_discount"}

def context():
    g = build_graph(FIX)
    labels = label_task("t1", "o/shop", ISSUE, FIXES, g)
    return {"t1": TaskContext(root=FIX, graph=g, labels=labels,
                              maps={"K4": build_map("K4", SCORES, g, words, budget=10_000)})}

def test_run_condition_evaluates_and_resumes(tmp_path):
    task = Task("t1", "o/shop", "c", ISSUE, "")
    llm = FakeLLM([reply_tool("antworte", {"funktionen": ["apply_discount"], "begruendung": ["x"]})])
    recs = run_condition("K4", [task], context(), llm, tmp_path, words)
    assert (recs[0]["acc5"], recs[0]["status"], recs[0]["condition"]) == (True, "ok", "K4")
    assert recs[0]["answer"] == ["shop/pricing.py::apply_discount"]
    assert (tmp_path / "K4" / "t1.jsonl").exists()
    assert run_condition("K4", [task], context(), FakeLLM([]), tmp_path, words) == recs

def test_run_condition_aborts_on_server_down(tmp_path):
    task = Task("t1", "o/shop", "c", ISSUE, "")
    with pytest.raises(ServerDown):
        run_condition("K4", [task], context(), FakeLLM([ServerDown("weg")]), tmp_path, words)
    assert not (tmp_path / "K4" / "t1.jsonl").exists()

def test_probe_tools_counts_valid_calls():
    llm = FakeLLM([reply_tool("suche", {"text": "compute_total"}), LLMReply("kein Werkzeug", (), 1, 1)])
    assert probe_tools(llm, n=2) == (1, 2)

def test_agreement_compares_hits_and_top5():
    a = [{"instance_id": "1", "acc5": True, "answer": ["x"]}, {"instance_id": "2", "acc5": False, "answer": ["y"]}]
    b = [{"instance_id": "1", "acc5": True, "answer": ["x"]}, {"instance_id": "2", "acc5": True, "answer": ["z"]}]
    assert agreement(a, b) == 0.5

def test_preregistration_lists_keys_sorted_and_names_the_rule():
    text = preregistration_text({"test_sha256": "a" * 64, "git_commit": "abc", "prompt_sha256": "b" * 64})
    assert text.index("git_commit") < text.index("prompt_sha256") < text.index("test_sha256")
    assert "G0" in text and "7.5" in text

def test_cli_help_exits_cleanly():
    with pytest.raises(SystemExit) as exc:
        main(["--help"])
    assert exc.value.code == 0
```

- [ ] **Step 2: Test ausführen, er muss fehlschlagen**

Run: `uv run pytest tests/test_pipeline.py -v`
Expected: FAIL mit `ModuleNotFoundError`

- [ ] **Step 3: `pipeline.py` implementieren**

`run_condition`: Protokolle unter `outdir/{condition}/{instance_id}.jsonl`. Zu Beginn werden unfertige Protokolle der Bedingung gelöscht, damit nach jedem Abbruch (Serverausfall, Stromausfall, Strg+C) die offenen Aufgaben sauber neu starten. Ist ein Protokoll fertig (`RunLogger.finished`), wird sein `result` gelesen statt neu zu laufen. Wirft `run_task` `ServerDown`, wird das Protokoll dieser Aufgabe gelöscht und die Exception weitergereicht; mit `workers > 1` werden noch nicht gestartete Aufgaben abgesagt. Sonst `Toolbox` mit der Karte der Bedingung (K0: keine) bauen, `run_task` ausführen und `evaluate_run` aufrufen. Mit `workers > 1` laufen Aufgaben parallel in einem `ThreadPoolExecutor`, Ergebnisse in Eingabereihenfolge. `evaluate_run` kanonisiert die Antwort und berechnet `acc1`, `acc5`, `acc10` gegen `labels.fixes` und `facc5` gegen deren Dateien; ein Status ungleich `ok` ergibt überall `False`.

`probe_tools`: n-mal die feste Bitte „Suche nach dem Text compute_total mit dem Werkzeug suche." mit nur dem Schema von `suche`; gültig ist genau ein Aufruf von `suche`, dessen Argumente JSON mit dem Schlüssel `text` sind. `agreement`: über gemeinsame `instance_id`s der Anteil mit gleichem `acc5` und gleichen ersten fünf Einträgen von `answer`. `preregistration_text`: Überschrift, die Einträge `schlüssel: wert` nach Schlüssel sortiert, darunter die G0-Regel mit den Werten aus `config` (`G0_FULL`, `G0_REDUCED`, `G0_STOP`, `G0_HARD`, `CI_LEVEL`).

- [ ] **Step 4: `cli.py` implementieren**

Gemeinsame Optionen: `--work data/phase0`, `--cache cache`, `--server http://localhost:8080`, `--tool-protocol {native,text}` (bei `text` wird der Client in `TextToolAdapter` gehüllt). Unterbefehle, jeder verbindet bereits getestete Bausteine:
- `select`: `load_swe_gym`, Fix-Funktionen aller Aufgaben über `show_file` am jeweiligen Basis-Commit (`fixes.jsonl`), dann `select_tasks` und `write_selection`; gibt die Zahl der Ausschlüsse je Grund aus.
- `graphs [--resolver name|jedi]`: `checkout` und `build_graph` für alle Aufgaben aus Dev, Test und beiden Reserven; gibt den Anteil der vom Patch geänderten Python-Dateien aus, die sich parsen lassen.
- `labels [--sample N]`: `label_task` je Aufgabe; Pool der Ideal-Karte = alle Aufgaben des Repos mit Fix-Funktionen, jeweils im Graph der Zielaufgabe; gibt den Anteil schwerer Fälle je Repo aus. Mit `--sample N` N zufällige Dev-Aufgaben (Seed 0) mit Issue-Anfang, Einstiegen, Fix-Funktionen und Weg zur Prüfung von Hand.
- `maps --kind K1|K3|K4|K4s`: K1 pro Aufgabe mit `run_aider_map` und `AIDER_MAP_TOKENS`, bis mindestens k IDs geparst sind. K3: Zusammenfassungen einmal pro Repo am mittleren Commit, Auswahl pro Zeitabschnitt (`bucket_commits` mit `commit_time`), Projektion je Aufgabe; liegt `survival` unter `MIN_SURVIVAL`, Auswahl für diese Aufgabe neu mit denselben Zusammenfassungen. K4 per `oracle_scores`, K4s per `oracle_scores(..., strict=True)`. Danach `build_map` je Aufgabe; Bauzeiten und Stationszahlen werden gesichert.
- `coverage`: Anteil der Aufgaben, deren Fix-Funktionen K1, K3, K4, K4s und K4-Vergangenheit (Pool nur mit früheren Commits, über `allowed_ids`) abdecken.
- `check-edges`: `jedi_precision` für zwei Repos mit je 100 Kanten.
- `probe-tools`: `probe_tools` gegen den Server.
- `check-determinism [--n 30]`: K0 zweimal auf n Dev-Aufgaben in getrennte Ordner, Ausgabe von `agreement`.
- `freeze --gguf PFAD --server-cmd "…" [--primary all|hard]`: schreibt `preregistration.md` mit Git-Commit, SHA-256 von `test.jsonl`, `reserve_a.jsonl` und `reserve_b.jsonl`, `prompt_hash()`, SHA-256 der GGUF-Datei, llama.cpp-Version aus `/props`, Startzeile des Servers, Werkzeugprotokoll und `primary` (Standard `all`); bricht ab, wenn das Arbeitsverzeichnis uncommittete Änderungen hat.
- `run --split dev|test|reserve_a|reserve_b --condition K0|K1|K3|K4|K4s|all [--limit N] [--workers N]`: K0 läuft auf dem Test-Split nur auf `subsample(test, K0_SUBSAMPLE)`, K4s nur auf `subsample(test, K4S_SUBSAMPLE)`. Auf `test` und den Reserven verweigert `run` den Start, wenn `preregistration.md` fehlt, das Arbeitsverzeichnis uncommittete Änderungen hat, sich seit dem eingetragenen Commit Dateien außerhalb von `data/phase0/` geändert haben (`git diff --quiet <commit> HEAD -- . ':(exclude)data/phase0'`) oder der SHA-256 der Split-Datei nicht dem eingetragenen entspricht. Bricht ein Lauf mit `ServerDown` ab, meldet die CLI „Server nicht erreichbar, Lauf abgebrochen; ein neuer Start setzt fort." und endet mit Exit-Code 2.
- `report --split …`: `build_report` mit `g0_decision` (nur mit K1, K3, K4 auf denselben Aufgaben), Repo-Zuordnung und Metadaten nach `report.md` und auf stdout. Steht in der Vorregistrierung `primary: hard`, entscheidet G0 mit denselben Schwellen nur auf den schweren Fällen. `--with-reserve` wertet Test und Reserve A gemeinsam aus.

- [ ] **Step 5: Test ausführen, er muss bestehen**

Run: `uv run pytest tests/test_pipeline.py -v`
Expected: PASS (6 Tests)

- [ ] **Step 6: Gesamte Testsuite ausführen**

Run: `uv run pytest -q`
Expected: alle Tests grün

- [ ] **Step 7: Commit**

```bash
git add -A && git commit -m "Pipeline, Freeze und CLI"
```

---

### Task 15: Phase-0-Läufe und G0-Entscheidung (Runbook)

**Files:**
- Create: `docs/g0-memo.md`

**Interfaces:**
- Consumes: CLI aus Task 14.

**Streichliste, falls die Zeit knapp wird** (in dieser Reihenfolge, nie die Testmenge von K1, K3 und K4): K4s von 280 auf 140 Aufgaben · K0 von 150 auf 75 · Dev-Pilot von 100 auf 50 Aufgaben · Determinismus-Check von 30 auf 15.

- [ ] **Step 1: Qwen4 starten und Durchsatz messen**

Run: `llama-server -m "$QWEN4_GGUF" --jinja -c 65536 -ngl 99 --port 8080`, danach zum Vergleich mit `-c 131072 --parallel 2`
Expected: `curl localhost:8080/props` zeigt ein Chat-Template mit Werkzeugaufrufen. Übernommen wird die Variante mit dem höheren Gesamtdurchsatz, sofern jeder Slot 64.000 Tokens Kontext hat; mit zwei Slots läuft `run` mit `--workers 2`. Passen Modell und Kontext nicht vollständig in die 24 GB, den KV-Cache mit `-ctk q8_0 -ctv q8_0` verkleinern (braucht Flash-Attention; `llama-server --help` zeigt die passende Option der installierten Version). Die gewählte Startzeile gilt für alle Bedingungen und wird in Step 10 eingefroren. Für Nachtläufe den Server in einer Schleife starten, die ihn nach einem Absturz neu startet: `while true; do llama-server …; sleep 5; done`.

- [ ] **Step 2: Werkzeugaufrufe prüfen**

Run: `uv run liniennetz probe-tools`
Expected: mindestens 19 von 20 gültig. Sonst zuerst `--chat-template-file` prüfen, dann `uv run liniennetz --tool-protocol text probe-tools`; dieses Protokoll gilt dann für alle Läufe.

- [ ] **Step 3: Aufgaben aufteilen**

Run: `uv run liniennetz select`
Expected: 100, 560, 150 und 150 Aufgaben in den vier Listen, `SHA256SUMS`, Ausgabe der Ausschlüsse je Grund. `SHA256SUMS` committen.

- [ ] **Step 4: Straßennetze bauen und Kanten prüfen**

Run: `uv run liniennetz graphs` und danach `uv run liniennetz check-edges`
Expected: mindestens 95 % der vom Patch geänderten Dateien parsen; Jedi-Präzision mindestens 0,80. Liegt sie darunter, `graphs --resolver jedi` erneut laufen lassen und das im Memo vermerken.

- [ ] **Step 5: Labels bauen und von Hand prüfen**

Run: `uv run liniennetz labels`, dann `uv run liniennetz labels --sample 20`
Expected: Bei mindestens 18 der 20 Dev-Aufgaben stimmen Fix-Funktionen, Einstieg und Weg beim Lesen von Issue und Patch. Fehler notieren; bei mehr als zwei Fehlern Regeln in Task 5 oder 6 nachschärfen und den Schritt wiederholen.

- [ ] **Step 6: Karten bauen**

Run: `uv run liniennetz maps --kind K1`, `--kind K3`, `--kind K4` und `--kind K4s`
Expected: Karten für alle Aufgaben aus Dev, Test und Reserve A, je höchstens 3.000 Tokens; die mittleren Stationszahlen von K1, K3 und K4 liegen höchstens 10 % auseinander, sonst Ursache klären.

- [ ] **Step 7: Offline-Vortest**

Run: `uv run liniennetz coverage`
Expected: eine Tabelle der Abdeckung von K1, K3, K4, K4s und K4-Vergangenheit. Deckt K4 nicht mehr ab als K1, vor den Agentenläufen die Definition der Lösungswege prüfen.

- [ ] **Step 8: Dev-Pilot und Abstimmung**

Run: `uv run liniennetz run --split dev --condition all && uv run liniennetz report --split dev`
Expected: keine Abstürze, überwiegend Status `ok`, mittlere Laufzeit notiert. Aus der mittleren Laufzeit die Dauer der Testläufe hochrechnen (etwa 2.100 Läufe); passt sie nicht in zehn Nächte, die Streichliste anwenden. Liegt K0 unter 10 % Acc@5, zuerst den Harness auf Fehler prüfen; liegt K0 über 75 %, beim Freeze `--primary hard` setzen. Prompts und Format dürfen hier höchstens zweimal geändert werden, jedes Mal nur anhand von Dev-Protokollen.

- [ ] **Step 9: Determinismus prüfen**

Run: `uv run liniennetz check-determinism --n 30`
Expected: Übereinstimmung mindestens 0,90. Darunter den Wert im Memo festhalten; die Messung bleibt gültig, weil alle Bedingungen gepaart laufen, wird aber verrauschter.

- [ ] **Step 10: Einfrieren**

Run: offene Änderungen committen, bis `git status --short` leer ist; dann `uv run liniennetz freeze --gguf "$QWEN4_GGUF" --server-cmd "<Startzeile aus Step 1>"` und `git add data/phase0/preregistration.md && git commit -m "Vorregistrierung Phase 0"`
Expected: `preregistration.md` im Repo; ab hier keine Änderung mehr an Code, Prompts, Listen oder Serverstart.

- [ ] **Step 11: Testläufe**

Run: `uv run liniennetz run --split test --condition all --limit 50`, kurz auf Abstürze prüfen (keine Abstimmung erlaubt), dann nachts `until uv run liniennetz run --split test --condition all; do sleep 120; done` bis zum Ende
Expected: Ergebnisse für 560 Aufgaben bei K1, K3 und K4, 150 bei K0, 280 bei K4s. Zeigt sich ein Fehler im Harness, wird er behoben, neu eingefroren, und alle Testläufe starten von vorn; die Änderung steht im Memo. Ergebnisse werden dabei nicht angesehen.

- [ ] **Step 12: Auswerten und entscheiden**

Run: `uv run liniennetz report --split test`
Expected: Urteil `weiter`, `weiter-angepasst`, `grauzone` oder `stopp` in `report.md`. Bei `grauzone`: `run --split reserve_a --condition K1`, `K3` und `K4`, dann `report --split test --with-reserve` und einmal mit allen Daten entscheiden; lautet das Urteil wieder `grauzone`, gilt `stopp`.

- [ ] **Step 13: G0-Memo schreiben und committen**

`docs/g0-memo.md`, höchstens zwei Seiten: Ergebnistabelle aus `report.md`, Urteil mit Begründung, Abdeckung aus Step 7, Auffälligkeiten aus Step 5 und Step 8, Determinismus aus Step 9, Ergebnis von K4s, nächster Schritt nach Abschnitt „Entscheidungspunkte“ der Spec.

```bash
git add docs/g0-memo.md && git commit -m "G0-Memo"
```
