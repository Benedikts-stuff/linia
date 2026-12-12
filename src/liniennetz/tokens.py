from __future__ import annotations

from collections.abc import Callable

TokenCounter = Callable[[str], int]


def truncate_to_tokens(text: str, max_tokens: int, count: TokenCounter) -> str:
    """Keep whole lines from the front while their "\\n"-join has at most max_tokens tokens.

    Binary search over the number of lines: as token counts grow with the text, this
    equals adding one line at a time, but calls count (an HTTP request to llama-server
    in production) only O(log n) times.
    """
    if count(text) <= max_tokens:
        return text
    lines = text.split("\n")
    fit, over = 0, len(lines)  # longest prefix known to fit, shortest known to exceed
    while over - fit > 1:
        mid = (fit + over) // 2
        if count("\n".join(lines[:mid])) <= max_tokens:
            fit = mid
        else:
            over = mid
    return "\n".join(lines[:fit])
