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

# Beyond the plan's tests: what the summaries see and may answer, the station choice in batches
# with candidates, the second try and what the answer list keeps, and the counts in the stats.

from liniennetz.config import SUMMARY_MAX_TOKENS
from liniennetz.maps.llm_map import select_stations, summarize_files

FILES = ("shop/api.py", "shop/billing.py", "shop/pricing.py", "shop/repo.py", "shop/service.py")

class MaxTokens(FakeLLM):
    """FakeLLM that also records max_tokens."""

    def __init__(self, replies):
        super().__init__(replies)
        self.max_tokens = []

    def chat(self, messages, tools=None, max_tokens=1024):
        self.max_tokens.append(max_tokens)
        return super().chat(messages, tools, max_tokens)

def per_line(text):
    return 1000 * len(text.split("\n"))

def test_summarize_files_cuts_each_file_and_keeps_answers_short():
    llm = MaxTokens([LLMReply(f"  Rolle {i}.\n", (), 1, 1) for i in range(5)])
    assert summarize_files(FIX, build_graph(FIX), llm, per_line) == {path: f"Rolle {i}." for i, path in enumerate(FILES)}
    assert llm.max_tokens == [SUMMARY_MAX_TOKENS] * 5 and all(call["tools"] is None for call in llm.calls)
    [billing] = llm.calls[1]["messages"]
    # 6,000 tokens are the first six lines of billing.py, up to the def line of render_pdf
    assert billing["role"] == "user" and "shop/billing.py" in billing["content"] and "zwei Sätzen" in billing["content"]
    assert "def render_pdf(items):" in billing["content"] and "lines = build_lines(items)" not in billing["content"]

def test_select_stations_takes_candidates_per_batch_then_picks_among_them():
    llm = MaxTokens([
        LLMReply('["shop/billing.py::render_pdf", "shop/api.py::create_order", "shop/billing.py::build_lines"]', (), 1, 1),
        LLMReply('["shop/pricing.py::compute_total"]', (), 1, 1),
        LLMReply("Keine Liste.", (), 1, 1),
        LLMReply('["shop/service.py::OrderService.place"]', (), 1, 1),
        LLMReply('["shop/pricing.py::compute_total", "shop/service.py::OrderService.place", '
                 '"shop/api.py::create_order"]', (), 1, 1)])
    summaries = dict.fromkeys(FILES, "S.")
    chosen = select_stations(summaries, build_graph(FIX), 2, llm, words, batch_tokens=8)
    assert chosen == ["shop/pricing.py::compute_total", "shop/service.py::OrderService.place"]
    prompts = [call["messages"][0]["content"] for call in llm.calls]
    # Entries of 3, 4, 4, 3 and 3 words give the batches api + billing (7), pricing + repo (7) and service (3);
    # of 17 words in all, they ask for ceil(2 * 2 * 7 / 17) = 2, 2 and ceil(2 * 2 * 3 / 17) = 1 candidates.
    assert "shop/api.py:" in prompts[0] and "shop/billing.py:" in prompts[0] and "shop/pricing.py" not in prompts[0]
    assert "shop/pricing.py:" in prompts[1] and "shop/repo.py:" in prompts[1] and "shop/service.py" not in prompts[1]
    assert "shop/service.py:" in prompts[2] and "shop/repo.py" not in prompts[2]
    assert [p.count("Wähle die 2 ") for p in prompts] == [1, 1, 0, 0, 1] and prompts[2].count("Wähle die 1 ") == 1
    assert prompts[3] == prompts[2] and llm.calls[3]["messages"][1] == {"role": "assistant", "content": "Keine Liste."}
    assert "JSON-Liste" in llm.calls[3]["messages"][2]["content"]
    final = prompts[4]  # the candidates and no other id
    assert all(nid in final for nid in ("shop/billing.py::render_pdf", "shop/api.py::create_order",
                                        "shop/pricing.py::compute_total", "shop/service.py::OrderService.place"))
    assert not any(name in final for name in ("build_lines", "apply_discount", "save_order", "shop/repo.py"))
    assert llm.max_tokens[0] == llm.max_tokens[1] > llm.max_tokens[2] == llm.max_tokens[3]

def test_select_stations_gives_up_after_one_more_try():
    llm = FakeLLM([LLMReply("Die Liste folgt.", (), 1, 1), LLMReply('["shop/repo.py::save_order"', (), 1, 1)])
    assert select_stations({"shop/repo.py": "Speichert."}, build_graph(FIX), 30, llm, words) == []
    assert len(llm.calls) == 2

def test_an_answer_cut_off_at_the_token_limit_keeps_its_complete_ids():
    # On the RIG, Qwen4 named two to three times the ids asked for, most important first, and ran into max_tokens;
    # the open list was thrown away, also after the second try (K3 build, 2026-12-14).
    cut = LLMReply('[\n  "shop/repo.py::save_order",\n  "shop/pricing.py::compute_total",\n  "shop/pricing.py::apply_d',
                   (), 1, 1, finish_reason="length")
    summaries = {"shop/repo.py": "Speichert.", "shop/pricing.py": "Preise."}
    llm = FakeLLM([cut])
    assert select_stations(summaries, build_graph(FIX), 30, llm, words) == [
        "shop/repo.py::save_order", "shop/pricing.py::compute_total"]
    assert len(llm.calls) == 1
    # cut off without a complete id, or with objects instead of ids: the second try as before
    for first in ('["shop/repo.py::sa', '[{"id": "shop/repo.py::save_order", "reason": "Speich'):
        llm = FakeLLM([LLMReply(first, (), 1, 1, finish_reason="length"), LLMReply('["shop/repo.py::save_order"]', (), 1, 1)])
        assert select_stations(summaries, build_graph(FIX), 30, llm, words) == ["shop/repo.py::save_order"]
        assert len(llm.calls) == 2

def test_select_stations_keeps_offered_ids_once_and_at_most_k():
    answer = ('Gern:\n```json\n["shop/pricing.py::compute_total", 7, "tests/test_api.py::test_create_order", '
              '"shop/repo.py::save_order", "shop/pricing.py::compute_total", {"id": 1}, '
              '"shop/pricing.py::apply_discount", "shop/billing.py::build_lines"]\n```\n'
              'Oder kürzer: ["shop/billing.py::render_pdf"]')  # only the first list counts
    summaries = {"shop/pricing.py": "Preise.", "shop/billing.py": "Rechnungen.", "tests/test_api.py": "Tests."}
    llm = FakeLLM([LLMReply(answer, (), 1, 1)])
    assert select_stations(summaries, build_graph(FIX), 2, llm, words) == [
        "shop/pricing.py::compute_total", "shop/pricing.py::apply_discount"]
    [prompt] = [call["messages"][0]["content"] for call in llm.calls]
    assert "tests/test_api.py" not in prompt and "Wähle die 2 " in prompt

def test_select_stations_without_offered_files_asks_nothing():
    llm = FakeLLM([])
    assert select_stations({"tests/test_api.py": "Tests.", "gone.py": "Weg."}, build_graph(FIX), 30, llm, words) == []
    assert llm.calls == []

def test_select_stations_leaves_room_for_k_long_ids():
    llm = MaxTokens([LLMReply("[]", (), 1, 1)] * 2)
    for k in (30, 200):
        assert select_stations({"shop/repo.py": "S."}, build_graph(FIX), k, llm, words) == []
    assert llm.max_tokens[0] >= 30 * 30 and llm.max_tokens[1] >= 200 * 30

def test_llm_scores_counts_every_call_and_the_summaries():
    llm = FakeLLM([LLMReply("kaputt", (), 30, 3), LLMReply('["shop/repo.py::save_order"]', (), 40, 4)])
    scores, stats = llm_scores(FIX, build_graph(FIX), llm, words, summaries={"shop/repo.py": "S.", "gone.py": "Weg."})
    assert scores == {"shop/repo.py::save_order": 1.0}
    assert (stats.files, stats.prompt_tokens, stats.completion_tokens) == (2, 70, 7) and stats.seconds >= 0
