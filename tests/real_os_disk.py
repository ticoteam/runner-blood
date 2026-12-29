"""A runner whose disk is small, nearly full and full, on a loop-mounted filesystem.

    python3 tests/real_os_disk.py RUNNER [TICO_SOURCE]"""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import time

from real_os import RUNNER_TOKEN, call, eventually, root_call, suite

DAY = 86400
GIT = dict(PATH="/usr/bin:/bin", HOME="/dev/null", LC_ALL="C", GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_NOSYSTEM="1",
           GIT_TERMINAL_PROMPT="0", GIT_AUTHOR_NAME="Fixture", GIT_COMMITTER_NAME="Fixture",
           GIT_AUTHOR_EMAIL="fixture@example.invalid", GIT_COMMITTER_EMAIL="fixture@example.invalid")


def git(where, *words, check=True):
    return call("/usr/bin/git", "-C", where, *words, check=check, env=GIT).stdout.strip()


def commit(where, name, size=0, message=None):
    (where / name).write_bytes(os.urandom(size) if size else f"{name}\n".encode())
    git(where, "add", name)
    git(where, "commit", "--quiet", "-m", message or f"Add {name}")
    return git(where, "rev-parse", "HEAD")


class Volume:
    def __init__(self, path):
        self.path, self.filler = path, path / "filler"

    def free(self):
        info = os.statvfs(self.path)
        return info.f_bavail * info.f_frsize

    def fill(self, leave=0):
        """Takes the room with a file of its own. With nothing left, not one more block can be written."""
        with self.filler.open("ab", buffering=0) as file:
            if self.free() > leave:
                try:
                    os.posix_fallocate(file.fileno(), file.tell(), max(1, self.free() - leave))
                except OSError:
                    pass
            while not leave:
                try:
                    file.write(b"x" * 4096)
                except OSError:
                    break
        assert leave or self.free() < 4096, self.free()

    def drain(self):
        self.filler.unlink(missing_ok=True)


@contextmanager
def volume(prefix, megabytes):
    """A real ext4 filesystem of this size."""
    path = Path(tempfile.mkdtemp(prefix=prefix, dir="/tmp")).resolve()
    image = Path(tempfile.mkdtemp(prefix="real-os-image-")) / "image"
    with image.open("wb") as file:
        file.truncate(megabytes << 20)
    call("/usr/sbin/mkfs.ext4", "-q", "-m", "0", image)
    root_call("mount", "-o", "loop", image, path)
    try:
        root_call("chown", f"{os.getuid()}:{os.getgid()}", path)
        path.chmod(0o700)
        root_call("rmdir", path / "lost+found")
        yield Volume(path)
    finally:
        root_call("umount", "-l", path, check=False)
        path.rmdir()
        image.unlink()
        image.parent.rmdir()


def contents(folder):
    return {str(path.relative_to(folder)): path.read_bytes() if path.is_file() else None for path in sorted(folder.rglob("*"))}


def age(path, seconds):
    stamp = time.time() - seconds
    for item in [*path.rglob("*"), path]:
        os.utime(item, (stamp, stamp), follow_symlinks=False)


def precious(home):
    """What a person or a bot would miss: a sign-in, unsaved work and somebody's notes."""
    repository = home / "project"
    repository.mkdir(parents=True)
    git(repository, "init", "--quiet", "--initial-branch=main")
    commit(repository, "kept.txt")
    (repository / "kept.txt").write_text("not committed yet\n")
    (home / ".ssh").mkdir()
    (home / ".ssh/id_ed25519").write_text("synthetic\n")
    (home / "notes.txt").write_text("mine\n")
    age(home, 30 * DAY)
    return contents(home)


def databases(folder):
    for path in [*folder.rglob("*.sqlite"), *folder.rglob("*.db"), *folder.rglob("*.sqlite3")]:
        base = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        assert base.execute("pragma integrity_check").fetchall() == [("ok",)], path
        base.close()


def one_story(bench):
    """Every event reached the hub in order, and a repeated one says the same."""
    for attempt, rows in bench.events.items():
        seen = {}
        for row in rows:
            told = json.dumps([row["kind"], row["payload"]], sort_keys=True)
            assert seen.setdefault(row["seq"], told) == told, (attempt, row["seq"])
        assert sorted(seen) == list(range(min(seen), max(seen) + 1)), (attempt, sorted(seen))


def full(suite):
    """With no room at all a turn's result is not lost or told twice, and the runner recovers when there is room."""
    with volume("real-os-full-", 64) as disk:
        with suite.bench(registration=disk.path / "registration", work=disk.path / "work") as bench:
            before = precious(disk.path / "home")
            home = dict(HOME=str(disk.path / "home"))
            bench.script("say", "echo fine\n")
            bench.script("talk", "for n in $(seq 4000); do echo \"line $n of a long answer that has to go somewhere\"; done\n")
            bench.start(**home)
            assert bench.ran("say")["out"] == "fine\n"
            disk.fill()
            attempts = [bench.send("talk"), bench.send("say")]
            end = time.monotonic() + 90
            while len(bench.completions) < 3 and time.monotonic() < end and bench.process.poll() is None:
                time.sleep(.2)
            alive = bench.process.poll() is None
            told = {name: bench.completions.get(name, {}).get("outcome") for name in attempts}
            print(f"       on a full disk: {told}, the runner is {'running' if alive else bench.process.returncode}", flush=True)
            disk.drain()
            if not alive:
                bench.process = None
                bench.start(**home)
            bench.wait(lambda: not bench.turns, 60, "the runner to ask for work again")
            for name in attempts:
                bench.ended(name, 120)
            assert bench.ran("say")["code"] == 0
            bench.stop()
            one_story(bench)
            databases(bench.state)
            assert json.loads(bench.config.read_text())["token"] == RUNNER_TOKEN and bench.config.stat().st_mode & 0o777 == 0o600
            after = contents(disk.path / "home")
            assert {name: after.get(name) for name in before} == before, "something precious is gone"
            # Whether the runner itself stays up is printed above and not
            # judged: Blood's ends and needs its supervisor, Rust's stays.


def restarted(suite):
    """A runner that starts on a full disk says why it cannot work, or works, and keeps its registration."""
    with volume("real-os-start-", 64) as disk:
        with suite.bench(registration=disk.path / "registration", work=disk.path / "work") as bench:
            bench.script("say", "echo fine\n")
            bench.start()
            assert bench.ran("say")["out"] == "fine\n"
            bench.stop()
            saved = bench.config.read_bytes()
            disk.fill()
            bench.start()
            try:
                code = bench.process.wait(15)
                print(f"       ended with {code}: {bench.said()[-400:].strip()}", flush=True)
                assert code != 0 and bench.said().strip()
                bench.process = None
            except subprocess.TimeoutExpired:
                print("       it runs:", bench.said()[-400:].strip(), flush=True)
            assert bench.config.read_bytes() == saved
            disk.drain()
            if not bench.process:
                bench.start()
            assert bench.ran("say")["code"] == 0
            bench.stop()
            one_story(bench)
            databases(bench.state)


def makes_room(suite):
    """A runner that starts on a disk filled by old package caches frees them and takes work."""
    with volume("real-os-room-", 64) as disk:
        home = disk.path / "home"
        with suite.bench(registration=disk.path / "registration", work=disk.path / "work") as bench:
            before = precious(home)
            cache(home, ".cache/pip", 30, 8)
            bench.script("say", "echo fine\n")
            bench.start(HOME=str(home))
            assert bench.ran("say")["out"] == "fine\n"
            bench.stop()
            assert (home / ".cache/pip/blob").exists(), "the cache went before the disk was full"
            disk.fill()
            attempt = bench.send("say")
            bench.start(HOME=str(home))
            end = time.monotonic() + 60
            while attempt not in bench.completions and time.monotonic() < end and bench.process.poll() is None:
                time.sleep(.2)
            done = bench.completions.get(attempt, {}).get("outcome")
            print(f"       {done}: {bench.said()[-300:].strip()}", flush=True)
            suite.expect(done == "completed", "a runner that starts on a disk filled by old caches never frees them")
            if bench.process.poll() is not None:
                bench.process = None
            after = contents(home)
            assert {name: after.get(name) for name in before} == before, "something precious is gone"


def unreadable():
    """This user's processes whose open files it may not see."""
    found = []
    for path in Path("/proc").glob("[0-9]*"):
        try:
            if path.stat().st_uid == os.getuid():
                name = (path / "comm").read_text().strip()
                os.readlink(path / "cwd")
        except PermissionError:
            found.append(name)
        except OSError:
            pass
    return found


def cache(home, name, days, megabytes=1):
    (home / name).mkdir(parents=True)
    (home / name / "blob").write_bytes(os.urandom(megabytes << 20))
    age(home / name, days * DAY)


def low(suite):
    """On a nearly full disk only old package caches go, and everything a person would miss stays."""
    with volume("real-os-low-", 256) as disk:
        home = disk.path / "home"
        with suite.bench(registration=disk.path / "registration", work=disk.path / "work") as bench:
            before = precious(home)
            for name, days in ((".cache/pip", 30), (".npm/_cacache", 0), (".cache/google-chrome", 30), (".cache/mine", 30)):
                cache(home, name, days)
            disk.fill(leave=30 << 20)
            bench.start(HOME=str(home))
            bench.beat()
            pip = home / ".cache/pip"
            end = time.monotonic() + 60
            while (pip / "blob").exists() and time.monotonic() < end:
                time.sleep(.2)
            time.sleep(3)
            for path in bench.state.glob("disk-*.json"):
                print("      ", path.name, path.read_text()[:500], flush=True)
            print("       processes nobody may look into:", unreadable(), flush=True)
            suite.expect(not (pip / "blob").exists(), "a full disk's old package cache stays")
            for name in (".cache/google-chrome", ".cache/mine"):
                assert (home / name / "blob").exists(), f"{name} was removed"
            suite.expect((home / ".npm/_cacache/blob").exists(), "a cache that was filled a moment ago is removed too")
            after = contents(home)
            assert {name: after.get(name) for name in before} == before, "something precious is gone"
            assert disk.filler.exists()
            bench.stop()


def worktrees(suite):
    """A worktree that does not fit is refused whole, the others keep their unsaved work, and it fits later."""
    with volume("blood-runner-", 96) as disk:
        root = disk.path
        (root / ".synthetic").touch(mode=0o600)

        def ask(action, task):
            done = subprocess.run([suite.runner, "worktree", action, "fixture/project", task], cwd=root, env=GIT,
                                  capture_output=True, text=True, timeout=100)
            print(f"       {action} {task}: {done.returncode} {done.stdout.strip()[:200]} {done.stderr.strip()[:200]}", flush=True)
            return done.returncode

        assert ask("sync", "task-1") == 0
        base = root / "repos/fixture__project"
        # A checkout of this repository needs 12 MB.
        commit(base, "large.bin", 12 << 20)
        assert ask("add", "task-1") == 0
        lane = root / "tasks/task-1/fixture__project"
        assert (lane / "large.bin").stat().st_size == 12 << 20
        (lane / "unsaved.txt").write_text("keep me\n")
        before = contents(lane)
        disk.fill(leave=4 << 20)
        assert ask("add", "task-2") != 0
        disk.fill()
        assert ask("add", "task-3") != 0
        assert contents(lane) == before, "another checkout changed"
        assert git(lane, "--no-optional-locks", "status", "--porcelain") == "?? unsaved.txt"
        disk.drain()
        git(base, "fsck", "--connectivity-only", "--no-dangling")
        for task in ("task-2", "task-3"):
            assert ask("add", task) == 0, "it does not fit even now"
            assert (root / f"tasks/{task}/fixture__project/large.bin").stat().st_size == 12 << 20 or task == "task-3"
            git(base, "worktree", "remove", "--force", str(root / f"tasks/{task}/fixture__project"))
        assert contents(lane) == before


if __name__ == "__main__":
    this = suite()
    eventually(lambda: Path("/dev/loop-control").exists(), 5, "loop devices")
    # `full` does not run on Rust. That runner takes a turn while the disk is
    # full and then neither starts nor reports it, also not in the two minutes
    # after there is room. A real hub gives such a turn out again when its
    # lease ends and the hub here does not, so nothing is proved either way.
    this.run(*([restarted, makes_room, low] if this.rust else [full, restarted, makes_room, low, worktrees]))
