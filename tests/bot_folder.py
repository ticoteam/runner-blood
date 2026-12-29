"""A bot's folder around a turn, through the runner's own `folder` command.

Every remote is a local bare repository. The runner's run loop starts this same
command, so what it does to a person's files is what is tested here: for each
step the ways it can go wrong come before the way it goes right.
"""

import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time

RUNNER = Path(sys.argv[1]).resolve()
ANA = {f"GIT_{role}_{key}": value for role in ("AUTHOR", "COMMITTER")
       for key, value in (("NAME", "Ana"), ("EMAIL", "ana@acme.example"))}
SECRET = "synthetic-secret-value-0123456789"


class Place:
    """One computer's projects folder, with one bot and the remote it follows."""

    def __init__(self, root, name="bot-ops"):
        self.root = Path(root)
        self.home, self.projects = self.root / "home", self.root / "projects"
        self.home.mkdir(), self.projects.mkdir()
        # The computer has no name for commits, so the runner must bring the bot's.
        (self.home / ".gitconfig").write_text("[user]\nuseConfigOnly = true\n[init]\ndefaultBranch = main\n")
        self.env = dict(HOME=str(self.home), PATH="/usr/bin:/bin", LANG="C.UTF-8", GIT_CONFIG_NOSYSTEM="1")
        self.remote, self.main = self.repository(name)
        self.other = self.root / "other"
        self.git("clone", "-q", self.remote, self.other, cwd=self.root)

    def git(self, *words, cwd=None, check=True):
        return subprocess.run(["/usr/bin/git", *map(str, words)], cwd=cwd or self.main, env={**self.env, **ANA}, check=check,
                              capture_output=True, text=True, timeout=30).stdout.strip()

    def repository(self, name, here=True):
        remote, seed = self.root / "remotes" / f"{name}.git", self.root / f"seed-{name}"
        seed.mkdir()
        (seed / "AGENTS.md").write_text(f"# {name}\n")
        (seed / "memory").mkdir()
        (seed / "memory/state.md").write_text("start\n")
        self.git("init", "-q", "-b", "main", cwd=seed)
        self.git("add", "-A", cwd=seed)
        self.git("commit", "-q", "-m", "Start", cwd=seed)
        self.git("clone", "-q", "--bare", seed, remote, cwd=self.root)
        main = self.projects / name
        if here:
            self.git("clone", "-q", remote, main, cwd=self.root)
        return remote, main

    def commit(self, folder, name, text, message="Change"):
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        self.git("add", "-A", cwd=folder)
        self.git("commit", "-q", "-m", message, cwd=folder)
        return self.git("rev-parse", "HEAD", cwd=folder)

    def elsewhere(self, name, text):
        """Another computer pushes a commit."""
        self.git("pull", "-q", "--rebase", cwd=self.other)
        made = self.commit(self.other, name, text)
        self.git("push", "-q", cwd=self.other)
        return made

    def ask(self, what, folder=None, **fields):
        request = dict(what=what, main=str(folder or self.main), bot="ops", **fields)
        done = subprocess.run([RUNNER, "folder"], input=json.dumps(request), env=self.env, cwd="/", capture_output=True,
                              text=True, timeout=120)
        assert done.returncode == 0, (request, done.stdout, done.stderr)
        return json.loads(done.stdout)

    def place(self, **fields):
        return self.ask("place", **dict(dict(refresh=True), **fields))

    def task(self, name, **fields):
        return self.place(task=name, projects=str(self.projects), **fields)

    def head(self, folder=None):
        return self.git("rev-parse", "HEAD", cwd=folder or self.main)

    def remote_head(self):
        return self.git("rev-parse", "main", cwd=self.remote)


def request(place, what, **fields):
    """The request as the run loop writes it, with `folder` beside `main`."""
    body = dict(dict(what=what, main=str(place.main), folder=str(place.main), bot="ops", id="run-1"), **fields)
    done = subprocess.run([RUNNER, "folder"], input=json.dumps(body), env=place.env, cwd="/", capture_output=True,
                          text=True, timeout=120)
    assert done.returncode == 0, (body, done.stdout, done.stderr)
    return json.loads(done.stdout)


def pull(place):
    # Unsaved work, tracked or not, is left exactly as it is.
    new = place.elsewhere("knowledge/new.md", "from elsewhere\n")
    before = place.head()
    for name in ("AGENTS.md", "draft.md"):
        (place.main / name).write_text("unsaved\n")
        said = place.place()
        assert place.head() == before and (place.main / name).read_text() == "unsaved\n", said
        place.git("checkout", "-q", "--", "AGENTS.md")
    (place.main / "draft.md").unlink()

    # A pull that was killed halfway: its note is there, part of the tree is
    # written and Git's lock is still held.
    git_dir = place.main / ".git"
    place.git("fetch", "-q")
    (git_dir / "tico-moving").write_text(f"pull {new}")
    (git_dir / "index.lock").write_text("")
    (place.main / "knowledge").mkdir()
    (place.main / "knowledge/new.md").write_text("from elsewhere\n")
    said = place.place()
    assert place.head() == new and place.git("status", "--porcelain") == "", said
    assert not (git_dir / "tico-moving").exists() and not (git_dir / "index.lock").exists()

    # The same, but a person wrote in the file since. It stays, and so does the history.
    newer = place.elsewhere("knowledge/second.md", "second\n")
    place.git("fetch", "-q")
    (git_dir / "tico-moving").write_text(f"pull {newer}")
    (place.main / "knowledge/second.md").write_text("mine\n")
    place.place()
    assert place.head() == new and (place.main / "knowledge/second.md").read_text() == "mine\n"
    (place.main / "knowledge/second.md").unlink()

    # A lock that no note explains is another program's.
    (git_dir / "index.lock").write_text("")
    place.place()
    assert (git_dir / "index.lock").exists() and place.head() == new
    (git_dir / "index.lock").unlink()

    # A remote that cannot be reached costs the turn nothing.
    place.git("remote", "set-url", "origin", place.root / "gone.git")
    said = place.place()
    assert place.head() == new and "using the local tree" in said["notes"][0] and not said.get("repo_sync_problem"), said
    place.git("remote", "set-url", "origin", place.remote)

    said = place.place()
    assert place.head() == newer and said["head"] == newer and said["notes"] == [], said

    # Histories that went apart: neither side is lost, and the bot is told how.
    ours = place.commit(place.main, "memory/state.md", "ours\n")
    theirs = place.elsewhere("memory/state.md", "theirs\n")
    said = place.place()
    assert place.head() == ours and place.remote_head() == theirs, said
    assert "memory/state.md" in said["repo_sync_problem"] and "1 commits" in said["repo_sync_problem"], said


def earlier_fetch(place):
    """A chat may start on a fetch from before, which it takes only forward."""
    tracked, behind = "refs/remotes/origin/main", "refs/tico/fetched/origin/main"
    ref = lambda name: place.git("rev-parse", "--verify", "-q", name, check=False)
    recent = lambda **more: place.place(recent=tracked, own=True, **more)
    old = place.head()
    said = place.place()
    assert said["fetched"] == tracked and said["own"] and not said["skipped"], said
    new = place.elsewhere("knowledge/new.md", "new\n")
    said = recent()
    assert said["skipped"] and said["fetched"] == "" and place.head() == old, said
    # The fetch beside a turn moves its own ref alone.
    said = place.ask("behind")
    assert said["fetched"] == tracked and said["problem"] == "" and ref(behind) == new and ref(tracked) == old, said
    # Unsaved work stays, and so does what the turn would have started on.
    (place.main / "draft.md").write_text("unsaved\n")
    said = recent()
    assert not said["skipped"] and place.head() == old and ref(tracked) == old, said
    (place.main / "draft.md").unlink()
    said = recent()
    assert said["skipped"] and place.head() == new == ref(tracked), said
    # What came from another branch than the one it follows now does not count.
    said = place.place(recent="refs/remotes/origin/next", own=True)
    assert not said["skipped"] and said["fetched"] == tracked, said
    # This turn's own later commits and pushes are ahead of the last fetch beside one.
    place.commit(place.main, "memory/a.md", "ours\n")
    said = request(place, "publish")
    assert said["fetched"] == tracked and place.remote_head() == place.head(), said
    assert recent()["skipped"] and ref(tracked) == place.head()
    assert "fetched" not in request(place, "publish"), "nothing was pushed"
    # A copy for a person's own chat takes nothing of it along.
    copy = place.home / "copy"
    said = recent(copy=str(copy))
    assert said["skipped"] and place.git("for-each-ref", "refs/tico", cwd=copy) == "", said
    # The remote's branch is replaced: this turn fetches, and the old record is gone.
    place.git("fetch", "-q", cwd=place.other)
    place.git("reset", "-q", "--hard", old, cwd=place.other)
    rewritten = place.commit(place.other, "knowledge/other.md", "other\n")
    place.git("push", "-q", "--force", cwd=place.other)
    place.ask("behind")
    assert ref(behind) == rewritten
    said = recent()
    assert said["rewritten"] and not said["skipped"] and said["fetched"] == tracked, said
    assert ref(tracked) == rewritten and ref(behind) == "", said
    # A remote that is away gives a reason and moves nothing.
    place.git("remote", "set-url", "origin", place.root / "gone.git")
    said = place.ask("behind")
    assert said["problem"] and not said.get("fetched") and ref(behind) == "", said


def shared(place):
    # A folder that several branches use puts its own commits on top.
    ours = place.commit(place.main, "memory/state.md", "ours\n")
    theirs = place.elsewhere("memory/state.md", "theirs\n")
    said = place.place(shared=True)
    assert "conflict" in said["branch_sync_problem"] and place.head() == ours, said
    assert not (place.main / ".git/rebase-merge").exists() and place.git("status", "--porcelain") == ""
    place.git("reset", "-q", "--hard", theirs)
    (place.main / "note.md").write_text("unsaved\n")
    said = place.place(shared=True)
    assert "uncommitted" in said["branch_sync_problem"] and (place.main / "note.md").exists(), said
    (place.main / "note.md").unlink()
    place.commit(place.main, "memory/a.md", "ours\n")
    theirs = place.elsewhere("memory/b.md", "theirs\n")
    said = place.place(shared=True)
    assert said["branch_sync_problem"] == "" and place.git("rev-parse", "HEAD~1") == theirs, said


def beside(place):
    """The folders of the bots that this one reads."""
    remote, target = place.repository("bot-facts", here=False)
    place.elsewhere("bot.yaml", "name: ops\nreads: [facts, ../up]\n")
    outside = place.root / "outside"
    outside.mkdir()
    target.symlink_to(outside)
    place.place()
    assert target.is_symlink() and list(outside.iterdir()) == []
    target.unlink()
    # Another turn is at work there, so nobody else touches it.
    place.place(used=[str(target)])
    assert not target.exists()
    place.place()
    assert (target / "AGENTS.md").read_text() == "# bot-facts\n" and not (place.projects / ".bot-facts.part").exists()
    assert not (place.root / "up").exists()
    (target / "AGENTS.md").write_text("unsaved\n")
    place.place()
    assert (target / "AGENTS.md").read_text() == "unsaved\n"


def private_copy(place):
    """A person's own chat works in a copy with no way back."""
    copy = place.home / "copy"
    outside = place.root / "keep"
    outside.mkdir()
    (outside / "file").write_text("kept")
    copy.symlink_to(outside)
    (place.main / "unsaved.md").write_text("another person's draft\n")
    said = place.place(copy=str(copy))
    assert not copy.is_symlink() and (outside / "file").read_text() == "kept", said
    assert said["folder"] == str(copy) and not said.get("problem"), said
    assert (copy / "AGENTS.md").exists() and not (copy / "unsaved.md").exists(), "a draft of the bot's folder is not shared"
    assert place.git("remote", cwd=copy) == "" and copy.stat().st_mode & 0o777 == 0o700
    assert (copy / "AGENTS.md").stat().st_ino != (place.main / "AGENTS.md").stat().st_ino
    mine = {path.stat().st_ino for path in (copy / ".git/objects").rglob("*") if path.is_file()}
    theirs = {path.stat().st_ino for path in (place.main / ".git/objects").rglob("*") if path.is_file()}
    assert not mine & theirs, "the copy shares files with the bot's folder"
    # What one chat wrote is gone at its next turn.
    (copy / "left.md").write_text("private\n")
    place.place(copy=str(copy))
    assert not (copy / "left.md").exists()
    # A repository that cannot be read gives no copy and a reason.
    (place.main / ".git/HEAD").rename(place.main / ".git/HEAD.away")
    said = place.place(copy=str(copy))
    assert "copy" in said["problem"] and not copy.exists(), said
    (place.main / ".git/HEAD.away").rename(place.main / ".git/HEAD")


def task_trees(place):
    path = place.projects / "sessions/bot-ops/t-1"
    # Something else is in its place: a file, a link, a folder of a person.
    path.parent.mkdir(parents=True)
    path.write_text("a person's file")
    said = place.task("t-1")
    assert "not a worktree" in said["problem"] and path.read_text() == "a person's file", said
    path.unlink()
    outside = place.root / "outside"
    outside.mkdir()
    path.symlink_to(outside)
    said = place.task("t-1")
    assert said["problem"] and list(outside.iterdir()) == [] and path.is_symlink(), said
    path.unlink()
    path.mkdir()
    (path / "draft").write_text("kept")
    said = place.task("t-1")
    assert "not a worktree" in said["problem"] and (path / "draft").read_text() == "kept", said
    (path / "draft").unlink()

    said = place.task("t-1")
    assert not said.get("problem") and said["branch"] == "tico-session/t-1" and said["upstream"] == "origin/main", said
    assert said["session_problem"] == "" and said["folder"] == str(path), said
    # The next turn of the task finds its unfinished files, and a second task its own.
    (path / "half.md").write_text("half\n")
    said = place.task("t-1")
    assert (path / "half.md").read_text() == "half\n" and "uncommitted" in said["session_problem"], said
    place.task("t-2")
    assert not (path.parent / "t-2/half.md").exists()

    # A worktree whose making was killed is a person's to look at.
    broken = path.parent / "t-3"
    place.git("worktree", "add", "-q", "--no-track", "-b", "tico-session/t-3", broken, "origin/main")
    own = place.main / ".git/worktrees/t-3"
    (own / "locked").write_text("initializing")
    (own / "index").unlink()
    said = place.task("t-3")
    assert "never finished" in said["problem"] and broken.exists(), said


def scrub(place):
    since = place.head()
    ask = lambda **more: request(place, "scrub", masks=[SECRET], since=since, **more)
    outside = place.root / "outside.txt"
    outside.write_text(SECRET)
    (place.main / "link.md").symlink_to(outside)
    (place.main / "note.md").write_text(f"token {SECRET} end\n")
    (place.main / "raw.bin").write_bytes(b"\x00\xff" + SECRET.encode())
    with (place.main / "large.bin").open("wb") as file:
        file.truncate(50_000_001)
    said = ask()
    assert outside.read_text() == SECRET, "a link is not followed"
    text = (place.main / "note.md").read_text()
    assert SECRET not in text and text.startswith("token ") and text.endswith(" end\n"), text
    left = {row["name"]: row["why"] for row in said["left"]}
    assert left == {"raw.bin": "contains a secret", "large.bin": "too large to commit"} and not said["committed"], said
    assert SECRET not in json.dumps(said)
    for name in ("link.md", "note.md", "raw.bin", "large.bin"):
        (place.main / name).unlink()

    # A commit with a secret stays here, at this turn's end and at later ones.
    before = place.remote_head()
    place.commit(place.main, "memory/token.md", SECRET)
    assert ask()["committed"] == "secret"
    for later in ("", "memory/later.md"):
        if later:
            since = place.head()
            place.commit(place.main, later, "harmless\n")
            assert ask()["committed"] == "", "this turn made no such commit"
        said = request(place, "publish")
        assert place.remote_head() == before and "contains a secret" in said["notes"][0], said
    # History without it can go.
    place.git("reset", "-q", "--hard", before)
    clean = place.commit(place.main, "memory/clean.md", "clean\n")
    said = request(place, "publish")
    assert place.remote_head() == clean and said["notes"] == [], said

    # A rebase or an amend that keeps the secret does not free its commit. One without it does.
    since = place.head()
    place.commit(place.main, "memory/token.md", SECRET)
    assert ask()["committed"] == "secret"
    theirs = place.elsewhere("memory/theirs.md", "theirs\n")
    for words in (("pull", "-q", "--rebase"), ("commit", "-q", "--amend", "-m", "Another name")):
        place.git(*words)
        said = request(place, "publish")
        assert place.remote_head() == theirs, ("the secret went out", words, said)
        assert "contains a secret" in said["notes"][0], said
    (place.main / "memory/token.md").write_text("none\n")
    place.git("commit", "-q", "-a", "--amend", "-m", "Without it")
    said = request(place, "publish")
    assert place.remote_head() == place.head() and said["notes"] == [], said


def publish(place):
    # A remote that is away leaves the commits for next time.
    ours = place.commit(place.main, "memory/a.md", "ours\n")
    place.git("remote", "set-url", "origin", place.root / "gone.git")
    said = request(place, "publish")
    assert place.head() == ours and "push failed" in said["notes"][0], said
    place.git("remote", "set-url", "origin", place.remote)
    # A conflict is taken back whole, and nothing is forced.
    ours = place.commit(place.main, "memory/state.md", "ours\n")
    theirs = place.elsewhere("memory/state.md", "theirs\n")
    said = request(place, "publish")
    assert place.head() == ours and place.remote_head() == theirs, said
    assert "memory/state.md" in said["notes"][0] and place.git("status", "--porcelain") == "", said
    place.git("reset", "-q", "--hard", theirs)
    # The remote moved on elsewhere: both sides are kept, and an unsaved file too.
    place.commit(place.main, "memory/b.md", "ours\n")
    place.elsewhere("memory/c.md", "theirs\n")
    (place.main / "draft.md").write_text("unsaved\n")
    said = request(place, "publish")
    assert said["notes"] == [] and place.remote_head() == place.head(), said
    assert (place.main / "draft.md").read_text() == "unsaved\n"
    assert {"b.md", "c.md"} <= set(place.git("ls-tree", "--name-only", "main:memory", cwd=place.remote).split())
    assert "draft.md" not in place.git("ls-tree", "-r", "--name-only", "main", cwd=place.remote)


def publish_task(place):
    place.task("t-1")
    path = place.projects / "sessions/bot-ops/t-1"
    ask = lambda **more: request(place, "publish", folder=str(path), task="t-1", **more)
    remove = lambda: request(place, "remove", folder=str(path), task="t-1")["removed"]
    (path / "memory/learned.md").write_text("learned\n")
    (path / "memory/large.bin").write_text("held back")
    (path / "work.txt").write_text("unfinished\n")
    place.elsewhere("memory/other.md", "theirs\n")
    said = ask(skip=["memory/large.bin"], closed=True, name="Ops")
    names = place.git("ls-tree", "-r", "--name-only", "main", cwd=place.remote).split()
    assert "memory/learned.md" in names and "memory/other.md" in names, (said, names)
    assert "memory/large.bin" not in names and "work.txt" not in names, names
    author = place.git("log", "-1", "--format=%an <%ae>", "main", "--", "memory/learned.md", cwd=place.remote)
    assert author == "Ops <ops@bots.tico.invalid>", author
    assert "Tico-Run: run-1" in place.git("log", "--format=%B", "main", cwd=place.remote)
    # The task is over, but this computer has the only copy of two files.
    assert said["finished"] and not remove() and (path / "work.txt").exists(), said
    (path / "work.txt").unlink(), (path / "memory/large.bin").unlink()
    # An ignored file is as much a person's as any other.
    (place.main / ".git/info/exclude").write_text("*.local\n")
    (path / "mine.local").write_text("mine")
    assert ask(closed=True)["finished"] and not remove() and (path / "mine.local").exists()
    (path / "mine.local").unlink()
    assert not ask()["finished"]
    # The push alone removes nothing, because the reports in it are still to be listed.
    assert ask(closed=True)["finished"] and path.exists()
    assert remove() and not path.exists()
    assert "tico-session/t-1" not in place.git("branch", "--list")


def clone(place):
    remote, target = place.repository("bot-new", here=False)
    ask = lambda url=remote: place.ask("clone", folder=target, url=str(url))["problem"]
    part = place.projects / ".bot-new.part"
    # Whatever is in the way stays.
    target.write_text("a person's file")
    assert "left as it is" in ask() and target.read_text() == "a person's file"
    target.unlink()
    outside = place.root / "outside"
    outside.mkdir()
    for link in (target, part):
        link.symlink_to(outside)
        assert "left as it is" in ask() and link.is_symlink() and list(outside.iterdir()) == []
        link.unlink()
    target.mkdir()
    (target / "draft").write_text("kept")
    assert "left as it is" in ask() and (target / "draft").read_text() == "kept"
    (target / "draft").unlink(), target.rmdir()
    # A failure leaves nothing that looks like a repository.
    assert ask(place.root / "gone.git") and not target.exists() and not part.exists()
    empty = place.root / "empty.git"
    place.git("init", "-q", "--bare", empty, cwd=place.root)
    assert ask(empty) == "empty" and not target.exists() and not part.exists()
    if os.geteuid():
        place.projects.chmod(0o500)
        assert ask() and not target.exists()
        place.projects.chmod(0o700)
    # A clone that was killed is made again from nothing.
    part.mkdir()
    (part / "half").write_text("half")
    assert ask() == "" and (target / "AGENTS.md").exists() and not (target / "half").exists() and not part.exists()
    assert place.git("rev-parse", "--abbrev-ref", "@{u}", cwd=target) == "origin/main"


def killed(place):
    """A runner that dies leaves its child at work. The next one waits for it."""
    hook = place.remote / "hooks/pre-receive"
    hook.write_text("#!/bin/sh\ntouch started\nsleep 4\n")
    hook.chmod(0o755)
    made = place.commit(place.main, "memory/a.md", "ours\n")
    body = dict(what="publish", main=str(place.main), folder=str(place.main), bot="ops", id="run-1")
    child = subprocess.Popen([RUNNER, "folder"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=place.env, cwd="/",
                             text=True, start_new_session=True)
    child.stdin.write(json.dumps(body))
    child.stdin.close()
    until = time.monotonic() + 30
    while not (place.remote / "started").exists():
        assert time.monotonic() < until and child.poll() is None, "the push never began"
        time.sleep(.05)
    said = place.place()
    assert place.remote_head() == made and said["notes"] == [], said
    assert child.wait(20) == 0
    # Killed with its Git, it frees the folder at once, and the next push sends the rest.
    (place.remote / "started").unlink()
    made = place.commit(place.main, "memory/b.md", "ours\n")
    child = subprocess.Popen([RUNNER, "folder"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=place.env, cwd="/",
                             text=True, start_new_session=True)
    child.stdin.write(json.dumps(body))
    child.stdin.close()
    while not (place.remote / "started").exists():
        assert time.monotonic() < until + 30, "the push never began"
        time.sleep(.05)
    os.killpg(child.pid, signal.SIGKILL)
    child.wait(20)
    hook.unlink()
    said = request(place, "publish")
    assert place.remote_head() == made and said["notes"] == [], said


def full_disk(place):
    """Only where a small disk can be mounted, which is a disposable Linux machine."""
    small = place.root / "small"
    small.mkdir()
    mount = ["sudo", "-n", "mount", "-t", "tmpfs", "-o", f"size=80m,uid={os.getuid()},mode=700", "tmpfs", str(small)]
    if sys.platform != "linux" or subprocess.run(mount, capture_output=True).returncode:
        print("not run: no small disk can be mounted here")
        return
    try:
        main = small / "bot-ops"
        place.git("clone", "-q", place.remote, main, cwd=place.root)
        new = place.elsewhere("knowledge/new.md", "from elsewhere\n")
        before = place.head(main)
        (small / "filler").write_bytes(b"x" * 60_000_000)
        said = place.ask("place", folder=main, refresh=True)
        assert "disk is full" in said["notes"][0] and place.head(main) == before, said
        said = place.ask("place", folder=main, refresh=True, shared=True)
        assert "disk is full" in said["branch_sync_problem"] and place.head(main) == before, said
        # Masking a secret writes the file again, which could cut it short.
        text = f"token {SECRET} end\n"
        (main / "note.md").write_text(text)
        said = request(place, "scrub", main=str(main), folder=str(main), masks=[SECRET], since=before)
        assert (main / "note.md").read_text() == text and said["left"][0]["name"] == "note.md", said
        (main / "note.md").unlink()
        said = place.ask("place", folder=main, task="t-1", projects=str(small))
        assert "GB free" in said["problem"] and not (small / "sessions/bot-ops/t-1").exists(), said
        # Not a byte is left: a clone and a private copy fail whole.
        with (small / "filler").open("ab", buffering=0) as file:
            try:
                while file.write(b"x" * 4096):
                    pass
            except OSError:
                pass
        said = place.ask("clone", folder=small / "bot-new", url=str(place.remote))
        assert said["problem"] and not (small / "bot-new").exists() and not (small / ".bot-new.part").exists(), said
        said = place.ask("place", folder=main, copy=str(small / "copy"))
        assert said["problem"] and not (small / "copy").exists(), said
        (small / "filler").unlink()
        said = place.ask("place", folder=main, refresh=True)
        assert place.head(main) == new and said["notes"] == [], said
    finally:
        subprocess.run(["sudo", "-n", "umount", str(small)], check=True)


def main():
    failed = []
    for case in (pull, earlier_fetch, shared, beside, private_copy, task_trees, scrub, publish, publish_task, clone, killed, full_disk):
        with tempfile.TemporaryDirectory(prefix="tico-folder-", dir=os.environ.get("RUNNER_TEMP")) as root:
            try:
                case(Place(Path(root).resolve()))
                print("ok    ", case.__name__, flush=True)
            except Exception:
                import traceback
                failed.append(case.__name__)
                traceback.print_exc(file=sys.stdout)
    assert not failed, failed
    print("PASS bot folder")


main()
