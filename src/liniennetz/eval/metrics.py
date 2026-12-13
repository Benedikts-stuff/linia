"""Acc@k on function and file level: a task counts only if all of its fix functions are among the first k."""

from __future__ import annotations


def acc_at_k(pred: list[str], gold: set[str], k: int) -> bool:
    """Whether every id of gold is among the first k of pred; ValueError for an empty gold."""
    if not gold:
        raise ValueError("Acc@k braucht mindestens eine Fix-Funktion, gold ist leer.")
    return set(gold).issubset(pred[:k])


def file_of(node_id: str) -> str:
    """File part of a node id, the text before ::."""
    return node_id.partition("::")[0]


def file_acc_at_k(pred: list[str], gold: set[str], k: int) -> bool:
    """acc_at_k on files: the files of pred, repeats removed in order, against the files of gold."""
    files = list(dict.fromkeys(file_of(p) for p in pred))
    return acc_at_k(files, {file_of(g) for g in gold}, k)
