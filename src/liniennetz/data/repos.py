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
    """The remote is reachable but has no such commit: it is neither in the mirror nor fetchable."""


def github_url(repo: str) -> str:
    return f"https://github.com/{repo}.git"


def checkout(repo_url: str, commit: str, cache_dir: Path) -> Path:
    """Work tree of repo_url at commit; a real git checkout, since Aider maps only tracked files.

    Raises CommitNotFound if the commit is not in the repo, and RuntimeError if git fails otherwise, e.g. for a
    commit missing from the mirror while the remote is out of reach.
    """
    tree = tree_path(repo_url, commit, cache_dir)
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


def tree_path(repo_url: str, commit: str, cache_dir: Path) -> Path:
    """Where checkout puts the work tree of repo_url at commit, whether it is there yet or not."""
    return cache_dir / "trees" / f"{_slug(repo_url)}@{commit[:12]}"


def show_file(repo_url: str, commit: str, path: str, cache_dir: Path) -> str | None:
    """Text of path at commit; None only if path is absent at commit or the file is not UTF-8.

    Raises CommitNotFound and RuntimeError like checkout, and RuntimeError for any other failure of git show, so a
    failure never looks like a file that is not there. git show's message cannot tell (Ruling 39): it says "does
    not exist in" also when a tree on the path is missing from the mirror. So git ls-tree decides: it must read
    the commit's trees and list no such path; it fails if it cannot read them, and lists the path if, say, its
    object is corrupt.
    """
    mirror = _mirror_with(repo_url, commit, cache_dir)
    result = _run_git("--git-dir", mirror, "show", f"{commit}:{path}")
    if result.returncode != 0:
        listed = _run_git("--git-dir", mirror, "ls-tree", commit, "--", path)
        if listed.returncode == 0 and not listed.stdout.strip():
            return None
        found = _stderr(listed) or listed.stdout.decode(errors="replace").strip()
        raise RuntimeError(f"git show {commit}:{path} in {mirror} fehlgeschlagen: {_stderr(result)}; "
                           f"git ls-tree (Exit-Code {listed.returncode}): {found}")
    try:
        return result.stdout.decode("utf-8")
    except UnicodeDecodeError:
        return None


def commit_time(repo_url: str, commit: str, cache_dir: Path) -> int:
    """Committer time of commit as Unix time. Raises CommitNotFound and RuntimeError like checkout."""
    mirror = _mirror_with(repo_url, commit, cache_dir)
    return int(_git("--git-dir", mirror, "show", "-s", "--format=%ct", commit))


def _slug(repo_url: str) -> str:
    """owner__name from the last two parts of the URL or path, e.g. https://github.com/owner/name.git."""
    parts = repo_url.rstrip("/").removesuffix(".git").replace(":", "/").split("/")
    return f"{parts[-2]}__{parts[-1]}"


def _mirror_with(repo_url: str, commit: str, cache_dir: Path) -> Path:
    """Bare mirror of repo_url that holds commit; a commit missing from it is fetched (_fetch)."""
    mirror = cache_dir / "mirrors" / f"{_slug(repo_url)}.git"
    with _locked(cache_dir, mirror.name):
        if not mirror.exists():
            _clone_bare(repo_url, mirror)
        if not _has_commit(mirror, commit):
            _fetch(repo_url, mirror, commit)
    return mirror


def _fetch(repo_url: str, mirror: Path, commit: str) -> None:
    """Fetches commit into mirror and pins it, or raises.

    A fetch that exits non-zero fails even if the commit object arrived (Ruling 39): cut off mid-transfer, git keeps
    the commit without its trees. Such a commit is never pinned, and its loose object goes again, so that the next
    call fetches anew instead of taking it for the commit; a packed one cannot go, and the error names the repair
    (Ruling 50). Without the commit, git ls-remote probes the remote:
    CommitNotFound if it answers, RuntimeError if it is out of reach too (network, rights), since then nothing is
    known about the commit.
    """
    fetch = _run_git("--git-dir", mirror, "fetch", "origin", commit)
    arrived = _has_commit(mirror, commit)
    if fetch.returncode == 0 and arrived:
        # Outside all branches and tags: pin it, or gc may prune it.
        _git("--git-dir", mirror, "update-ref", f"refs/liniennetz/{commit}", commit)
        return
    if arrived:
        (mirror / "objects" / commit[:2] / commit[2:]).unlink(missing_ok=True)
        state = ("der Commit kam vielleicht unvollständig an und liegt unvollständig gepackt im Spiegel: den Spiegel "
                 f"löschen (`rm -rf {mirror}`), ein neuer Start klont ihn neu" if _has_commit(mirror, commit)
                 else "der unvollständige Commit ist verworfen, ein neuer Start holt ihn neu")
        raise RuntimeError(f"git fetch origin {commit} in {mirror} fehlgeschlagen (Exit-Code {fetch.returncode}); "
                           f"{state}: {_stderr(fetch)}")
    probe = _run_git("--git-dir", mirror, "ls-remote", "origin", "HEAD")
    if probe.returncode != 0:
        raise RuntimeError(f"Remote {repo_url} nicht erreichbar, Commit {commit} fehlt im Spiegel: "
                           f"git fetch: {_stderr(fetch)}; git ls-remote: {_stderr(probe)}")
    raise CommitNotFound(f"Commit {commit} nicht in {repo_url} gefunden, auch nicht per git fetch: {_stderr(fetch)}")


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
    # LC_ALL=C: git's messages in the errors raised here are in English, whatever the user's locale.
    # GIT_HTTP_LOW_SPEED_*: give up a transfer that stays below 1000 bytes/s for 60 s, instead of holding the lock of
    # the mirror forever while select or graphs run unattended.
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C", "GIT_HTTP_LOW_SPEED_LIMIT": "1000",
           "GIT_HTTP_LOW_SPEED_TIME": "60"}
    return subprocess.run(["git", *map(str, args)], capture_output=True, env=env)


def _git(*args: str | Path) -> str:
    result = _run_git(*args)
    if result.returncode != 0:
        raise RuntimeError(f"git {' '.join(map(str, args))} fehlgeschlagen: {_stderr(result)}")
    return result.stdout.decode()


def _stderr(result: subprocess.CompletedProcess[bytes]) -> str:
    return result.stderr.decode(errors="replace").strip()
