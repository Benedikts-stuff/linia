"""LLM-Karte K3: Qwen4 sums up each file, then picks the stations from the summaries."""

from __future__ import annotations

import json
import time
from collections import defaultdict
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from math import ceil
from pathlib import Path

from liniennetz.config import SELECTION_BATCH_TOKENS, SUMMARY_FILE_TOKENS, SUMMARY_MAX_TOKENS
from liniennetz.graph.model import CodeGraph
from liniennetz.harness.llm import LLMClient, LLMReply, tool_choice_kwargs
from liniennetz.maps.model import choose_k
from liniennetz.tokens import TokenCounter, truncate_to_tokens

# Room for one id in an answer list: long ids take about 30 tokens, plus quotes and a comma. The rest
# is for the brackets and perhaps a code fence or a short remark.
_ANSWER_TOKENS_PER_ID = 40
_ANSWER_TOKENS_REST = 100
_RETRY_HINT = ("Deine Antwort enthielt keine gültige JSON-Liste. Antworte nur mit der JSON-Liste der IDs, "
               'zum Beispiel ["paket/modul.py::funktion"].')

_Entry = tuple[str, str, list[str]]  # path, summary, ids of the non-test functions of the file


@dataclass(frozen=True)
class LLMMapStats:
    """Cost of a K3 build: wall time, tokens of all calls, and the number of file summaries."""

    seconds: float
    prompt_tokens: int
    completion_tokens: int
    files: int


def summary_paths(graph: CodeGraph) -> list[str]:
    """The files that summarize_files sums up: those with a non-test function, sorted."""
    return sorted({graph.nodes[nid].path for nid in graph.non_test_ids()})


def summarize_files(repo_root: Path, graph: CodeGraph, llm: LLMClient, count: TokenCounter,
                    done: Mapping[str, str] | None = None,
                    on_summary: Callable[[str, str], None] | None = None) -> dict[str, str]:
    """Role in at most two sentences of each file of summary_paths, by sorted path.

    The model sees the first SUMMARY_FILE_TOKENS tokens of the file and may answer SUMMARY_MAX_TOKENS tokens. A file
    in done keeps its summary from there without a call; on_summary(path, summary) follows each new one, so that it
    can be saved at once.
    """
    summaries = {}
    for path in summary_paths(graph):
        if done is not None and path in done:
            summaries[path] = done[path]
            continue
        source = (repo_root / path).read_text(encoding="utf-8", errors="replace")
        prompt = _summary_prompt(path, truncate_to_tokens(source, SUMMARY_FILE_TOKENS, count))
        reply = llm.chat([{"role": "user", "content": prompt}], max_tokens=SUMMARY_MAX_TOKENS)
        summaries[path] = (reply.content or "").strip()
        if on_summary is not None:
            on_summary(path, summaries[path])
    return summaries


def select_stations(summaries: dict[str, str], graph: CodeGraph, k: int, llm: LLMClient,
                    count: TokenCounter, batch_tokens: int = SELECTION_BATCH_TOKENS) -> list[str]:
    """Ids of up to k non-test functions that the model picks for finding the way along the data flow.

    The model sees an entry "path: summary" with the file's non-test ids for each file that has a summary
    and such functions in graph. If all entries fit in batch_tokens, one call asks for the k most important
    ids, most important first. Otherwise each batch of entries first gives ceil(2k * batch tokens / all
    tokens) candidates, and a last call picks k of them. An answer that the token limit cut off keeps the
    complete ids of its list; an answer without a valid JSON list or such ids gets one more try with a hint,
    then counts as empty. Ids that were not offered, and repeats, are dropped.
    """
    by_file = _non_test_ids_by_file(graph)
    entries = [(path, summaries[path], by_file[path]) for path in sorted(summaries) if path in by_file]
    sizes = [count(_entry_text(entry)) for entry in entries]
    total = sum(sizes)
    if total <= batch_tokens:
        return _pick(entries, k, llm)
    candidates: set[str] = set()
    for batch, size in _batches(entries, sizes, batch_tokens):
        candidates.update(_pick(batch, ceil(2 * k * size / total), llm))
    finalists = [(path, summary, [nid for nid in ids if nid in candidates]) for path, summary, ids in entries]
    return _pick([entry for entry in finalists if entry[2]], k, llm)


def llm_scores(repo_root: Path, graph: CodeGraph, llm: LLMClient, count: TokenCounter,
               summaries: dict[str, str] | None = None) -> tuple[dict[str, float], LLMMapStats]:
    """Score 1 - i/n of the i-th of the n stations of select_stations (from i = 0), and the build's cost.

    k is choose_k of the number of non-test functions. Without summaries, summarize_files makes them
    first. The stats sum the tokens of all calls of both steps; files is the number of summaries.
    """
    start = time.perf_counter()
    tally = _TokenTally(llm)
    if summaries is None:
        summaries = summarize_files(repo_root, graph, tally, count)
    stations = select_stations(summaries, graph, choose_k(len(graph.non_test_ids())), tally, count)
    scores = {nid: 1 - i / len(stations) for i, nid in enumerate(stations)}
    seconds = time.perf_counter() - start
    return scores, LLMMapStats(seconds, tally.prompt_tokens, tally.completion_tokens, len(summaries))


class _TokenTally:
    """LLMClient that passes each call on to llm and sums the tokens of the replies."""

    def __init__(self, llm: LLMClient) -> None:
        self._llm = llm
        self.prompt_tokens = self.completion_tokens = 0

    def chat(self, messages: list[dict], tools: list[dict] | None = None,
             max_tokens: int = 1024, tool_choice: str | None = None) -> LLMReply:
        reply = self._llm.chat(messages, tools=tools, max_tokens=max_tokens, **tool_choice_kwargs(tool_choice))
        self.prompt_tokens += reply.prompt_tokens
        self.completion_tokens += reply.completion_tokens
        return reply


def _summary_prompt(path: str, code: str) -> str:
    return (f"Datei {path} aus einem Python-Projekt:\n\n```python\n{code}\n```\n\n"
            "Beschreibe in höchstens zwei Sätzen, welche Rolle diese Datei im Projekt spielt. "
            "Antworte nur mit diesen Sätzen.")


def _non_test_ids_by_file(graph: CodeGraph) -> dict[str, list[str]]:
    by_file: dict[str, list[str]] = defaultdict(list)
    for nid in graph.non_test_ids():  # sorted
        by_file[graph.nodes[nid].path].append(nid)
    return dict(by_file)


def _entry_text(entry: _Entry) -> str:
    path, summary, ids = entry
    return "\n".join([f"{path}: {summary}".rstrip(), *(f"  {nid}" for nid in ids)])


def _batches(entries: list[_Entry], sizes: list[int], limit: int) -> list[tuple[list[_Entry], int]]:
    """Consecutive entries with at most limit tokens together, and their tokens; a larger entry goes alone."""
    batches: list[tuple[list[_Entry], int]] = []
    group: list[_Entry] = []
    group_size = 0
    for entry, size in zip(entries, sizes):
        if group and group_size + size > limit:
            batches.append((group, group_size))
            group, group_size = [], 0
        group.append(entry)
        group_size += size
    if group:
        batches.append((group, group_size))
    return batches


def _pick(entries: list[_Entry], n: int, llm: LLMClient) -> list[str]:
    """Up to n of the ids in entries, in the order the model gives them; no call without entries."""
    if not entries:
        return []
    offered = {nid for _, _, ids in entries for nid in ids}
    items = _ask_for_list(llm, _selection_prompt(entries, n), n * _ANSWER_TOKENS_PER_ID + _ANSWER_TOKENS_REST)
    return list(dict.fromkeys(item for item in items if isinstance(item, str) and item in offered))[:n]


def _selection_prompt(entries: list[_Entry], n: int) -> str:
    listing = "\n\n".join(map(_entry_text, entries))
    return ("Dateien eines Python-Projekts, je mit einer kurzen Zusammenfassung und den IDs ihrer "
            f"Funktionen:\n\n{listing}\n\n"
            f"Wähle die {n} Funktionen, die am meisten helfen, sich im Datenfluss des Projekts zu "
            "orientieren: Einstiege wie öffentliche API, CLI-Befehle oder Routen, zentrale Knoten und "
            "Endpunkte wie Speichern oder Ausgabe. Die wichtigste zuerst. Antworte nur mit einer JSON-Liste "
            "dieser IDs, genau so geschrieben wie oben, zum Beispiel "
            '["paket/modul.py::Klasse.methode", "paket/modul.py::funktion"].')


def _ask_for_list(llm: LLMClient, prompt: str, max_tokens: int) -> list:
    """The JSON list in the answer to prompt; after one more try with a hint, an empty list.

    An answer that max_tokens cut off keeps the complete ids of its list: Qwen4 often names more ids than asked for,
    most important first, and runs into the limit (K3 build on the RIG, 2026-12-14).
    """
    messages = [{"role": "user", "content": prompt}]
    reply = llm.chat(messages, max_tokens=max_tokens)
    if (items := _answer_list(reply)) is not None:
        return items
    messages += [{"role": "assistant", "content": reply.content or ""},
                 {"role": "user", "content": _RETRY_HINT}]
    return _answer_list(llm.chat(messages, max_tokens=max_tokens)) or []


def _answer_list(reply: LLMReply) -> list | None:
    if (items := _first_json_list(reply.content)) is not None:
        return items
    return (_cut_off_ids(reply.content) or None) if reply.finish_reason == "length" else None


def _cut_off_ids(text: str | None) -> list[str]:
    """The complete string items of the list that starts at the first "[" of text and is cut off."""
    start = (text or "").find("[")
    if start < 0:
        return []
    decoder, items, pos = json.JSONDecoder(), [], start + 1
    while True:
        pos = len(text) - len(text[pos:].lstrip(" \t\r\n,"))
        try:
            item, pos = decoder.raw_decode(text, pos)
        except json.JSONDecodeError:
            return [item for item in items if isinstance(item, str)]
        items.append(item)


def _first_json_list(text: str | None) -> list | None:
    """The JSON list that starts at the first "[" of text; None if there is none or it is not valid JSON."""
    start = (text or "").find("[")
    if start < 0:
        return None
    try:
        return json.JSONDecoder().raw_decode(text, start)[0]
    except json.JSONDecodeError:
        return None
