import sys
import types

from liniennetz import config
from liniennetz.data.tasks import Task, load_swe_gym, load_tasks_jsonl, save_tasks_jsonl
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

def test_task_lists_are_ascii_escaped_with_lf_line_ends(tmp_path):
    # quality-12: SHA256SUMS and the freeze hash the split files; SWE-Gym issues hold non-ASCII text and CR/LF.
    path = tmp_path / "t.jsonl"
    save_tasks_jsonl([Task("i", "o/r", "c", "Ä\r\nb", "")], path)
    assert path.read_bytes() == (b'{"instance_id": "i", "repo": "o/r", "base_commit": "c", '
                                 b'"problem_statement": "\\u00c4\\r\\nb", "patch": ""}\n')

def test_truncate_to_tokens_keeps_whole_lines():
    assert truncate_to_tokens("a b\nc d\ne f", 4, words) == "a b\nc d"

def test_load_swe_gym_maps_dataset_rows(monkeypatch):
    # Ruling 26: always the pinned revision, so that the RIG rebuilds the same split lists.
    calls = []
    def load_dataset(name, split, revision=None):
        calls.append((name, split, revision))
        return [{"instance_id": "o__r-1", "repo": "o/r", "base_commit": "abc123", "problem_statement": "Issue",
                 "patch": "diff --git a/x b/x", "test_patch": "diff --git a/t b/t", "hints_text": ""}]
    monkeypatch.setitem(sys.modules, "datasets", types.SimpleNamespace(load_dataset=load_dataset))
    assert load_swe_gym() == [Task("o__r-1", "o/r", "abc123", "Issue", "diff --git a/x b/x")]
    assert calls == [("SWE-Gym/SWE-Gym", "train", "bb94ed9e39bbeb96a7fcbfb533b80f25a7fd59cb")]

def test_truncate_to_tokens_returns_fitting_text_unchanged():
    assert truncate_to_tokens("a\n\nb\n", 5, words) == "a\n\nb\n"

def test_truncate_to_tokens_returns_empty_when_first_line_is_over_budget():
    assert truncate_to_tokens("a b c\nd", 2, words) == ""

def test_truncate_to_tokens_counts_few_prefixes():
    # In production count() is an HTTP request to llama-server's /tokenize.
    calls = []
    def counting_words(text: str) -> int:
        calls.append(text)
        return words(text)
    assert truncate_to_tokens("w\n" * 1000, 500, counting_words) == "\n".join(["w"] * 500)
    assert len(calls) <= 20

def test_truncate_to_tokens_returns_unchanged_prefix():
    assert truncate_to_tokens("a\r\nb\x0cc\nd e f", 3, words) == "a\r\nb\x0cc"
