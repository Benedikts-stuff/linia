"""Bare mirrors of the task repos and detached work trees at their base commits.

Layout under cache_dir: mirrors/<owner>__<name>.git (one bare clone per repo),
trees/<owner>__<name>@<commit[:12]> (one checkout per commit) and locks/ (one flock
file per mirror and per tree, so threads and processes can check out in parallel).
"""

from __future__ import annotations

import fcntl
import os
import shutil
import subprocess
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

_MARKER = ".liniennetz-ok"


class CommitNotFound(LookupError):
    """The commit is neither in the mirror nor fetchable from the remote."""


def github_url(repo: str) -> str:
    return f"https://github.com/{repo}.git"


def checkout(repo_url: str, commit: str, cache_dir: Path) -> Path:
    """Work tree of repo_url at commit; a real git checkout, since Aider maps only tracked files.

    Raises CommitNotFound if the commit is not in the repo.
    """
    tree = cache_dir / "trees" / f"{_slug(repo_url)}@{commit[:12]}"
    marker = tree / _MARKER
    if marker.exists():
        return tree
    with _locked(cache_dir, tree.name):
        if marker.exists():  # built meanwhile by another thread or process
            return tree
        mirror = _mirror_with(repo_url, commit, cache_dir)
        if tree.exists():
            shutil.rmtree(tree)  # left over from an aborted run
        _git("clone", "--shared", "--no-checkout", mirror, tree)
        _git("-C", tree, "checkout", "--detach", commit)
        marker.touch()
    return tree


def show_file(repo_url: str, commit: str, path: str, cache_dir: Path) -> str | None:
    """Text of path at commit; None if the commit or the file is missing or the file is not UTF-8."""
    try:
        mirror = _mirror_with(repo_url, commit, cache_dir)
    except CommitNotFound:
        return None
    result = _run_git("--git-dir", mirror, "show", f"{commit}:{path}")
    if result.returncode != 0:
        return None
    try:
        return result.stdout.decode("utf-8")
    except UnicodeDecodeError:
        return None


def commit_time(repo_url: str, commit: str, cache_dir: Path) -> int:
    """Committer time of commit as Unix time. Raises CommitNotFound like checkout."""
    mirror = _mirror_with(repo_url, commit, cache_dir)
    return int(_git("--git-dir", mirror, "show", "-s", "--format=%ct", commit))


def _slug(repo_url: str) -> str:
    """owner__name from the last two parts of the URL or path, e.g. https://github.com/owner/name.git."""
    parts = repo_url.rstrip("/").removesuffix(".git").replace(":", "/").split("/")
    return f"{parts[-2]}__{parts[-1]}"


def _mirror_with(repo_url: str, commit: str, cache_dir: Path) -> Path:
    """Bare mirror of repo_url that holds commit; a commit missing from it is fetched once."""
    mirror = cache_dir / "mirrors" / f"{_slug(repo_url)}.git"
    with _locked(cache_dir, mirror.name):
        if not mirror.exists():
            _clone_bare(repo_url, mirror)
        if not _has_commit(mirror, commit):
            fetch = _run_git("--git-dir", mirror, "fetch", "origin", commit)
            if not _has_commit(mirror, commit):
                raise CommitNotFound(f"Commit {commit} nicht in {repo_url} gefunden, "
                                     f"auch nicht per git fetch: {_stderr(fetch)}")
            # Outside all branches and tags: pin it, or gc may prune it.
            _git("--git-dir", mirror, "update-ref", f"refs/liniennetz/{commit}", commit)
    return mirror


def _clone_bare(repo_url: str, mirror: Path) -> None:
    # Clone beside the target and rename, so a killed clone never leaves a half mirror.
    partial = mirror.with_name(mirror.name + ".partial")
    shutil.rmtree(partial, ignore_errors=True)
    _git("clone", "--bare", repo_url, partial)
    partial.rename(mirror)


def _has_commit(mirror: Path, commit: str) -> bool:
    return _run_git("--git-dir", mirror, "cat-file", "-e", f"{commit}^{{commit}}").returncode == 0


@contextmanager
def _locked(cache_dir: Path, name: str) -> Iterator[None]:
    """Exclusive flock on cache_dir/locks/<name>.lock.

    Each call opens the file anew, so the lock also excludes other threads of this process.
    """
    locks = cache_dir / "locks"
    locks.mkdir(parents=True, exist_ok=True)
    with (locks / f"{name}.lock").open("a") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        yield  # closing the file releases the lock


def _run_git(*args: str | Path) -> subprocess.CompletedProcess[bytes]:
    # GIT_TERMINAL_PROMPT=0: fail instead of waiting for a password (e.g. a repo that is gone).
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    return subprocess.run(["git", *map(str, args)], capture_output=True, env=env)


def _git(*args: str | Path) -> str:
    result = _run_git(*args)
    if result.returncode != 0:
        raise RuntimeError(f"git {' '.join(map(str, args))} fehlgeschlagen: {_stderr(result)}")
    return result.stdout.decode()


def _stderr(result: subprocess.CompletedProcess[bytes]) -> str:
    return result.stderr.decode(errors="replace").strip()
