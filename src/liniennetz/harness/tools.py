"""Tools of the navigator: oeffne, suche, springe, station and antworte.

A call returns the text for the model and whether the run is over; it never raises.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

import jedi
import jedi.cache

from liniennetz.config import MAX_ANSWER_FUNCTIONS, OPEN_MAX_LINES, SEARCH_MAX_HITS, STATION_MAX_CODE_LINES
from liniennetz.graph.model import CodeGraph, FunctionNode
from liniennetz.harness.position import PositionTracker
from liniennetz.maps.model import Station, StationMap

_HIT_MAX_CHARS = 200
_LINE_MAX_CHARS = 500  # per shown code line: one line of generated data must not fill the context (harness-4)
_CUT = "…[gekürzt]"
_SEARCH_TIMEOUT = 30.0  # seconds per ripgrep run
# Reproducible: no user config and no ignore files (Ruling 60; hidden files stay out without --hidden), hits in path
# order. Two runs, hits in .py files first (Ruling 61): top-level changelogs and doc folders sort before the code.
_RG_OPTIONS = ("--no-config", "--no-ignore", "--sort", "path",
               "--no-heading", "--line-number", "--fixed-strings", "--color", "never")
_SEARCH_GLOBS = ("*.py", "!*.py")
_DIFF_PREFIXES = ("a/", "b/")  # as in the paths of a git diff
_JUMP_MAX_HITS = 5
_MAX_NEIGHBOURS = 10  # callers and callees each in a station's result
_NONE = "–"
_STATION_ID = re.compile(r"◉?\s*[Ss]?(\d+)(?:\s.*)?", re.DOTALL)  # an id, maybe followed by text as in a label
# Jedi's and parso's caches are process-wide, and parso iterates over its parser cache on every parse: with run
# --workers > 1 (threads), a Jedi search and the clearing at a task's start take turns.
_JEDI_LOCK = threading.Lock()


def _schema(name: str, description: str, properties: dict[str, dict], required: list[str]) -> dict:
    return {"type": "function",
            "function": {"name": name, "description": description,
                         "parameters": {"type": "object", "properties": properties, "required": required}}}


_STRINGS = {"type": "array", "items": {"type": "string"}}
_SCHEMAS = {
    "oeffne": _schema(
        "oeffne", f"Zeigt Zeilen einer Datei des Repos mit Zeilennummern, höchstens {OPEN_MAX_LINES} auf einmal.",
        {"datei": {"type": "string", "description": "Pfad relativ zum Repo, z. B. paket/modul.py"},
         "von": {"type": "integer", "description": "erste Zeile, Standard 1"},
         "bis": {"type": "integer", "description": f"letzte Zeile, Standard von + {OPEN_MAX_LINES - 1}"}},
        ["datei"]),
    "suche": _schema(
        "suche", f"Sucht einen Text wörtlich (keine Regex) in allen Dateien des Repos, Treffer in .py-Dateien "
                 f"zuerst; höchstens {SEARCH_MAX_HITS} Treffer im Format datei:zeile:text.",
        {"text": {"type": "string", "description": "gesuchter Text"}},
        ["text"]),
    "springe": _schema(
        "springe", "Springt zur Definition einer Funktion oder Methode und zeigt ihren Code. Symbol: Name, "
                   "Klasse.methode, Punktname wie paket.modul.funktion oder ID datei.py::Klasse.methode.",
        {"symbol": {"type": "string", "description": "Name der Funktion oder Methode"}},
        ["symbol"]),
    "station": _schema(
        "station", "Zeigt eine Station der Karte: Code, Vorgänger und Nachfolger auf ihren Linien, Aufrufer und "
                   "Aufgerufene.",
        {"id": {"type": "string", "description": "Stations-ID, z. B. S3"}},
        ["id"]),
    "antworte": _schema(
        "antworte", f"Beendet die Suche mit der Rangliste der Funktionen, die für die Aufgabe geändert werden "
                    f"müssen: höchstens {MAX_ANSWER_FUNCTIONS}, die wahrscheinlichste zuerst.",
        {"funktionen": {**_STRINGS, "description": "Funktionen im Format datei.py::Klasse.methode oder "
                                                   "datei.py::funktion"},
         "begruendung": {**_STRINGS, "description": "je Funktion eine Zeile Begründung, in derselben Reihenfolge"}},
        ["funktionen"]),
}


class ToolError(Exception):
    """A call the model can correct; the message reaches it as "Fehler: <message>"."""


class Toolbox:
    """The tools of one run on the repo at repo_root; m and tracker are None without a map (K0).

    Creating one empties Jedi's process-wide caches (Ruling 35), so springe in a task does not depend on what
    earlier tasks of the process parsed; Jedi searches of other threads finish first (_JEDI_LOCK).
    """

    def __init__(self, repo_root: Path, graph: CodeGraph, m: StationMap | None,
                 tracker: PositionTracker | None) -> None:
        with _JEDI_LOCK:
            jedi.cache.clear_time_caches(delete_all=True)  # delete_all: parso's parser cache too
        # absolute also for Jedi: under a relative project path jedi 0.20.2 raises KeyError for dotted names
        self._root = repo_root.resolve()
        self._graph = graph
        self._map = m
        self._tracker = tracker
        self.final_answer: list[str] | None = None
        self.final_reasons: list[str] | None = None
        self.map_calls = 0
        self._tools: dict[str, Callable[[dict[str, Any]], str]] = {
            "oeffne": self._oeffne, "suche": self._suche, "springe": self._springe}
        if m is not None:
            self._tools["station"] = self._station
        self._tools["antworte"] = self._antworte

    def schemas(self) -> list[dict]:
        """OpenAI tool schemas, station only with a map."""
        return [_SCHEMAS[name] for name in self._tools]

    def call(self, name: str, arguments: str) -> tuple[str, bool]:
        """Result text and whether the run is over (after a successful antworte).

        With a tracker, every result but that of antworte ends with the line "Du bist hier: …".
        """
        try:
            if (tool := self._tools.get(name)) is None:
                raise ToolError(f"unbekanntes Werkzeug {name}")
            text, final = tool(_parse_arguments(arguments)), name == "antworte"
        except Exception as error:  # every error goes to the model as a message
            text, final = f"Fehler: {str(error) or type(error).__name__}", False
        if self._tracker is not None and name != "antworte":
            text = f"{text}\n{self._tracker.line()}"
        return text, final

    def _oeffne(self, args: dict[str, Any]) -> str:
        """Numbered lines von to bis of a repo file, at most OPEN_MAX_LINES; visits the line von."""
        path = self._repo_file(str(_required(args, "datei")))
        relative = path.relative_to(self._root).as_posix()
        lines = _read_lines(path)
        von = max(1, _line_number(args, "von", default=1))
        bis = min(_line_number(args, "bis", default=von + OPEN_MAX_LINES - 1), von + OPEN_MAX_LINES - 1)
        if von > min(bis, len(lines)):
            raise ToolError(f"keine Zeilen im Bereich {von}-{bis}; {relative} hat {len(lines)} Zeilen")
        if self._tracker is not None:
            self._tracker.visit_location(relative, von)
        return _numbered(lines, von, min(bis, len(lines)))

    def _suche(self, args: dict[str, Any]) -> str:
        """The first SEARCH_MAX_HITS lines of ripgrep, hits in .py files first, each cut to _HIT_MAX_CHARS characters;
        if there are more, a last line says how many."""
        text = str(_required(args, "text"))
        if (rg := shutil.which("rg")) is None:
            raise ToolError("ripgrep (rg) ist nicht installiert")
        hits: list[str] = []
        total, failure = 0, None
        for glob in _SEARCH_GLOBS:
            result = self._ripgrep(rg, text, glob)
            total += result.stdout.count(b"\n")  # ripgrep ends every hit with a line break
            lines = result.stdout.split(b"\n", SEARCH_MAX_HITS)[:SEARCH_MAX_HITS]
            hits += [line.decode("utf-8", "replace").rstrip("\r")[:_HIT_MAX_CHARS] for line in lines if line]
            if result.returncode not in (0, 1) and failure is None:  # 1 is "no match"; e.g. -9 if it was killed
                message = result.stderr.decode("utf-8", "replace").strip().split("\n")[0]
                failure = message or f"ripgrep endete mit Code {result.returncode}"
        if not hits:
            if failure is not None:
                raise ToolError(failure)
            return "Keine Treffer."
        if total > SEARCH_MAX_HITS:
            hits = [*hits[:SEARCH_MAX_HITS], f"… und {total - SEARCH_MAX_HITS} weitere Treffer; genauer suchen."]
        return "\n".join(hits)

    def _ripgrep(self, rg: str, text: str, glob: str) -> subprocess.CompletedProcess[bytes]:
        """ripgrep's search for text in the repo files that glob selects; ToolError after _SEARCH_TIMEOUT."""
        multiline = ["--multiline"] if "\n" in text else []  # a line break is part of the literal (Ruling 78)
        command = [rg, *_RG_OPTIONS, *multiline, "--glob", glob, "--", text, "."]
        try:
            return subprocess.run(command, cwd=self._root, stdin=subprocess.DEVNULL, capture_output=True,
                                  timeout=_SEARCH_TIMEOUT)
        except subprocess.TimeoutExpired:
            raise ToolError(f"Suche nach {_SEARCH_TIMEOUT:g} s abgebrochen") from None

    def _springe(self, args: dict[str, Any]) -> str:
        """Up to _JUMP_MAX_HITS functions named symbol and the code of the first; else Jedi's finds."""
        symbol = str(_required(args, "symbol")).strip()
        if not (hits := self._functions(symbol)):
            return self._definitions(symbol)
        if self._tracker is not None:
            self._tracker.visit_node(hits[0])
        return "\n".join([_listing("Treffer", hits, _JUMP_MAX_HITS), *self._code(self._graph.nodes[hits[0]])])

    def _functions(self, symbol: str) -> list[str]:
        """Ids of the nodes symbol names: the exact id, else by qualname, else by dotted module name.

        A dotted module name is the path without .py as in paket.modul.Klasse.methode, or a tail of it.
        """
        if symbol in self._graph.nodes:
            return [symbol]
        if hits := self._graph.by_name(symbol):
            return hits
        same_name = self._graph.by_name(symbol.rpartition(".")[2])
        return [nid for nid in same_name if f".{_dotted_name(self._graph.nodes[nid])}".endswith(f".{symbol}")]

    def _definitions(self, symbol: str) -> str:
        """Definitions in the repo that Jedi's project search finds for symbol, e.g. classes and modules.

        Jedi walks the file system unsorted, so all finds are sorted by path and line before the first _JUMP_MAX_HITS
        are shown. An error inside Jedi never reads as "nothing found": without finds in the repo it is the error of
        the call, after finds it follows them as the last line "Fehler: …".
        """
        found: set[tuple[str, int, str]] = set()
        failure = None
        try:
            with _JEDI_LOCK:
                for name in jedi.Project(self._root).search(symbol):
                    if (location := self._location(name)) is not None:
                        found.add(location)
        except Exception as error:  # e.g. one file Jedi cannot handle: the finds until then still reach the model
            failure = f"Jedi-Suche fehlgeschlagen: {str(error) or type(error).__name__}"
        if not found:
            if failure is not None:
                raise ToolError(failure)
            return f"Keine Definition gefunden: {symbol}"
        shown = sorted(found)[:_JUMP_MAX_HITS]
        lines = [f"Fundstellen von {symbol}:", *(f"{path}:{line} {what}" for path, line, what in shown)]
        if failure is not None:
            lines.append(f"Fehler: {failure}")
        return "\n".join(lines)

    def _location(self, name: jedi.api.classes.Name) -> tuple[str, int, str] | None:
        """Path, line and "type name" of a Jedi name in the repo; None outside it, e.g. in the standard library."""
        if name.module_path is None or not (path := Path(name.module_path).resolve()).is_relative_to(self._root):
            return None
        return path.relative_to(self._root).as_posix(), name.line or 1, f"{name.type} {name.name}"

    def _station(self, args: dict[str, Any]) -> str:
        """Code, neighbours on the lines, callers and callees of a station; visits it and counts a map call."""
        station = self._station_of(str(_required(args, "id")))
        node = self._graph.nodes[station.node_id]
        text = "\n".join([f"{station.sid} {node.id}", *self._code(node), *self._line_rows(station.sid),
                          _listing("Aufrufer", sorted(self._graph.callers(node.id)), _MAX_NEIGHBOURS),
                          _listing("Aufgerufene", sorted(self._graph.callees(node.id)), _MAX_NEIGHBOURS)])
        if self._tracker is not None:
            self._tracker.visit_station(station.sid)
        self.map_calls += 1
        return text

    def _station_of(self, given: str) -> Station:
        """Station of an id such as S1, s1, 1 or ◉S1, also followed by text as in the labels the tools print ("S1
        Klasse.methode [pfad]", "S1 pfad::Klasse.methode"); raises ToolError for an unknown one."""
        match = _STATION_ID.fullmatch(given.strip())
        try:
            return self._map.station(f"S{int(match.group(1))}" if match else given)
        except KeyError:
            raise ToolError(f"unbekannte Station {given}") from None

    def _line_rows(self, sid: str) -> list[str]:
        """Per line through sid, the stops before and after it; "Linien: –" if no line passes it."""
        rows = []
        for line in self._map.lines:
            if sid in line.stops:
                i = line.stops.index(sid)
                before = self._label(line.stops[i - 1]) if i > 0 else _NONE
                after = self._label(line.stops[i + 1]) if i + 1 < len(line.stops) else _NONE
                rows.append(f"{line.lid}: Vorgänger {before}, Nachfolger {after}")
        return rows or [f"Linien: {_NONE}"]

    def _label(self, sid: str) -> str:
        return f"{sid} {self._graph.nodes[self._map.station(sid).node_id].qualname}"

    def _antworte(self, args: dict[str, Any]) -> str:
        """Stores the answer; funktionen may be one text with line breaks or commas between functions."""
        functions = _texts(_required(args, "funktionen"), separator=r"[\n,]")
        self.final_answer, self.final_reasons = functions, _texts(args.get("begruendung"), separator=r"\n")
        return "Antwort gespeichert."

    def _repo_file(self, datei: str) -> Path:
        """The file datei names in the repo: as given, else without a prefix a/ or b/.

        Relative paths count from the repo root; a leading ./ and the absolute repo path are fine. Raises
        ToolError for a missing file and for a path out of the repo, symlinks resolved.
        """
        name = datei.strip().removeprefix("./")
        unprefixed = [name.removeprefix(prefix) for prefix in _DIFF_PREFIXES if name.startswith(prefix)]
        for candidate in [name, *unprefixed]:
            path = (self._root / candidate).resolve()
            if path.is_relative_to(self._root) and path.is_file():
                return path
        raise ToolError(f"Datei nicht gefunden: {datei}")

    def _code(self, node: FunctionNode) -> list[str]:
        """Location line and the first STATION_MAX_CODE_LINES numbered lines of node."""
        lines = _read_lines(self._root / node.path)
        last = min(node.end_line, node.start_line + STATION_MAX_CODE_LINES - 1)
        return [f"{node.path}:{node.start_line}-{node.end_line}", _numbered(lines, node.start_line, last)]


def _parse_arguments(arguments: str) -> dict[str, Any]:
    """The JSON object of a call; empty text is an object without arguments."""
    if not arguments.strip():
        return {}
    try:
        value = json.loads(arguments)
    except json.JSONDecodeError:
        value = None
    if not isinstance(value, dict):
        raise ToolError("Argumente sind kein gültiges JSON")
    return value


def _missing(value: Any) -> bool:
    """None (a missing key or JSON null) or a blank string."""
    return value is None or (isinstance(value, str) and not value.strip())


def _required(args: dict[str, Any], name: str) -> Any:
    if _missing(value := args.get(name)):
        raise ToolError(f"fehlendes Argument {name}")
    return value


def _texts(value: Any, separator: str) -> list[str]:
    """Stripped non-blank texts of a list, or of a string split at the regex separator; [] for None."""
    if value is None:
        return []
    items = value if isinstance(value, list) else re.split(separator, str(value))
    return [text for item in items if (text := str(item).strip())]


def _line_number(args: dict[str, Any], name: str, default: int) -> int:
    """Argument name as an int, also from a string such as "12"; default if it is missing."""
    if _missing(value := args.get(name)):
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        raise ToolError(f"{name} ist keine Zeilennummer: {value}") from None


def _read_lines(path: Path) -> list[str]:
    """Lines of a text file, numbered as Python and the graph number them (universal newlines).

    Bytes that are not UTF-8 become U+FFFD, so a file in another encoding still opens.
    """
    lines = path.read_text(encoding="utf-8", errors="replace").split("\n")
    return lines[:-1] if lines[-1] == "" else lines


def _listing(label: str, items: list[str], limit: int) -> str:
    """Text "label: a, b" with at most limit items and the number of the rest; "label: –" without items."""
    if not items:
        return f"{label}: {_NONE}"
    rest = f" (und {len(items) - limit} weitere)" if len(items) > limit else ""
    return f"{label}: {', '.join(items[:limit])}{rest}"


def _dotted_name(node: FunctionNode) -> str:
    """Module and qualname joined by dots, e.g. shop.service.OrderService.place; __init__ is the package."""
    parts = node.path.removesuffix(".py").split("/")
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join([*parts, node.qualname])


def _numbered(lines: list[str], first: int, last: int) -> str:
    """Lines first to last with their numbers, each cut to _LINE_MAX_CHARS characters plus _CUT."""
    return "\n".join(f"{nr}: {_cut(lines[nr - 1])}" for nr in range(first, last + 1))


def _cut(line: str) -> str:
    return line if len(line) <= _LINE_MAX_CHARS else line[:_LINE_MAX_CHARS] + _CUT
