import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from liniennetz.data.repos import CommitNotFound, checkout, commit_time, github_url, show_file

def make_repo(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    def git(*args):
        subprocess.run(["git", "-C", str(src), *args], check=True, capture_output=True)
    git("init", "-q"); git("config", "user.email", "t@t"); git("config", "user.name", "t")
    (src / "a.py").write_text("x = 1\n"); git("add", "."); git("commit", "-qm", "one")
    first = subprocess.run(["git", "-C", str(src), "rev-parse", "HEAD"],
                           capture_output=True, text=True, check=True).stdout.strip()
    (src / "a.py").write_text("x = 2\n"); git("commit", "-qam", "two")
    return src.as_uri(), first

def test_checkout_is_a_git_tree_at_commit(tmp_path):
    url, first = make_repo(tmp_path)
    root = checkout(url, first, tmp_path / "cache")
    assert (root / "a.py").read_text() == "x = 1\n"
    assert (root / ".git").exists()

def test_checkout_is_idempotent(tmp_path):
    url, first = make_repo(tmp_path)
    assert checkout(url, first, tmp_path / "cache") == checkout(url, first, tmp_path / "cache")

def test_show_file_and_commit_time(tmp_path):
    url, first = make_repo(tmp_path)
    assert show_file(url, first, "a.py", tmp_path / "cache") == "x = 1\n"
    assert show_file(url, first, "missing.py", tmp_path / "cache") is None
    assert commit_time(url, first, tmp_path / "cache") > 0

# Beyond the plan's tests: github_url, the controller rulings, killed clones, non-UTF-8 files.

def test_github_url():
    assert github_url("facebookresearch/hydra") == "https://github.com/facebookresearch/hydra.git"

def git_in(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args],
                          capture_output=True, text=True, check=True).stdout.strip()

def test_checkout_rebuilds_tree_without_marker(tmp_path):
    url, first = make_repo(tmp_path)
    root = checkout(url, first, tmp_path / "cache")
    # As left behind by a run that was killed while checking out:
    (root / ".liniennetz-ok").unlink()
    (root / "a.py").write_text("half written\n")
    (root / "stray.py").write_text("x = 0\n")
    assert checkout(url, first, tmp_path / "cache") == root
    assert (root / "a.py").read_text() == "x = 1\n"
    assert not (root / "stray.py").exists()
    assert git_in(root, "rev-parse", "HEAD") == first
    assert git_in(root, "status", "--porcelain", "--untracked-files=no") == ""
    assert (root / ".liniennetz-ok").exists()

def test_commit_missing_from_mirror_is_fetched_and_pinned(tmp_path):
    url, first = make_repo(tmp_path)
    caches = [tmp_path / f"cache{i}" for i in range(3)]
    for cache in caches:
        assert show_file(url, first, "a.py", cache) == "x = 1\n"  # creates the mirror
    src = tmp_path / "src"
    (src / "a.py").write_text("x = 3\n")
    git_in(src, "commit", "-qam", "three")
    third = git_in(src, "rev-parse", "HEAD")
    assert show_file(url, third, "a.py", caches[0]) == "x = 3\n"
    assert commit_time(url, third, caches[1]) > 0
    assert (checkout(url, third, caches[2]) / "a.py").read_text() == "x = 3\n"
    for cache in caches:
        mirror = cache / "mirrors" / f"{tmp_path.name}__src.git"
        assert git_in(mirror, "rev-parse", f"refs/liniennetz/{third}") == third

def read_a(url, commit, cache):
    return show_file(url, commit, "a.py", cache)

def test_unknown_commit(tmp_path):
    # Ruling 19: show_file raises like checkout and commit_time; None only for an absent path or non-UTF-8 text.
    url, _ = make_repo(tmp_path)
    cache = tmp_path / "cache"
    unknown = "0123456789abcdef0123456789abcdef01234567"
    for call in (read_a, checkout, commit_time):
        with pytest.raises(CommitNotFound) as info:
            call(url, unknown, cache)
        assert url in str(info.value) and unknown in str(info.value)
    assert not list(cache.glob("trees/*"))

def test_unreachable_remote_is_no_missing_commit(tmp_path):
    # Ruling 19: a fetch that fails because the remote is out of reach (network, rights) says nothing about the
    # commit, so it must neither exclude a task nor shrink its gold set.
    url, first = make_repo(tmp_path)
    cache, src = tmp_path / "cache", tmp_path / "src"
    assert read_a(url, first, cache) == "x = 1\n"  # clones the mirror
    (src / "a.py").write_text("x = 3\n")
    git_in(src, "commit", "-qam", "three")
    third = git_in(src, "rev-parse", "HEAD")
    shutil.rmtree(src)  # the remote is gone, as without network
    for call in (read_a, checkout, commit_time):
        with pytest.raises(RuntimeError, match="nicht erreichbar") as info:
            call(url, third, cache)
        assert url in str(info.value) and third in str(info.value)
    assert read_a(url, first, cache) == "x = 1\n"  # what the mirror holds stays readable
    assert not list(cache.glob("trees/*"))

def test_show_file_raises_for_a_git_failure_other_than_an_absent_path(tmp_path):
    url, first = make_repo(tmp_path)
    cache = tmp_path / "cache"
    mirror = cache / "mirrors" / f"{tmp_path.name}__src.git"
    # A local clone keeps the objects loose (a clone over file:// packs them), so one blob can be spoilt.
    subprocess.run(["git", "clone", "-q", "--bare", str(tmp_path / "src"), str(mirror)], check=True,
                   capture_output=True)
    sha = git_in(mirror, "rev-parse", f"{first}:a.py")
    blob = mirror / "objects" / sha[:2] / sha[2:]
    blob.unlink()  # hard-linked to the object in src, which stays intact
    blob.write_bytes(b"kaputt")
    with pytest.raises(RuntimeError, match="is corrupt") as info:
        read_a(url, first, cache)
    assert f"{first}:a.py" in str(info.value)
    assert show_file(url, first, "missing.py", cache) is None  # the commit and its tree are fine

def test_show_file_raises_when_a_tree_of_the_commit_is_missing(tmp_path):
    # Ruling 39: git show says "does not exist in" also for a file whose tree is missing from the mirror, as after a
    # fetch cut off mid-transfer. git ls-tree decides: it cannot read the tree, so nothing is known about the path.
    url, first = make_repo(tmp_path)
    cache = tmp_path / "cache"
    mirror = cache / "mirrors" / f"{tmp_path.name}__src.git"
    subprocess.run(["git", "clone", "-q", "--bare", str(tmp_path / "src"), str(mirror)], check=True,
                   capture_output=True)  # loose objects, as in the test above
    tree = git_in(mirror, "rev-parse", f"{first}^{{tree}}")
    (mirror / "objects" / tree[:2] / tree[2:]).unlink()  # hard-linked to the object in src, which stays intact
    for path in ("a.py", "missing.py"):
        with pytest.raises(RuntimeError, match="not a tree object") as info:
            show_file(url, first, path, cache)
        assert f"{first}:{path}" in str(info.value) and "does not exist in" in str(info.value)

def test_a_fetch_that_fails_after_the_commit_arrived_is_not_pinned(tmp_path, monkeypatch):
    # Ruling 39: a fetch cut off mid-transfer keeps the commit object without its trees. Such a fetch fails, its commit
    # is never pinned, and the next call fetches it anew instead of taking the half for the commit.
    url, first = make_repo(tmp_path)
    cache, src = tmp_path / "cache", tmp_path / "src"
    mirror = cache / "mirrors" / f"{tmp_path.name}__src.git"
    assert read_a(url, first, cache) == "x = 1\n"  # clones the mirror
    (src / "a.py").write_text("x = 3\n")
    git_in(src, "commit", "-qam", "three")
    third = git_in(src, "rev-parse", "HEAD")
    run = subprocess.run

    def fetch_cut_off_after_the_commit(cmd, **kwargs):
        if "fetch" not in cmd:
            return run(cmd, **kwargs)
        body = run(["git", "-C", str(src), "cat-file", "commit", third], capture_output=True, check=True).stdout
        run(["git", "--git-dir", str(mirror), "hash-object", "-w", "-t", "commit", "--stdin"], input=body,
            capture_output=True, check=True)  # the commit arrived, its tree and blob did not
        return subprocess.CompletedProcess(cmd, 128, b"", b"fatal: early EOF\nfatal: unpack-objects failed\n")

    with monkeypatch.context() as m:
        m.setattr(subprocess, "run", fetch_cut_off_after_the_commit)
        for call in (read_a, checkout, commit_time):
            with pytest.raises(RuntimeError, match="early EOF") as info:
                call(url, third, cache)
            assert third in str(info.value) and "der unvollständige Commit ist verworfen, ein neuer Start holt ihn " \
                                                "neu" in str(info.value)
    assert git_in(mirror, "for-each-ref", "refs/liniennetz") == ""
    assert read_a(url, third, cache) == "x = 3\n"  # fetched anew and pinned
    assert git_in(mirror, "rev-parse", f"refs/liniennetz/{third}") == third
    assert not list(cache.glob("trees/*"))

def test_killed_mirror_clone_is_redone(tmp_path, monkeypatch):
    url, first = make_repo(tmp_path)
    cache = tmp_path / "cache"
    run = subprocess.run

    class Killed(Exception):
        pass

    def clone_killed_after_init(cmd, **kwargs):
        if cmd[1:3] == ["clone", "--bare"]:
            run(["git", "init", "-q", "--bare", cmd[-1]], check=True, capture_output=True)
            raise Killed
        return run(cmd, **kwargs)

    with monkeypatch.context() as m:
        m.setattr(subprocess, "run", clone_killed_after_init)
        with pytest.raises(Killed):
            checkout(url, first, cache)
    assert (checkout(url, first, cache) / "a.py").read_text() == "x = 1\n"
    assert [p.name for p in (cache / "mirrors").iterdir()] == [f"{tmp_path.name}__src.git"]

def test_parallel_calls_clone_fetch_and_build_once(tmp_path, monkeypatch):
    url, first = make_repo(tmp_path)
    src, cache = tmp_path / "src", tmp_path / "cache"
    second = git_in(src, "rev-parse", "HEAD")
    commands = []
    run = subprocess.run
    def recording_run(cmd, **kwargs):
        commands.append(" ".join(map(str, cmd)))
        return run(cmd, **kwargs)
    monkeypatch.setattr(subprocess, "run", recording_run)
    def count(part):
        return sum(part in command for command in commands)

    commits = [first, second] * 8
    with ThreadPoolExecutor(len(commits)) as pool:
        roots = list(pool.map(lambda commit: checkout(url, commit, cache), commits))
    assert len(set(roots)) == 2
    assert [git_in(root, "rev-parse", "HEAD") for root in roots] == commits
    assert (count("git clone --bare "), count("git clone --shared ")) == (1, 2)

    (src / "a.py").write_text("x = 3\n")
    git_in(src, "commit", "-qam", "three")
    third = git_in(src, "rev-parse", "HEAD")
    with ThreadPoolExecutor(16) as pool:
        texts = list(pool.map(lambda _: show_file(url, third, "a.py", cache), range(16)))
    assert texts == ["x = 3\n"] * 16
    assert count(" fetch origin ") == 1

def test_show_file_is_none_for_file_that_is_not_utf8(tmp_path):
    url, _ = make_repo(tmp_path)
    src = tmp_path / "src"
    (src / "latin.py").write_bytes("s = 'Grüße'\n".encode("latin-1"))
    git_in(src, "add", "latin.py")
    git_in(src, "commit", "-qm", "latin-1")
    assert show_file(url, git_in(src, "rev-parse", "HEAD"), "latin.py", tmp_path / "cache") is None


def test_a_commit_that_stays_packed_after_a_failed_fetch_names_the_repair(tmp_path, monkeypatch):
    # Ruling 50: the loose commit object goes, so the next start fetches anew; a packed one cannot go, and the message
    # no longer claims it did but names the repair.
    url, first = make_repo(tmp_path)
    cache, src = tmp_path / "cache", tmp_path / "src"
    mirror = cache / "mirrors" / f"{tmp_path.name}__src.git"
    assert read_a(url, first, cache) == "x = 1\n"
    (src / "a.py").write_text("x = 3\n")
    git_in(src, "commit", "-qam", "three")
    third = git_in(src, "rev-parse", "HEAD")
    run = subprocess.run

    def fetch_cut_off_with_a_packed_commit(cmd, **kwargs):
        if "fetch" not in cmd:
            return run(cmd, **kwargs)
        body = run(["git", "-C", str(src), "cat-file", "commit", third], capture_output=True, check=True).stdout
        run(["git", "--git-dir", str(mirror), "hash-object", "-w", "-t", "commit", "--stdin"], input=body,
            capture_output=True, check=True)
        run(["git", "--git-dir", str(mirror), "pack-objects", "-q", str(mirror / "objects" / "pack" / "pack")],
            input=f"{third}\n".encode(), capture_output=True, check=True)
        (mirror / "objects" / third[:2] / third[2:]).unlink()
        return subprocess.CompletedProcess(cmd, 128, b"", b"fatal: early EOF\n")

    with monkeypatch.context() as m:
        m.setattr(subprocess, "run", fetch_cut_off_with_a_packed_commit)
        with pytest.raises(RuntimeError) as info:
            read_a(url, third, cache)
    assert "ist verworfen" not in str(info.value)
    assert f"liegt unvollständig gepackt im Spiegel: den Spiegel löschen (`rm -rf {mirror}`), ein neuer Start klont " \
           f"ihn neu" in str(info.value)


def test_git_gives_up_on_a_transfer_that_stalls(monkeypatch, tmp_path):
    # A stalled clone or fetch held the repo's lock forever in select and graphs, which fetch unattended for hours.
    seen = []

    def git(cmd, **kwargs):
        seen.append(kwargs["env"])
        if "clone" in cmd:
            Path(cmd[-1]).mkdir(parents=True)  # the bare clone, which _clone_bare renames
        return subprocess.CompletedProcess(cmd, 0, b"1\n", b"")

    monkeypatch.setattr(subprocess, "run", git)
    commit_time("https://example.invalid/o/r.git", "c" * 40, tmp_path / "cache")
    assert seen and all(env["GIT_HTTP_LOW_SPEED_LIMIT"] == "1000" and env["GIT_HTTP_LOW_SPEED_TIME"] == "60"
                        for env in seen)
