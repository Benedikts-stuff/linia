"""Aider's own repo-map ranking of a git work tree, the source of the K1 scores (Ruling 23).

aider_map.run_aider_ranking runs this file under aider's interpreter (aider-chat 0.86.2), so it imports only the
standard library and aider:

    <aider's python> -P aider_rank.py <repo_root>

It ranks as `aider --show-repo-map` does for a repo without chat files and messages: all tracked files, no chat
files, no mentioned files or identifiers. Aider's tags cache stays in memory, so nothing is written into the work
tree, and no model is called. It prints a JSON line with aider's version, then one per ranked definition, best first:
its path relative to the root, the 1-based line of its name, and its name.
"""

from __future__ import annotations

import contextlib
import json
import sys
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Any


def main(argv: list[str]) -> int:
    root = Path(argv[1]).resolve()
    out = sys.stdout
    with contextlib.redirect_stdout(sys.stderr):  # aider's messages and prints stay off the JSON lines
        version, ranked = _ranked_tags(root)
    print(json.dumps({"aider_version": version}), file=out)
    for definition in definitions(ranked):
        print(json.dumps(definition), file=out)
    return 0


def definitions(ranked: Iterable[tuple]) -> Iterator[dict[str, Any]]:
    """Path, 1-based line and name of each definition among aider's ranked tags, in their order.

    Aider's Tag counts lines from 0. The 1-tuples (path,) that follow for files without a definition are skipped.
    """
    for tag in ranked:
        if len(tag) > 1:
            yield {"path": tag.rel_fname, "line": tag.line + 1, "name": tag.name}


def _ranked_tags(root: Path) -> tuple[str, list[tuple]]:
    """Aider's version and RepoMap.get_ranked_tags with the inputs of --show-repo-map in the work tree at root.

    Exits with an error if root is not the top of a git work tree or aider finds no tracked file there.
    """
    from aider import __version__
    from aider.io import InputOutput
    from aider.repo import GitRepo
    from aider.repomap import RepoMap

    class InMemoryRepoMap(RepoMap):
        def load_tags_cache(self) -> None:
            self.TAGS_CACHE = {}  # instead of a disk cache in <root>/.aider.tags.cache.v4

    io = InputOutput(pretty=False, fancy_input=False)
    try:
        repo = GitRepo(io, [], str(root), aider_ignore_file=str(root / ".aiderignore"))  # aider's default ignore file
    except FileNotFoundError:  # GitRepo's answer when no git work tree holds root
        raise SystemExit(f"{root} liegt in keinem Git-Arbeitsbaum.") from None
    if Path(repo.root) != root:
        raise SystemExit(f"{root} ist nicht die Wurzel eines Git-Arbeitsbaums, sondern liegt in {repo.root}.")
    # As Coder.get_all_abs_files: the tracked files without those in .aiderignore.
    files = [repo.abs_root_path(path) for path in sorted(set(repo.get_tracked_files()))]
    if not files:  # aider would print no map; a checkout has files, so git failed, e.g. on a moved cache
        raise SystemExit(f"{root}: aider findet keine versionierten Dateien.")
    # aider itself passes {""}, the words of the empty message; no path part and in practice no tag name is "".
    ranked = InMemoryRepoMap(root=repo.root, io=io).get_ranked_tags(
        chat_fnames=set(), other_fnames=files, mentioned_fnames=set(), mentioned_idents=set())
    return __version__, ranked


if __name__ == "__main__":
    sys.exit(main(sys.argv))
