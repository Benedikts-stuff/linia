"""Every command line of the runbook parses with the real parsers (fix-E2 ledger line, final review triage).

A step of docs/runbook-phase0.md with an option that does not exist, or a choice that is not one, fails here instead
of on the RIG. Taken are the `liniennetz …`, `python -m liniennetz.rig.checks …` and `python -m liniennetz.rig.ready …`
commands that start a line of a shell block or an inline code span; placeholders such as <Aufgabe> become a dummy.
"""

import argparse
import re
import shlex
from pathlib import Path

import pytest

from liniennetz import cli
from liniennetz.rig import checks, ready

RUNBOOK = Path(__file__).resolve().parent.parent / "docs" / "runbook-phase0.md"
PLACEHOLDERS = {"<Aufgabe>": "o__shop-1", "<pandas-Aufgabe>": "pandas-dev__pandas-1", "<N>": "3"}
_COMMAND = re.compile(r"^(?:uv run )?(liniennetz|python -m liniennetz\.rig\.(?:checks|ready))(?= )")
_SHELL_END = re.compile(r"^(?:\|\|?|&&?|;|\d*[<>](?![\w-]+>$).*)$")  # pipes, lists, redirects; not <Aufgabe>


def runbook_commands(text: str) -> list[str]:
    """The command lines of text: from the lines of its shell blocks (```bash or ```) and its inline code spans."""
    found, inline, block = [], [], None
    for line in text.splitlines():
        if line.lstrip().startswith("```"):
            block = None if block is not None else line.strip().removeprefix("```")
            continue
        if block is None:
            inline.append(line)
        elif block in ("", "bash"):
            found.append(line)
    shell = "\n".join(found).replace("\\\n", " ")
    found_spans = re.findall(r"``(.+?)``|`([^`]+)`", "\n".join(inline), re.DOTALL)  # ``…`` may hold a backtick
    spans = [" ".join((double or single).split()) for double, single in found_spans]  # a span may wrap
    return [command for part in [*shell.splitlines(), *spans] if (command := _command_of(part.strip()))]


def _command_of(code: str) -> str | None:
    """code from the command word on, without a trailing comment or what follows a pipe or redirect; None if code
    starts with no runbook command."""
    if not (match := _COMMAND.match(code)):
        return None
    while (nested := re.sub(r"\$\([^()]*\)", "X", code)) != code:  # $(…) is one word to the parser
        code = nested
    lexer = shlex.shlex(code[match.start(1):], posix=True, punctuation_chars=";&|")
    lexer.whitespace_split, lexer.commenters = True, "#"
    words = []
    for word in lexer:
        if _SHELL_END.match(word):
            break
        words.append(word)
    return shlex.join(words)


def parser_and_argv(command: str) -> tuple[argparse.ArgumentParser, list[str]]:
    """The parser of the command and its arguments, placeholders replaced; a placeholder without a dummy fails."""
    words = shlex.split(command)
    for i, word in enumerate(words):
        for placeholder, dummy in PLACEHOLDERS.items():
            word = word.replace(placeholder, dummy)
        assert "<" not in word and "…" not in word, f"Platzhalter ohne Ersatz in der Runbook-Zeile: {command}"
        words[i] = word
    if words[0] == "liniennetz":
        return cli._parser(), words[1:]
    module = words[2].rpartition(".")[2]
    return {"checks": checks._parser, "ready": ready._parser}[module](), words[3:]


def test_the_runbook_names_commands_of_each_parser():
    commands = runbook_commands(RUNBOOK.read_text(encoding="utf-8"))
    assert len(commands) >= 30
    assert {command.split()[0 if command.startswith("liniennetz") else 2] for command in commands} == {
        "liniennetz", "liniennetz.rig.checks", "liniennetz.rig.ready"}


@pytest.mark.parametrize("command", sorted(set(runbook_commands(RUNBOOK.read_text(encoding="utf-8")))))
def test_each_command_line_of_the_runbook_parses(command):
    parser, argv = parser_and_argv(command)
    try:
        parser.parse_args(argv)
    except SystemExit as stop:
        assert stop.code == 0, f"Die Runbook-Zeile parst nicht: {command}"  # 0: --help


@pytest.mark.parametrize("text, command", [
    ("```bash\nuv run liniennetz maps --kind K1   # erst K1\n```", "liniennetz maps --kind K1"),
    ("```bash\nuv run liniennetz freeze \\\n  --gguf a \\\n  --workers 1\n```", "liniennetz freeze --gguf a --workers 1"),
    ("```bash\nuv run python -m liniennetz.rig.checks prune-trees | sh\n```",
     "python -m liniennetz.rig.checks prune-trees"),
    ("dann `liniennetz labels --force` und", "liniennetz labels --force"),
    ("dann `uv run liniennetz maps\n    --kind K4s --force` und", "liniennetz maps --kind K4s --force"),
    ('```bash\nuv run liniennetz freeze --server-cmd "x ($(git rev-parse HEAD))"\n```',
     "liniennetz freeze --server-cmd 'x (X)'"),
    ("```bash\nuv run python -m liniennetz.rig.checks time-jedi <Aufgabe> > zeit.txt 2>&1\n```",
     "python -m liniennetz.rig.checks time-jedi '<Aufgabe>'"),
    ("```text\nuv run liniennetz gibt es nicht\n```", None),
    ("`liniennetz`-Befehl, `Karten K1: 3 gebaut`", None),
    ("``Straßennetz fehlt für t1; zuerst `liniennetz graphs`.``", None),
])
def test_the_command_lines_are_taken_from_shell_blocks_and_code_spans(text, command):
    assert runbook_commands(text) == ([command] if command else [])


def test_a_command_line_with_a_wrong_option_does_not_parse():
    parser, argv = parser_and_argv("liniennetz run --split test --conditon all")
    with pytest.raises(SystemExit) as stop:
        parser.parse_args(argv)
    assert stop.value.code == 2
