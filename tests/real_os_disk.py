"""A runner whose disk is small, nearly full, full and taken by others, or needed by an install, on a loop-mounted filesystem.

    python3 tests/real_os_disk.py RUNNER [TICO_SOURCE]"""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import resource
import shutil
import signal
import sqlite3
import subprocess
import tempfile
import threading
import time

from real_os import LINUX, RUNNER_TOKEN, call, eventually, root_call, suite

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
    """With no room at all the runner stays, ends the turn it has, takes no other and goes on when there is room."""
    with volume("real-os-full-", 64) as disk:
        with suite.bench(registration=disk.path / "registration", work=disk.path / "work") as bench:
            before = precious(disk.path / "home")
            home = dict(HOME=str(disk.path / "home"))
            bench.script("say", "echo fine\n")
            bench.script("slow", "touch @/journal/slow-began\nsleep 12\necho fine\n")
            bench.script("talk", "for n in $(seq 4000); do echo \"line $n of a long answer that has to go somewhere\"; done\n")
            bench.start(**home)
            assert bench.ran("say")["out"] == "fine\n"
            running = bench.send("slow")
            # The hub hears of a start just before its provider is launched, and the launch itself needs room.
            bench.wait((bench.root / "journal/slow-began").exists, 60, "the turn to be at work")
            disk.fill()
            # It looks twice a second. A turn sent before that look is still taken.
            bench.wait(lambda: "the disk is full" in bench.said(), 30, "the runner to notice that there is no room")
            attempts = [bench.send("talk"), bench.send("say")]
            beats = len(bench.beats)
            end = time.monotonic() + 30
            while time.monotonic() < end and bench.process.poll() is None:
                time.sleep(.2)
            alive = bench.process.poll() is None
            told = bench.completions.get(running, {}).get("outcome")
            left = len(bench.turns)
            print(f"       on a full disk: the turn is {told}, {left} of 2 wait at the hub, {len(bench.beats) - beats} heartbeats, "
                  f"the runner is {'running' if alive else bench.process.returncode}", flush=True)
            suite.expect(alive, "the runner ends on a full disk")
            suite.expect(told == "completed", f"a turn that ran when the disk filled up is {told}")
            suite.expect(left == 2, "turns are taken that cannot be saved")
            suite.expect(len(bench.beats) > beats, "the hub hears nothing from a runner with a full disk")
            disk.drain()
            for name in attempts:
                bench.ended(name, 180)
            told = {name: bench.completions[name]["outcome"] for name in attempts}
            suite.expect(set(told.values()) == {"completed"}, f"turns sent while the disk was full end as {told}")
            assert bench.ran("say")["code"] == 0
            bench.stop()
            one_story(bench)
            databases(bench.state)
            assert json.loads(bench.config.read_text())["token"] == RUNNER_TOKEN and bench.config.stat().st_mode & 0o777 == 0o600
            after = contents(disk.path / "home")
            assert {name: after.get(name) for name in before} == before, "something precious is gone"


def taken(suite):
    """Something that takes every free block at once cannot end the runner or make a turn end twice."""
    with volume("real-os-taken-", 64) as disk:
        with suite.bench(registration=disk.path / "registration", work=disk.path / "work") as bench:
            bench.script("say", "echo fine\n")
            bench.script("slow", "sleep 12\necho fine\n")
            bench.script("files", "ulimit -Sn\n")
            soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
            resource.setrlimit(resource.RLIMIT_NOFILE, (256, hard))
            try:
                bench.start()
            finally:
                resource.setrlimit(resource.RLIMIT_NOFILE, (soft, hard))
            assert bench.ran("say")["out"] == "fine\n"
            before = bench.ran("files")["out"]
            running = bench.send("slow")
            bench.wait(lambda: running in bench.started, 60, "the turn to start")
            end = time.monotonic() + 45
            while time.monotonic() < end and bench.process.poll() is None:
                disk.fill()
                time.sleep(.02)
            suite.expect(bench.process.poll() is None, "the runner ends on a disk that something keeps full")
            waiting = bench.send("say")
            disk.drain()
            assert bench.ended(waiting, 120)["outcome"] == "completed"
            print(f"       the turn that ran is {bench.ended(running, 120)['outcome']}", flush=True)
            files = bench.ran("files")["out"]
            suite.expect(files == before, f"after its own restart the runner gives turns {files.strip()} open files, not {before.strip()}")
            bench.stop()
            one_story(bench)
            databases(bench.state)


def restarted(suite):
    """A runner that starts on a full disk waits, says why, and works once there is room."""
    with volume("real-os-start-", 64) as disk:
        with suite.bench(registration=disk.path / "registration", work=disk.path / "work") as bench:
            bench.script("say", "echo fine\n")
            bench.start()
            assert bench.ran("say")["out"] == "fine\n"
            bench.stop()
            saved = bench.config.read_bytes()
            # Not even the room that the runner keeps for itself is there.
            (bench.state / "reserve").unlink(missing_ok=True)
            disk.fill()
            waiting = bench.send("say")
            bench.start()
            try:
                code = bench.process.wait(15)
                print(f"       ended with {code}: {bench.said()[-400:].strip()}", flush=True)
                suite.expect(False, "a runner that starts on a full disk ends")
                bench.process = None
            except subprocess.TimeoutExpired:
                print("       it runs:", bench.said()[-400:].strip(), flush=True)
            assert bench.config.read_bytes() == saved
            disk.drain()
            if not bench.process:
                bench.start()
            assert bench.ended(waiting, 120)["outcome"] == "completed"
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


class Projects:
    """Repositories with a published history, whose address is on a computer that nothing here can reach."""

    def __init__(self, outside):
        self.source = outside / "published"
        self.source.mkdir()
        git(self.source, "init", "--quiet", "--initial-branch=main")
        (self.source / ".gitignore").write_text("node_modules/\nprivate.txt\n")
        (self.source / "package.json").write_text("{}\n")
        (self.source / "package-lock.json").write_text("{}\n")
        git(self.source, "add", ".")
        commit(self.source, "app.txt")

    def clone(self, place, *words):
        place.parent.mkdir(parents=True, exist_ok=True)
        call("/usr/bin/git", "clone", "--quiet", *words, self.source, place, env=GIT)
        git(place, "remote", "set-url", "origin", "https://example.invalid/acme/web.git")
        return place

    def built(self, place):
        """Beside its files it has a dependency folder, as `npm ci` leaves it."""
        self.clone(place)
        modules = place / "node_modules"
        (modules / "left").mkdir(parents=True)
        (modules / ".package-lock.json").write_text("{}\n")
        (modules / "left/index.js").write_bytes(b"x" * 200000)
        return place


def room(suite):
    """On the projects' own low disk goes what can be made again. The hub hears what went and why the rest stays."""
    with volume("real-os-room-", 256) as disk, tempfile.TemporaryDirectory(prefix="real-os-outside-") as outside:
        projects = Projects(Path(outside))
        with suite.bench(registration=disk.path / "registration", work=disk.path / "work") as bench:
            work, temps = bench.work, disk.path / "temps"
            goes, stays = [], []

            # What bots left behind that work on another computer now.
            gone = work / "bot-gone.data"
            goes.append(projects.clone(gone / "published"))
            goes.append(projects.clone(work / "emp-away.data/published"))
            stays.append(projects.clone(work / "bot-demo.data/published"))
            commit(projects.clone(gone / "ahead"), "only-here.txt")
            (projects.clone(gone / "untracked") / "new.txt").write_text("mine\n")
            (projects.clone(gone / "edited") / "app.txt").write_text("changed\n")
            (projects.clone(gone / "ignored") / "private.txt").write_text("mine\n")
            stashed = projects.built(gone / "stashed")
            (stashed / "app.txt").write_text("for later\n")
            git(stashed, "stash", "--quiet")
            goes.append(stashed / "node_modules")
            stays += [gone / name for name in ("ahead", "untracked", "edited", "ignored", "stashed/app.txt", "stashed/.git")]
            (gone / "notes.txt").write_text("mine\n")
            stays.append(gone / "notes.txt")
            # Work of a task that was set aside in Git, though its commit is on the origin too.
            for kind in ("wip", "recovery"):
                aside = projects.clone(gone / f"task-{kind}")
                git(aside, "update-ref", f"refs/tico/session-{kind}/task-1", "HEAD")
                stays.append(aside)
            # A bot's folder that was replaced, and one whose new clone is not whole yet.
            stays += [projects.clone(work / name) for name in ("bot-away.set-aside-1700000000", ".bot-away.part", "repos/.acme__app.part")]
            # One that borrows the objects of its neighbour keeps both.
            lent = work / "bot-lent.data"
            stays.append(projects.clone(lent / "lender"))
            call("/usr/bin/git", "clone", "--quiet", "--shared", lent / "lender", lent / "borrower", env=GIT)
            stays.append(lent / "borrower")
            # A link leads out of the folder.
            elsewhere = projects.clone(disk.path / "elsewhere")
            (gone / "link").symlink_to(elsewhere)
            stays += [elsewhere, gone / "link"]
            # A program still reads a file of this one.
            opened = projects.clone(work / "bot-open.data/published")
            stays.append(opened)

            # Tasks: the dependencies of a finished one go, and nothing else.
            listing = []

            def task(name, owner="bot:demo", **more):
                place = projects.built(work / "tasks" / name / "acme__web")
                listing.append(dict(id=f"link-{name}", path=f"tasks/{name}/acme__web", owner=owner, task_id=name,
                                    repository="acme/web", branch="main", state="ready", **more))
                return place

            done = task("done", task_closed=True)
            goes.append(done / "node_modules")
            stays.append(done / "app.txt")
            stays.append(task("open", task_status="todo") / "node_modules/left/index.js")
            stays.append(task("person", owner="chris", task_closed=True) / "node_modules/left/index.js")
            stays.append(task("stuck", task_closed=True, detail_json='{"cleanup_gave_up":true}') / "node_modules/left/index.js")
            unsaved = task("unsaved", task_closed=True)
            (unsaved / "new.txt").write_text("mine\n")
            ahead = task("ahead", task_closed=True)
            commit(ahead, "only-here.txt")
            stays += [unsaved / "node_modules/left/index.js", ahead / "node_modules/left/index.js"]
            stays.append(projects.built(work / "tasks/unlisted/acme__web") / "node_modules/left/index.js")

            # Worktrees of a bot's tasks that nobody used for days.
            main = projects.clone(work / "repos/acme__web")
            sessions = work / "sessions/bot-demo"
            sessions.mkdir(parents=True)
            for name in ("idle", "fresh", "changed", "saved-here", "other-branch", "used", "aside-wip", "aside-recovery"):
                branch = "tico-session/" + (name if name != "other-branch" else "another")
                git(main, "worktree", "add", "--quiet", "-b", branch, str(sessions / name), "origin/main")
            goes.append(sessions / "idle")
            # Work that was set aside for a task, with its worktree still here or not.
            for kind in ("wip", "recovery"):
                for name in (f"aside-{kind}", "gone"):
                    git(main, "update-ref", f"refs/tico/session-{kind}/{name}", "origin/main")
            aside = git(main, "for-each-ref", "refs/tico")
            assert len(aside.splitlines()) == 4, aside
            (sessions / "changed/new.txt").write_text("mine\n")
            commit(sessions / "saved-here", "only-here.txt")
            stays += [sessions / name for name in ("fresh", "changed/new.txt", "saved-here/only-here.txt", "other-branch", "used", "aside-wip", "aside-recovery")]

            # Temporary folders: only those of known tools, and only old ones.
            for name in ("pip-build-old", "pip-build-new", "notes-of-a-bot"):
                (temps / name).mkdir(parents=True)
                (temps / name / "blob").write_bytes(b"x" * 100000)
            goes.append(temps / "pip-build-old")
            stays += [temps / "pip-build-new/blob", temps / "notes-of-a-bot/blob"]

            # A tool's old folder that holds the runner's own program and a version on trial.
            own = temps / "pip-runner"
            own.mkdir()
            staged = own / "tico-runner.staged-1"
            staged.write_text("synthetic\n")
            shutil.copy(bench.runner, own / "tico-runner")
            bench.runner = own / "tico-runner"
            stays += [bench.runner, staged]

            for place in (work, elsewhere, temps):
                age(place, 3 * DAY)
            age(temps / "pip-build-new", 0)
            age(sessions / "fresh", 0)
            assert all(os.path.lexists(path) for path in goes + stays)
            before = {path: contents(path) for path in stays if path.is_dir() and not path.is_symlink() and path != stashed / ".git"}

            usual, answers = bench.answer, {"runners/me/worktrees": dict(worktrees=listing),
                                            "config": dict(readiness_disk_cleanup_details=True)}
            bench.answer = lambda path, body, token: (200, answers[path]) if path in answers else usual(path, body, token)
            # The room for running turns is there from an earlier run. A new one would hide that it was removed.
            bench.state.mkdir(mode=0o700, parents=True, exist_ok=True)
            reserve = bench.state / "reserve"
            reserve.write_bytes(bytes(16 << 20))
            age(reserve, 3 * DAY)
            kept = reserve.stat()
            disk.fill(leave=30 << 20)
            with (opened / "app.txt").open() as file:
                users = [subprocess.Popen(["/usr/bin/sleep", "600"], stdin=file, cwd="/"),
                         subprocess.Popen(["/usr/bin/sleep", "600"], cwd=sessions / "used")]
            bench.start(TMPDIR=str(temps))

            def told():
                return next((beat["readiness"]["disk_cleanup"] for beat in reversed(bench.beats)
                             if beat.get("readiness", {}).get("disk_cleanup", {}).get("blocked")), None)

            try:
                report = eventually(told, 120, "the hub to hear of the clean-up")
            finally:
                print("      ", bench.said()[-1500:], flush=True)
                alive = [user.poll() is None for user in users]
                for user in users:
                    user.kill()
                    user.wait()
            assert all(alive), "a program that used a file was stopped"
            print("      ", json.dumps(report), flush=True)
            for path in goes:
                suite.expect(not os.path.lexists(path), f"{path.relative_to(disk.path)} is still there")
            for path in stays:
                assert os.path.lexists(path), f"{path.relative_to(disk.path)} was removed"
            assert all(contents(path) == held for path, held in before.items()), "something that had to stay was changed"
            now = reserve.stat()
            assert (now.st_ino, now.st_mtime_ns, now.st_size) == (kept.st_ino, kept.st_mtime_ns, 16 << 20), "the room kept for running turns was touched"
            assert git(stashed, "stash", "list"), "a stash is gone"
            assert git(main, "for-each-ref", "refs/tico") == aside, "work that was set aside for a task is gone"
            assert not (work / "emp-away.data").exists() and disk.filler.exists()

            kinds = {row["kind"]: row["count"] for row in report["classes"]}
            assert kinds == dict(tmp=1, finished_task_cache=1, orphaned_bot_data=2, migrated_cache=1, idle_session_worktree=1), kinds
            blocked = {(row["kind"], row["cause"]) for row in report["blocked"]}
            assert blocked and all(cause for _, cause in blocked), report
            assert report["still_low"] and report["freed_bytes"] > 0 and report["free_after_bytes"] > report["free_before_bytes"]
            assert report["volumes"][0]["name"] == "workspace"
            words = json.dumps(report)
            for private in (str(disk.path), "bot-gone", "acme", "notes", "only-here"):
                assert private not in words, f"the hub was told {private}"
            bench.stop()


NPM = r"""#!/bin/sh
echo "$*" >> @/npm.log
version=$(cat @/latest)
[ "$1" = install ] || { echo "$version"; exit; }
while [ -e @/hold-npm ]; do sleep .05; done
[ ! -e @/warm ] || [ -f "${npm_config_cache:-@/disk/temps/npm-cache}/blob" ] || { echo "the cache went during the install" >&2; exit 1; }
mkdir -p "$3/node_modules/.bin"
printf '#!/bin/sh\n[ "$1" = --version ] && echo "codex-cli %s" && exit\nexit 1\n' "$version" > "$3/node_modules/.bin/codex"
chmod 755 "$3/node_modules/.bin/codex"
"""


def cleaner():
    """The runner's child that makes room, if it is at work."""
    for path in Path("/proc").glob("[0-9]*"):
        try:
            if (path / "cmdline").read_bytes().endswith(b"\0housekeeping\0room\0"):
                return int(path.name)
        except OSError:
            pass
    return None


def installs(suite):
    """An AI command is not installed while the disk is cleared, nor the other way round, and no copy of it is ever cleared."""
    with volume("real-os-installs-", 256) as disk:
        with suite.bench(registration=disk.path / "registration", work=disk.path / "work") as bench:
            # The tools are where a tool's leftovers would be, so only the runner's care keeps them.
            temps = disk.path / "temps"
            tools, old, npm_cache = temps / "pip-tools", temps / "pip-build-old", temps / "npm-cache"
            temps.mkdir()
            # The tasks of the agent, which has a folder of its own under real_apart.py.
            ((bench.work / "bot-demo").parent / "tasks").mkdir()
            npm = bench.root / "bin/npm"
            npm.write_text(NPM.replace("@/disk", str(disk.path)).replace("@", str(bench.root)))
            npm.chmod(0o755)
            latest, log, hold = (bench.root / name for name in ("latest", "npm.log", "hold-npm"))
            latest.write_text("99.0.0\n")
            # With a user for each bot, another one runs npm.
            log.touch()
            log.chmod(0o666)
            # An agent that worked here before has its user from the start, where each has one.
            bench.script("say", "echo fine\n")
            bench.start()
            assert bench.ran("say")["out"] == "fine\n"
            bench.stop()
            env = dict(TMPDIR=str(temps), TICO_TOOLS_DIR=str(tools), npm_config_cache=str(npm_cache))
            bench.setup = lambda: dict(runtime="codex", harness="codex", model="gpt-5.6")
            usual, actions, listed, stopped, pids = bench.answer, [], [True], threading.Event(), []

            def answer(path, body, token):
                if path == "runner-harness-actions":
                    return 200, dict(choices={}, actions=actions)
                if path.startswith("runner-harness-actions/"):
                    return 200, {}
                if path == "config":
                    return 200, dict(readiness_disk_cleanup_details=True)
                if path == "runners/me/worktrees":
                    return 200, dict(worktrees=[])
                if path == "runners/assignments" and not listed[0]:
                    return 503, {}
                return usual(path, body, token)

            def keep(path):
                # The cleaner is stopped in the middle, and only then may anything be installed.
                if path == "runners/me/worktrees" and not pids and cleaner():
                    pids.append(cleaner())
                    os.kill(pids[0], signal.SIGSTOP)
                    stopped.set()
                if path == "runner-harness-actions":
                    stopped.wait(90)

            def asked():
                return [line for line in log.read_text().splitlines() if line.startswith("install")] if log.exists() else []

            def release():
                program = tools / "bin/codex"
                return call(program, "--version", check=False).stdout.split()[-1:] == [latest.read_text().strip()] if program.exists() else False

            def state():
                return (bench.beats[-1].get("readiness", {}).get("harnesses") or {}).get("codex", {}).get("state") if bench.beats else None

            def leftovers(*folders):
                for folder in folders:
                    folder.mkdir(exist_ok=True)
                    (folder / "blob").write_bytes(b"x" * 100000)
                    age(folder, 3 * DAY)

            bench.answer, bench.hold = answer, keep
            leftovers(old)
            disk.fill(leave=30 << 20)
            bench.start(**env)
            try:
                bench.wait(stopped.is_set, 90, "the cleaner to begin")
                bench.wait(lambda: state() == "installing" or asked(), 90, "Codex to be due")
                bench.beat()
                assert not asked(), "an install began while the disk was cleared"
            finally:
                for pid in pids:
                    os.kill(pid, signal.SIGCONT)
            bench.wait(release, 90, "the install after the clean-up")
            assert not old.exists() and len(asked()) == 1, asked()
            bench.stop()

            # Now the install is first. Without a list of its bots a runner waits a minute before it clears.
            disk.drain()
            bench.hold = lambda path: None
            leftovers(old, npm_cache)
            for path in (hold, bench.root / "warm"):
                path.touch()
            listed[0] = False
            latest.write_text("99.1.0\n")
            actions.append(dict(id="update-1", harness="codex", action="update"))
            began = time.monotonic()
            bench.start(**env)
            bench.wait(lambda: len(asked()) == 2, 50, "the update to begin")
            disk.fill(leave=30 << 20)
            bench.wait(lambda: time.monotonic() - began > 80, 90, "the time at which the disk would be cleared")
            assert not cleaner() and old.exists() and (npm_cache / "blob").exists(), "the disk was cleared during an install"
            hold.unlink()
            bench.wait(release, 90, "the update")
            bench.wait(lambda: not old.exists() and not npm_cache.exists(), 90, "the clean-up after the update")
            assert release(), "the clean-up took the new version"
            bench.stop()

            # Old copies that nothing runs are no leftovers either.
            actions.clear()
            listed[0] = True
            leftovers(old)
            age(tools, 3 * DAY)
            before = contents(tools)
            count = len(bench.beats)
            bench.start(**env)
            bench.wait(lambda: any(beat.get("readiness", {}).get("disk_cleanup") for beat in bench.beats[count:]), 120, "the last clean-up")
            assert not old.exists() and contents(tools) == before and release(), "an installed AI command was cleared"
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
    if not LINUX:
        print("only Linux can mount these filesystems")
        raise SystemExit
    this = suite()
    eventually(lambda: Path("/dev/loop-control").exists(), 5, "loop devices")
    # Worktrees are asked for by a command of Blood's own.
    this.run(*[full, taken, restarted, makes_room, low], *([] if this.rust else [room, installs, worktrees]))
