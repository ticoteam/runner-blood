"""A bot's folder around a turn, through the runner's own `folder` command.

Every remote is a local bare repository. The runner's run loop starts this same
command, so what it does to a person's files is what is tested here: for each
step the ways it can go wrong come before the way it goes right.
"""

import hashlib
import json
import os
import shutil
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


def spare_trees(place):
    """A thirty-first task takes the place of an idle one, which finds all of its work again when it comes back."""
    root = place.projects / "sessions/bot-ops"
    (place.main / ".git/info/exclude").write_text("*.local\nnode_modules/\n")
    tasks = [f"t-{number}" for number in range(1, 31)]
    for name in tasks:
        assert not place.task(name).get("problem")
    (root / "t-1/draft.md").write_text("only here\n")
    (root / "t-2/mine.local").write_text("only here\n")
    place.commit(root / "t-3", "memory/only.md", "only here\n")
    left_mark(root / "t-4", "cut-off", place.head(root / "t-4"), [])
    # t-5 has a turn, and a program that some turn left works in t-6.
    held = subprocess.Popen(["/bin/sleep", "300"], cwd=root / "t-6")
    place.git("checkout", "-q", "--detach", cwd=root / "t-7")
    (place.main / ".git/worktrees/t-8/MERGE_HEAD").write_text(place.head() + "\n")
    place.git("update-index", "--assume-unchanged", "AGENTS.md", cwd=root / "t-9")
    (root / "t-9/AGENTS.md").write_text("only here\n")
    (root / "t-11/node_modules").mkdir()
    (root / "t-11/node_modules/built.js").write_text("made again\n")
    for age, name in enumerate(tasks):
        for folder in (root / name, place.main / ".git/worktrees" / name):
            os.utime(folder, (1700000000 + age, 1700000000 + age))
    # The task that was idle longest is not the first by name.
    for folder in (root / "t-20", place.main / ".git/worktrees/t-20"):
        os.utime(folder, (1600000000, 1600000000))
    here = lambda: {path.name for path in root.iterdir()}
    only = place.head(root / "t-3")
    try:
        # The one idle longest makes room each time, also with a file or a commit that only this computer has.
        now, busy = set(tasks), ["t-5"]
        for new, gone in (("t-31", "t-20"), ("t-20", "t-1"), ("t-32", "t-2"), ("t-33", "t-3"), ("t-34", "t-10"), ("t-35", "t-11")):
            said = place.task(new, busy=busy)
            now = now - {gone} | {new}
            assert not said.get("problem") and here() == now, (new, said, here() ^ now)
            assert any(f"task {gone} " in note for note in said["notes"]), said
        # With no idle one left, the turn is told so and nothing goes.
        said = place.task("t-36", busy=busy + [f"t-{number}" for number in range(12, 36)])
        assert "already holds 30" in said["problem"] and here() == now, (said, here())
        assert (root / "t-9/AGENTS.md").read_text() == "only here\n"
        # The look at every worktree each minute keeps the same ones.
        remove = lambda name, why: request(place, "remove", folder=str(root / name), task=name, because=why)["removed"]
        for name in ("t-6", "t-8", "t-9"):
            assert not any(remove(name, why) for why in ("finished", "cap", "moved")), name
        (root / "t-12/draft.md").write_text("only here\n")
        assert not remove("t-4", "cap") and not remove("t-4", "moved") and not remove("t-12", "finished") and here() == now
        # One that it was taking away when the computer went down is no worktree, holds no place and is not chosen.
        shutil.copytree(root / "t-13", root / ".evicted-t-40")
        assert remove("t-13", "cap") and here() == now - {"t-13"} | {".evicted-t-40"}, here()
        # A task that comes back finds all of it again.
        said = place.task("t-1", busy=busy)
        assert not any("idle" in note for note in said["notes"]) and here() == now - {"t-13"} | {".evicted-t-40", "t-1"}, (said, here())
        assert (root / "t-1/draft.md").read_text() == "only here\n", said
        for name in ("t-2", "t-3"):
            assert not place.task(name, busy=busy + ["t-1"]).get("problem")
        assert (root / "t-2/mine.local").read_text() == "only here\n" and place.head(root / "t-3") == only
    finally:
        held.kill()
        held.wait()


START = "<!-- tico:standing"
OLD_STEPS = """# Builder

## First message: setup
If `state.md` says setup has not finished, do this before any other work:
3. Record each answer in `state.md` the moment it arrives, dated, and write `knowledge/standards.md`.

## Starting a run
1. Read `state.md`, then the task with `tico task show <id>`, including its conversation, its version and what is missing.

## Ending a run
1. Rewrite `state.md`, record durable decisions in `memory/decisions.md`, add any repeated mistake to
   `knowledge/patterns.md`, and commit this repository.

Our own rule: the owner keeps a copy of state.md in the wiki.
"""


def instructions(place):
    """AGENTS.md before a turn. The texts and outcomes are those of the Rust runner's own tests."""
    number = 0

    def renewed(files, links=(), folder=None, **fields):
        """A repository with these files, after one turn's preparation and one more."""
        nonlocal number
        number += 1
        folder = place.projects / f"bot-old{number}"
        remote = place.root / f"old{number}.git"
        folder.mkdir()
        for name, text in files.items():
            (folder / name).parent.mkdir(parents=True, exist_ok=True)
            (folder / name).write_text(text)
        for name in links:
            (folder / name).symlink_to("AGENT.md")
        place.git("init", "-q", "-b", "main", cwd=folder)
        place.git("add", "-A", cwd=folder)
        place.git("commit", "-q", "-m", "Start", cwd=folder)
        place.git("init", "-q", "--bare", "-b", "main", remote, cwd=folder)
        place.git("remote", "add", "origin", remote, cwd=folder)
        place.git("push", "-q", "-u", "origin", "main", cwd=folder)
        said = place.ask("place", folder=folder, app="Tico", **fields)
        assert said["notes"] == ["ops: brought its instruction file up to date (AGENTS.md)"], said
        assert place.git("rev-list", "--count", "origin/main..HEAD", cwd=folder) == "1"
        assert place.git("log", "-1", "--format=%s|%an|%ae", cwd=folder) == \
            "Instructions: AGENTS.md with Tico's standing section|ops|ops@bots.tico.invalid"
        assert place.git("status", "--porcelain", cwd=folder) == "", "everything is in the commit"
        made = place.head(folder)
        assert said["head"] == made
        said = place.ask("place", folder=folder, app="Tico", **fields)
        assert said["notes"] == [] and place.head(folder) == made, said
        text = (folder / "AGENTS.md").read_text()
        assert not (folder / "AGENTS.md").is_symlink() and text.count(START) == 1 and text.endswith("<!-- /tico:standing -->\n")
        return folder, text

    # From before AGENTS.md.
    folder, text = renewed({"AGENT.md": "# Ops\n", "state.md": "Working on the Acme release.\n"})
    assert text.startswith("# Ops\n") and not (folder / "AGENT.md").exists() and not (folder / "state.md").exists()
    assert (folder / "memory/archive/state.md").read_text() == "Working on the Acme release.\n"
    # Links and pointers to the old file go. Any other text is kept after it.
    folder, text = renewed({"AGENT.md": "# Ops\n"}, links=("AGENTS.md", "CLAUDE.md"))
    assert text.startswith("# Ops\n") and place.git("ls-tree", "--name-only", "HEAD", cwd=folder) == "AGENTS.md"
    pointer = "Read AGENT.md: it is the standing instructions for this bot.\n"
    for own, kept in ((pointer, False), ("Answer reviews within a day.\n", True)):
        folder, text = renewed({"AGENT.md": "# Ops\n", "AGENTS.md": own, "CLAUDE.md": pointer})
        assert text.startswith("# Ops\n") and ("within a day" in text) == kept and "Read AGENT.md" not in text, text
        assert not (folder / "CLAUDE.md").exists() and not (folder / "AGENT.md").exists()
    # The old template's steps change. A bot's own line about the same file stays.
    for name in ("AGENT.md", "AGENTS.md"):
        folder, text = renewed({name: OLD_STEPS, "state.md": "Working on #256.\n"})
        for line in ("If setup has not finished (Tico marks you Needs setup), do this before any other work:",
                     "3. Record each answer in `knowledge/` the moment it arrives, dated, and write `knowledge/standards.md`.",
                     "1. Read the task with `tico task show <id>`, including its conversation, its version and what is missing.",
                     "1. Note progress on the task, record durable decisions in `memory/decisions.md`, add any repeated mistake to",
                     "Our own rule: the owner keeps a copy of state.md in the wiki."):
            assert line in text, (name, line, text)
        assert text.count("state.md") == 1, text
    # An older section is replaced where it stands.
    current = renewed({"AGENTS.md": "# Ops\n"})[1]
    older = current.replace("- Do not end the turn", "- Never end the turn") + "\nOur own last rule.\n"
    folder = place.projects / "bot-older"
    place.git("clone", "-q", place.remote, folder, cwd=place.root)
    place.commit(folder, "AGENTS.md", older)
    place.ask("place", folder=folder, app="Tico")
    assert (folder / "AGENTS.md").read_text() == current + "\nOur own last rule.\n"
    # A role without memory, and a company with a name of its own for the app.
    assert "You keep no memory" in renewed({"AGENTS.md": "# Ops\n"}, stateless=True)[1]
    before = place.head()
    said = place.place(app="Acme Desk")
    assert "Acme Desk keeps every conversation" in (place.main / "AGENTS.md").read_text() and place.head() != before, said

    # Without a name for the app nothing is written. A link is a person's own arrangement and stays.
    folder = place.projects / "bot-linked"
    place.git("clone", "-q", place.remote, folder, cwd=place.root)
    before = place.head(folder)
    assert place.ask("place", folder=folder)["notes"] == [] and place.head(folder) == before
    (folder / "AGENTS.md").rename(folder / "RULES.md")
    (folder / "AGENTS.md").symlink_to("RULES.md")
    said = place.ask("place", folder=folder, app="Tico")
    assert said["notes"] == [] and (folder / "AGENTS.md").is_symlink() and START not in (folder / "RULES.md").read_text(), said
    # The turn's own work is not in the commit.
    folder = place.projects / "bot-busy"
    place.git("clone", "-q", place.remote, folder, cwd=place.root)
    (folder / "draft.md").write_text("half\n")
    place.git("add", "draft.md", cwd=folder)
    place.ask("place", folder=folder, app="Tico")
    assert place.git("show", "--name-only", "--format=", "HEAD", cwd=folder) == "AGENTS.md"
    assert place.git("status", "--porcelain", cwd=folder) == "A  draft.md"
    # A file that cannot be read as text stays as it is, and the turn goes on.
    (folder / "AGENTS.md").write_bytes(b"\xff\xfe rules")
    said = place.ask("place", folder=folder, app="Tico")
    assert "could not bring its instruction file up to date" in said["notes"][0] and not said.get("problem"), said
    assert (folder / "AGENTS.md").read_bytes() == b"\xff\xfe rules"

    # A task's worktree and a person's copy have their own file.
    folder = place.projects / "bot-ops2"
    place.git("clone", "-q", place.remote, folder, cwd=place.root)
    said = place.ask("place", folder=folder, app="Tico", task="t-1", projects=str(place.projects))
    assert START in (Path(said["folder"]) / "AGENTS.md").read_text() and START not in (folder / "AGENTS.md").read_text(), said
    assert said["head"] == place.head(Path(said["folder"])) != place.head(folder)
    said = place.ask("place", folder=folder, app="Tico", copy=str(place.home / "copy"))
    assert START in (place.home / "copy/AGENTS.md").read_text() and START not in (folder / "AGENTS.md").read_text(), said
    assert place.git("status", "--porcelain", cwd=place.home / "copy") == ""


CATALOG = """#!/usr/bin/env python3
# Stands in for `python -m runner_support ... catalog`. It writes down what it was asked and does what `plan` says.
import json, os, pathlib, subprocess, sys
here = pathlib.Path(__file__).parent
asked = json.loads(sys.stdin.read())
seen = dict(argv=sys.argv[1:], cwd=os.getcwd(), asked=asked, env=dict(os.environ))
(here / "seen").write_text(json.dumps(seen))
plan = json.loads((here / "plan").read_text())
row = asked["bots"][0]
folder = pathlib.Path(row["path"])
for name, text in plan.get("files", {}).items():
    (folder / name).parent.mkdir(parents=True, exist_ok=True)
    (folder / name).write_text(text)
run = lambda *words: subprocess.run(["/usr/bin/git", "-c", "user.name=t", "-c", "user.email=t@acme.example", *words], cwd=folder, check=True)
if plan.get("files"):
    run("init", "-q", "-b", "main"), run("add", "-A"), run("commit", "-q", "-m", plan["message"])
print("2026-01-02 03:04:05 Tico runner: a word for the log", file=sys.stderr)
print("not the answer")
print(json.dumps({row["bot"]: plan["answer"]}) if "answer" in plan else "")
sys.exit(plan.get("code", 0))
"""


def template(place):
    """Tico's own Python sets a built-in bot up and refreshes its files. What it does to them is Tico's to test, and
    `tests/real_hub.py` runs the real one. Here is what the runner asks it and does with the answer."""
    root = place.root / "tico"
    root.mkdir()
    (root / "python").write_text(CATALOG)
    (root / "python").chmod(0o755)
    catalog = dict(bot="ops", python=str(root / "python"), root=str(root), registration="/acme/runner.json", release="1.2.3",
                   cards=str(root / "cards"), entry=dict(bot="ops", config=dict(template="librarian", instructions="It's $HOME `x`\n")))

    def plan(**steps):
        (root / "plan").write_text(json.dumps(steps))

    # Set up where there is nothing. A repository that is here then is not cloned over.
    fresh = place.projects / "bot-fresh"
    plan(files={"AGENTS.md": "# Fresh\n"}, message="Set up", answer=dict(materialized="yes", problem=""))
    said = place.ask("clone", folder=fresh, url=str(place.remote), catalog=catalog)
    assert said["problem"] == said["setup"] == "" and said["notes"] == ["a word for the log"], said
    assert (fresh / "AGENTS.md").read_text() == "# Fresh\n"
    seen = json.loads((root / "seen").read_text())
    assert seen["argv"] == ["-m", "runner_support", "--config", "/acme/runner.json", "catalog"] and seen["cwd"] == str(root), seen
    assert seen["asked"] == dict(release="1.2.3", bots=[dict(bot="ops", entry=catalog["entry"], path=str(fresh), action="bootstrap")]), seen
    assert seen["env"]["TICO_ROOT"] == str(root) and seen["env"]["TICO_CATALOG_DIR"] == str(root / "cards"), seen["env"]
    assert not {"HUB_TOKEN", "HUB_BOT", "TICO_CRED_SOCKET", "TICO_CATALOG_REQUEST"} & set(seen["env"]), seen["env"]
    # The catalog leaves a bot alone whose history is elsewhere, and that is cloned.
    plan(answer=dict(materialized="", problem=""))
    said = place.ask("clone", folder=place.projects / "bot-known", url=str(place.remote), catalog=catalog)
    assert said["problem"] == "" and (place.projects / "bot-known/AGENTS.md").read_text() == "# bot-ops\n", said
    # Its reason is told, and so is a job that failed. Without an address there is nothing to clone.
    plan(answer=dict(materialized="", problem="Setting it up failed"))
    said = place.ask("clone", folder=place.projects / "bot-none", url="", catalog=catalog)
    assert said["setup"] == "Setting it up failed" and said["problem"] == "", said
    plan(code=3)
    said = place.ask("clone", folder=place.projects / "bot-none", url="", catalog=catalog)
    assert said["setup"] == "" and "the bot catalog job failed" in said["notes"][-1], said

    # A refresh is on the remote before a task's worktree starts from there.
    refreshed = dict(files={"playbooks/a.md": "new\n"}, message="Refresh", answer=dict(changed=["playbooks/a.md"], kept=[]))
    plan(**refreshed)
    said = place.task("t-1", catalog=catalog)
    assert not said.get("problem") and said["unpushed"] is False and place.remote_head() == place.head(), said
    assert (Path(said["folder"]) / "playbooks/a.md").read_text() == "new\n"
    # While it cannot be pushed no worktree is made. The next try pushes it.
    place.remote.rename(place.root / "away.git")
    plan(**dict(refreshed, files={"playbooks/a.md": "newer\n"}))
    said = place.task("t-2", catalog=catalog)
    assert said["unpushed"] is True and "not pushed yet" in said["problem"] and said["kind"] == "other", said
    assert not (place.projects / "sessions/bot-ops/t-2").exists()
    (place.root / "away.git").rename(place.remote)
    said = place.task("t-2", unpushed=True)
    assert said["unpushed"] is False and not said.get("problem") and place.remote_head() == place.head(), said
    # Any other turn pushes it with its own work.
    plan(**dict(refreshed, files={"playbooks/a.md": "newest\n"}))
    said = place.place(catalog=catalog)
    assert said["unpushed"] is True and not said.get("problem") and place.remote_head() != place.head(), said
    place.git("push", "-q")
    assert place.place(unpushed=True)["unpushed"] is False
    # Nothing changed, or no answer at all: the turn goes on.
    for steps in (dict(answer=dict(changed=[], kept=["AGENTS.md"])), dict(code=1)):
        plan(**steps)
        said = place.place(catalog=catalog)
        assert said["unpushed"] is False and not said.get("problem"), said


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


def unreadable(place):
    """A branch Git cannot read for a while is not one without commits: what nobody looked through stays here."""
    before, branch = place.remote_head(), place.main / ".git/refs/heads/main"
    cut = left_mark(place.main, "cut", before, ["1"])
    leak = place.commit(place.main, "memory/token.md", SECRET)
    ask = lambda **more: request(place, "scrub", **dict(dict(masks=[SECRET], run="next", granted=["1"]), **more))
    for broken in ("not a commit\n", "1" * 40 + "\n", ""):
        branch.write_text(broken)
        said = ask(since="")
        branch.write_text(leak + "\n")
        sent = request(place, "publish")
        assert place.remote_head() == before, ("the secret went out", broken, said, sent)
        assert said["unread"] and cut.exists(), (broken, said)
    said = ask(since=leak)
    assert not said["unread"] and not cut.exists(), said
    request(place, "publish")
    assert place.remote_head() == before, "the secret went out after it was found"

    # One without commits has nothing to look through, and keeps no mark.
    empty = place.projects / "bot-new"
    place.git("init", "-q", "-b", "main", empty, cwd=place.projects)
    mark = left_mark(empty, "next", "", [])
    said = ask(main=str(empty), folder=str(empty), since="")
    assert not said["unread"] and not mark.exists(), said


def marks_out_of_sight(place):
    """Git can read a checkout, and push from it, where the runner cannot see what it noted there. Nothing goes out then."""
    before, meta = place.remote_head(), place.main / ".git"
    ask = lambda **more: request(place, "scrub", **dict(dict(masks=[SECRET], run="next", granted=["1"], since=""), **more))
    left_mark(place.main, "cut", before, ["1"])
    place.commit(place.main, "memory/token.md", SECRET)
    # A folder that can be used and not listed.
    meta.chmod(0o311)
    try:
        said, sent = ask(), request(place, "publish")
    finally:
        meta.chmod(0o755)
    assert place.remote_head() == before, ("the secret went out of a folder that cannot be listed", said, sent)
    assert said["unread"] and list(meta.glob("tico-unchecked-*-cut")), said
    # The repository can lie elsewhere, named by a file or by a link.
    apart = place.root / "apart"
    place.git("init", "-q", "--separate-git-dir", apart)
    assert meta.is_file() and list(apart.glob("tico-unchecked-*-cut"))
    for linked in (False, True):
        if linked:
            meta.unlink()
            meta.symlink_to(apart)
        sent = request(place, "publish")
        assert place.remote_head() == before, ("the secret went out of a repository that lies elsewhere", linked, sent)
        assert "not checked for secrets" in sent["notes"][0], sent
    assert not ask()["unread"] and not list(apart.glob("tico-unchecked-*-cut"))
    held = apart / "tico-held-commits"
    assert held.read_text().strip()
    # The list of what was found to hold a secret.
    held.chmod(0)
    try:
        sent = request(place, "publish")
    finally:
        held.chmod(0o600)
    assert place.remote_head() == before, ("the secret went out while the list could not be read", sent)
    # Without the secret everything goes, from there too.
    place.git("reset", "-q", "--hard", before)
    clean = place.commit(place.main, "memory/clean.md", "clean\n")
    sent = request(place, "publish")
    assert place.remote_head() == clean and sent["notes"] == [], sent


def left_mark(folder, run, since, granted):
    """What a turn that did not get to the look at its commits leaves behind."""
    name = hashlib.sha256(str(folder.resolve()).encode()).hexdigest()[:16]
    shared = folder / ".git"
    if shared.is_file():
        shared = Path(shared.read_text().split("gitdir: ")[1].strip()).parent.parent
    mark = shared / f"tico-unchecked-{name}-{run}"
    mark.write_text(json.dumps(dict(run=run, since=since, granted=granted)))
    return mark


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


def publish_at_once(place):
    """Somebody else's push lands while this one is under way, twice in a row. The remote then refuses to move its
    branch, which Git does not call a "non-fast-forward", and both sides are kept all the same."""
    place.git("checkout", "-q", "-b", "side", cwd=place.other)
    waiting = [place.remote / f"waiting-{name}" for name in ("d", "e")]
    for name, file in zip(("d", "e"), waiting):
        file.write_text(place.commit(place.other, f"memory/{name}.md", "theirs\n") + "\n")
    place.git("push", "-q", "origin", "side", cwd=place.other)
    hook = place.remote / "hooks/pre-receive"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text("#!/bin/sh\nfor next in waiting-d waiting-e; do\n"
                    "  if [ -s $next ]; then cat $next > refs/heads/main; : > $next; exit 0; fi\ndone\n")
    hook.chmod(0o755)
    place.task("t-1")
    path = place.projects / "sessions/bot-ops/t-1"
    place.commit(path, "memory/f.md", "ours\n")
    said = request(place, "publish", folder=str(path), task="t-1", closed=True)
    assert said["notes"] == [] and said["finished"] and place.remote_head() == place.head(path), said
    assert not any(file.read_text() for file in waiting), "the pushes never met"
    assert {"d.md", "e.md", "f.md"} <= set(place.git("ls-tree", "--name-only", "main:memory", cwd=place.remote).split())


def publish_trailers(place):
    place.task("t-1")
    path = place.projects / "sessions/bot-ops/t-1"
    def publish():
        return request(place, "publish", folder=str(path), task="t-1", name="Ops")
    def messages():
        return place.git("log", "--format=%B", "main", cwd=place.remote)
    place.commit(path, "first.txt", "one", "First task")
    place.commit(path, "second.txt", "two", "Already attributed\n\nTico-Run: earlier")
    said = publish()
    log = messages()
    assert log.count("Tico-Run: run-1") == 1 and log.count("Tico-Run: earlier") == 1, (said, log)
    assert "First task\n\nTico-Run: run-1" in log
    head = place.git("rev-parse", "main", cwd=place.remote)
    publish()
    assert place.git("rev-parse", "main", cwd=place.remote) == head
    place.commit(path, "third.txt", "three", "Concurrent task")
    (path / "memory/learned.md").write_text("learned\n")
    place.elsewhere("another.txt", "elsewhere")
    said = publish()
    log = messages()
    assert log.count("Tico-Run: run-1") == 3 and log.count("Tico-Run: earlier") == 1, (said, log)
    assert "Concurrent task\n\nTico-Run: run-1" in log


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
    (place.main / ".git/info/exclude").write_text("*.local\nnode_modules\n")
    (path / "mine.local").write_text("mine")
    assert ask(closed=True)["finished"] and not remove() and (path / "mine.local").exists()
    (path / "mine.local").unlink()
    # Git says nothing about an edit of a file that somebody marked as unchanged.
    place.git("update-index", "--assume-unchanged", "AGENTS.md", cwd=path)
    (path / "AGENTS.md").write_text("mine\n")
    assert not remove() and (path / "AGENTS.md").read_text() == "mine\n"
    place.git("update-index", "--no-assume-unchanged", "AGENTS.md", cwd=path)
    place.git("checkout", "-q", "AGENTS.md", cwd=path)
    # What a build made can be made again.
    (path / "node_modules").mkdir()
    (path / "node_modules/a.js").write_text("built\n")
    assert not ask()["finished"]
    # The push alone removes nothing, because the reports in it are still to be listed.
    assert ask(closed=True)["finished"] and path.exists()
    assert remove() and not path.exists() and not list(path.parent.iterdir())
    assert "tico-session/t-1" not in place.git("branch", "--list")
    # One that makes room for others may be needed again. Its commits wait on its branch, and its files beside it.
    place.task("t-2")
    path = path.with_name("t-2")
    room = lambda: request(place, "remove", folder=str(path), task="t-2", because="cap")["removed"]
    made = place.commit(path, "half.md", "half\n")
    (path / "draft.txt").write_text("draft\n")
    assert not request(place, "remove", folder=str(path), task="t-2", because="finished")["removed"] and path.exists()
    assert room() and not path.exists()
    place.task("t-2")
    assert (path / "draft.txt").read_text() == "draft\n" and place.head(path) == made
    (path / "draft.txt").unlink()
    with subprocess.Popen(["/bin/sleep", "60"], cwd=path) as sleeper:
        assert not room() and path.exists()
        sleeper.kill()
    assert room() and not path.exists()
    place.task("t-2")
    assert place.head(path) == made and (path / "half.md").exists()
    # What a removal that was cut off left is no worktree, and goes by its own name only.
    rest = path.with_name(".evicted-t-9")
    rest.mkdir()
    (rest / "a").write_text("a")
    ask = lambda folder: request(place, "remove", folder=str(folder), task=folder.name, because="rest")["removed"]
    assert not ask(path) and path.exists() and ask(rest) and not rest.exists()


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


def put_aside(place, path, task):
    """What the earlier runner did to an idle task's worktree: its work in a stash-shaped commit, under a ref."""
    git = lambda *words: place.git(*words, cwd=path)
    head, work = git("rev-parse", "HEAD"), git("stash", "create")
    extra = [name for kind in ((), ("--ignored",))
             for name in git("ls-files", "-z", "--others", *kind, "--exclude-standard").split("\0") if name]
    index = place.root / "extra-index"
    env = {**place.env, **ANA, "GIT_INDEX_FILE": str(index)}
    subprocess.run(["/usr/bin/git", "add", "-f", "--", *extra], cwd=path, env=env, check=True, timeout=30)
    tree = subprocess.run(["/usr/bin/git", "write-tree"], cwd=path, env=env, check=True, capture_output=True, text=True,
                          timeout=30).stdout.strip()
    index.unlink()
    third = git("commit-tree", tree, "-m", "Untracked session files")
    work = git("commit-tree", work + "^{tree}", "-p", head, "-p", work + "^2", "-p", third, "-m", "Idle session backup")
    git("update-ref", "refs/worktree/tico-evicting", work)
    git("update-ref", f"refs/tico/session-wip/{task}", work, "")
    return work


def earlier_work(place):
    """Work the earlier runner put aside comes back once, and never over anything newer."""
    path = place.projects / "sessions/bot-ops/t-1"
    wip, kept = "refs/tico/session-wip/t-1", "refs/tico/session-recovery/t-1"
    ref = lambda name: place.git("rev-parse", "--verify", "--quiet", name, check=False)
    place.commit(place.main, ".gitignore", "*.private\n")
    place.commit(place.main, "old.md", "old\n")
    place.git("push", "-q")
    place.task("t-1")
    place.commit(path, "done.md", "done\n")
    head = place.head(path)
    own = Path(place.git("rev-parse", "--absolute-git-dir", cwd=path))
    texts = {"done.md": "done\n", "memory/state.md": "half\n", "staged.md": "staged and more\n",
             "new folder/dr\u00e4ft.md": "draft\n", "notes.private": "ignored\n"}

    def fill():
        (path / "new folder").mkdir()
        (path / "staged.md").write_text("staged\n")
        place.git("add", "staged.md", cwd=path)
        for name, text in texts.items():
            (path / name).write_text(text)
        (path / "old.md").unlink()

    def whole():
        assert {name: (path / name).read_text() for name in texts} == texts
        assert not (path / "old.md").exists() and place.git("show", ":staged.md", cwd=path) == "staged"
        assert not ref(wip) and not ref(kept) and not (own / "tico-restoring").exists()

    def clean():
        place.git("reset", "-q", "--hard", cwd=path)
        place.git("clean", "-qfdx", cwd=path)

    # It stopped before it took the folder away: all of the work is still there.
    fill()
    put_aside(place, path, "t-1")
    said = place.task("t-1")
    whole()
    assert "kept in Git" not in said["session_problem"], said

    # The usual case: the folder is gone and the next turn makes it again.
    sha = put_aside(place, path, "t-1")
    place.git("worktree", "remove", "--force", path)
    said = place.task("t-1")
    whole()
    assert any("put back the unsaved work" in note for note in said["notes"]), said
    assert "kept in Git" not in said["session_problem"], said

    # Cut off half way: some files are back, Git's lock is held and the note is there. It starts over.
    def cut_off():
        clean()
        place.git("update-ref", wip, sha)
        (own / "tico-restoring").write_text(f"{sha} {head}")
        (own / "index.lock").write_text("")
        for name in ("memory/state.md", "notes.private"):
            (path / name).write_text(texts[name])
        (path / "old.md").unlink()

    cut_off()
    place.task("t-1")
    whole()
    assert not (own / "index.lock").exists()

    # The same, but a file was cut in half or changed since. It stays, the saved work stays, and the bot hears of it.
    for name in ("memory/state.md", "notes.private", "mine.md"):
        cut_off()
        (path / name).write_text("newer\n")
        said = place.task("t-1")
        assert (path / name).read_text() == "newer\n" and not (path / "staged.md").exists(), said
        assert not ref(wip) and ref(kept) == sha and kept in said["session_problem"], said
        # It is told until it settled that, and the work is not put back behind its back.
        clean()
        said = place.task("t-1")
        assert kept in said["session_problem"] and not (path / "staged.md").exists(), said
        place.git("update-ref", "-d", kept)
        assert place.task("t-1")["session_problem"] == ""

    # Whole, but the runner ended before it took its note away: the bot's files are not reset.
    (own / "tico-restoring").write_text(f"{sha} {head}")
    (path / "memory/state.md").write_text("half\n")
    place.task("t-1")
    assert (path / "memory/state.md").read_text() == "half\n" and not (own / "tico-restoring").exists()

    # The folder has newer files: an open change, a new file, or one that Git ignores.
    for name in ("done.md", "mine.md", "notes.private"):
        clean()
        place.git("update-ref", wip, sha)
        (path / name).write_text("newer\n")
        said = place.task("t-1")
        assert (path / name).read_text() == "newer\n" and not (path / "staged.md").exists(), said
        assert not ref(wip) and ref(kept) == sha and "newer changes" in said["session_problem"], said
        place.git("update-ref", "-d", kept)

    # It meets a commit made since on the same lines. Both stay.
    clean()
    place.commit(path, "memory/state.md", "committed since\n")
    place.git("update-ref", wip, sha)
    said = place.task("t-1")
    assert place.git("show", "HEAD:memory/state.md", cwd=path) == "committed since", said
    assert not ref(wip) and ref(kept) == sha and "does not fit" in said["session_problem"], said


def held_in(place, path):
    """All that a worktree holds and its commit does not: each file with its kind, and what is staged."""
    files = {}
    for folder, folders, names in os.walk(path):
        for name in [*names, *(name for name in folders if (Path(folder) / name).is_symlink())]:
            file = Path(folder) / name
            if file != path / ".git" and "node_modules" not in file.parts:
                files[str(file.relative_to(path))] = (
                    os.readlink(file) if file.is_symlink() else (file.read_bytes(), bool(file.stat().st_mode & 0o100)))
    look = lambda *words: place.git(*words, cwd=path)
    return files, look("ls-files", "--stage"), look("status", "--porcelain", "--untracked-files=all"), place.head(path)


def cut_down(child):
    """Kills a process with its Git. One that ended just now is refused by macOS, and the wait after this tells."""
    try:
        os.killpg(child.pid, signal.SIGKILL)
    except PermissionError:
        if sys.platform != "darwin":
            raise


def make_room(place):
    """A worktree with unsaved work makes room, and its task gets back every file, also when that is cut off anywhere."""
    root = place.projects / "sessions/bot-ops"
    path = root / "t-1"
    refs = lambda: place.git("for-each-ref", "--format=%(refname)", "refs/tico")
    saved = lambda: place.git("rev-parse", "--verify", "--quiet", "refs/tico/session-wip/t-1", check=False)
    for name in ("edited", "staged-and-edited", "gone", "gone-staged", "unfollowed", "program", "moved", "became-folder"):
        (place.main / f"{name}.md").write_text(f"{name}\n" * 5)
    (place.main / "became-file").mkdir()
    (place.main / "became-file/in.md").write_text("in\n")
    place.commit(place.main, ".gitignore", "*.private\nnode_modules/\n")
    place.git("push", "-q")
    place.task("t-1")
    own = Path(place.git("rev-parse", "--absolute-git-dir", cwd=path))
    git = lambda *words: place.git(*words, cwd=path)

    def fill():
        place.commit(path, "only.md", "a commit that no remote has\n")
        (path / "edited.md").write_text("half\n")
        (path / "staged-and-edited.md").write_text("staged\n")
        (path / "new-staged.md").write_text("staged\n")
        (path / "staged-and-gone.md").write_text("staged\n")
        git("add", "staged-and-edited.md", "new-staged.md", "staged-and-gone.md")
        (path / "staged-and-edited.md").write_text("staged and more\n")
        (path / "staged-and-gone.md").unlink(), (path / "gone.md").unlink(), (path / "became-folder.md").unlink()
        git("rm", "-q", "gone-staged.md")
        git("rm", "-q", "--cached", "unfollowed.md")
        (path / "unfollowed.md").write_text("and changed\n")
        git("mv", "moved.md", "moved here.md")
        (path / "program.md").chmod(0o755)
        (path / "became-folder.md").mkdir()
        (path / "became-folder.md/inside.md").write_text("inside\n")
        (path / "became-file/in.md").unlink(), (path / "became-file").rmdir()
        (path / "became-file").write_text("a file now\n")
        (path / "new folder").mkdir()
        (path / "new folder/dr\u00e4ft \"one\"\nof two.md").write_text("draft\n")
        (path / "-n").write_bytes(b"\x00\xff\r\n")
        (path / "empty").write_text("")
        (path / "tool").write_text("#!/bin/sh\n")
        (path / "tool").chmod(0o755)
        (path / "link").symlink_to("nowhere at all")
        (path / "notes.private").write_text("ignored\n")
        (path / "node_modules").mkdir()
        (path / "node_modules/built.js").write_text("made again\n")

    fill()
    whole = held_in(place, path)
    clear = lambda **more: request(place, "remove", folder=str(path), task="t-1", because="cap", **more)

    def back(what):
        said = place.task("t-1")
        assert not said.get("problem") and "kept in Git" not in said["session_problem"], (what, said)
        assert held_in(place, path) == whole and refs() == "", (what, said, refs())

    # Nothing of it is written anywhere but in this computer's own Git.
    said = clear()
    assert said["removed"] and not list(root.iterdir()) and saved(), said
    kept = place.git("ls-tree", "-r", "--name-only", saved() + "^3").splitlines()
    assert "notes.private" in kept and not any("node_modules" in name for name in kept), kept
    back("the usual case")
    assert not (path / "node_modules").exists() and "session-wip" not in place.git("ls-remote", place.remote)

    # The computer goes down after each step: the copy, the mark, the reference, the move, Git's own record.
    for cut in range(1, 6):
        for then in ("turn", "sweep", "newer", "newer and sweep"):
            what = (cut, then)
            assert not clear(cut=cut)["removed"], what
            moved = cut > 3
            assert path.exists() != moved and (not moved or saved()), what
            if moved:
                # Half of the parked folder is gone already.
                parked = root / ".evicted-t-1"
                (parked / "edited.md").unlink(), (parked / ".git").unlink()
                if "sweep" in then:
                    assert request(place, "remove", folder=str(parked), task=parked.name, because="rest")["removed"], what
            else:
                assert held_in(place, path) == whole, what
                # A lock is left where Git was killed in the middle of the step.
                for lock in (own / "tico-keep.index.lock", own / "refs/worktree/tico-evicting.lock",
                             place.main / ".git/refs/tico/session-wip/t-1.lock"):
                    lock.parent.mkdir(parents=True, exist_ok=True)
                    lock.write_text("")
                if "newer" in then:
                    (path / "edited.md").write_text(f"newer {cut}\n")
                    (path / "-n").unlink()
                    whole = held_in(place, path)
                if "sweep" in then:
                    assert clear()["removed"] and saved(), what
            back(what)
            (path / "-n").write_text("again\n")
            whole = held_in(place, path)

    # Killed for real, with its Git, at forty moments from the start to after the end.
    began = time.monotonic()
    assert clear()["removed"]
    lasts = time.monotonic() - began
    back("timed")
    body = json.dumps(dict(what="remove", main=str(place.main), folder=str(path), bot="ops", id="run-1", task="t-1", because="cap"))
    ended = dict(whole=0, moved=0)
    for moment in range(40):
        child = subprocess.Popen([RUNNER, "folder"], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, env=place.env, cwd="/",
                                 text=True, start_new_session=True)
        child.stdin.write(body)
        child.stdin.close()
        try:
            child.wait(lasts * 1.1 * moment / 40)
        except subprocess.TimeoutExpired:
            cut_down(child)
        child.wait(20)
        ended["whole" if path.exists() else "moved"] += 1
        assert saved() if not path.exists() else held_in(place, path) == whole, moment
        back(("killed", moment, moment / 40))
    print("       killed with the folder", ended)
    assert ended["whole"], ended

    # The same while the work is put back. It starts over, or all of it stays in Git and the bot is told where.
    ended = dict(whole=0, kept=0, unfinished=0)
    assert clear()["removed"]
    began = time.monotonic()
    back("timed")
    lasts = time.monotonic() - began
    for moment in range(40):
        assert clear()["removed"], moment
        sha = saved()
        body = json.dumps(dict(what="place", main=str(place.main), bot="ops", task="t-1", projects=str(place.projects), refresh=True))
        child = subprocess.Popen([RUNNER, "folder"], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, env=place.env, cwd="/",
                                 text=True, start_new_session=True)
        child.stdin.write(body)
        child.stdin.close()
        try:
            child.wait(lasts * 1.1 * moment / 40)
        except subprocess.TimeoutExpired:
            cut_down(child)
        child.wait(20)
        said = place.task("t-1")
        if said.get("problem"):
            # Git was killed while it made the worktree, which a person has to look at. The work was not touched yet.
            assert saved() == sha and ("never finished" in said["problem"] or "left locked" in said["problem"]), (moment, said)
            ended["unfinished"] += 1
            place.git("worktree", "unlock", path)
            place.git("worktree", "remove", "--force", path)
            said = place.task("t-1")
        if refs():
            assert refs() == "refs/tico/session-recovery/t-1" and refs() in said["session_problem"], (moment, said, refs())
            assert place.git("rev-parse", refs()) == sha, moment
            ended["kept"] += 1
            git("reset", "-q", "--hard")
            git("clean", "-qfdx")
            git("stash", "apply", "-q", "--index", sha)
            place.git("update-ref", "-d", refs())
        else:
            ended["whole"] += 1
        assert held_in(place, path) == whole, (moment, said)
    print("       killed while it was put back", ended)

    # What Git would not give back as it is keeps the worktree, and nothing is left behind in Git.
    def stays(why):
        before = held_in(place, path)
        said = clear()
        assert not said["removed"] and why in said["notes"][0] and held_in(place, path) == before, (why, said)

    (path / "key.private").write_text("only for its owner\n")
    (path / "key.private").chmod(0o600)
    stays("only its owner may read")
    (path / "key.private").unlink()
    git("init", "-q", "inner")
    (path / "inner/draft.md").write_text("in a repository of its own\n")
    stays("another repository")
    shutil.rmtree(path / "inner")
    (place.main / ".git/info/attributes").write_text("*.win text eol=lf\n")
    (path / "lines.win").write_bytes(b"one\r\ntwo\r\n")
    stays("as it is")
    (path / "lines.win").unlink()
    assert refs() == ""
    place.git("update-ref", "refs/tico/session-recovery/t-1", place.head(path))
    stays("earlier work")
    place.git("update-ref", "-d", "refs/tico/session-recovery/t-1")
    git("checkout", "-q", "--detach")
    stays("nowhere else")
    git("checkout", "-q", "tico-session/t-1")

    # Thirty tasks with unsaved work, and a new one still gets its own folder. Each of them finds its draft again.
    for number in range(2, 31):
        assert not place.task(f"t-{number}").get("problem")
        (root / f"t-{number}/draft.md").write_text(f"draft {number}\n")
        os.utime(root / f"t-{number}", (1700000000 + number,) * 2)
        os.utime(place.main / f".git/worktrees/t-{number}", (1700000000 + number,) * 2)
    said = place.task("t-31")
    assert not said.get("problem") and (root / "t-31/AGENTS.md").exists() and not (root / "t-2").exists(), said
    said = place.task("t-2")
    assert (root / "t-2/draft.md").read_text() == "draft 2\n" and not (root / "t-3").exists(), said
    place.task("t-3")
    assert (root / "t-3/draft.md").read_text() == "draft 3\n" and len(list(root.iterdir())) == 30


def heal(place):
    """A folder without its instructions moves forward, or a new clone takes its place and the old one stays."""
    aside = lambda: sorted(place.projects.glob("bot-ops.set-aside-*"))
    part = place.projects / ".bot-ops.part"
    ask = lambda url=None: place.ask("heal", url=str(url or place.remote))
    place.git("rm", "-q", "AGENTS.md")
    place.git("commit", "-qm", "Lose the instructions")
    place.git("push", "-q")
    # The remote lost it too, so a new clone would help nobody.
    (place.main / "draft.md").write_text("unsaved\n")
    said = ask()
    assert "no AGENTS.md either" in said["problem"] and aside() == [] and (place.main / "draft.md").exists(), said

    # The remote has it again: the folder moves forward and keeps its draft.
    place.elsewhere("AGENTS.md", "# Back\n")
    said = ask()
    assert said["problem"] == "" and (place.main / "AGENTS.md").read_text() == "# Back\n", said
    assert (place.main / "draft.md").read_text() == "unsaved\n" and aside() == [], said

    # It cannot move forward: a commit of its own, with an open change and a file Git ignores.
    (place.main / ".git/info/exclude").write_text("*.private\n")
    place.git("rm", "-q", "AGENTS.md")
    place.git("commit", "-qm", "Lose it here")
    ours = place.head()
    (place.main / "memory/state.md").write_text("unsaved\n")
    (place.main / "notes.private").write_text("ignored\n")
    place.elsewhere("later.md", "later\n")

    # Whatever else hangs on this folder keeps it.
    tree = place.projects / "sessions/bot-ops/t-1"
    place.git("worktree", "add", "-q", "-b", "tico-session/t-1", tree)
    said = ask()
    assert "task worktrees" in said["problem"] and str(tree) in said["problem"] and aside() == [], said
    place.git("worktree", "remove", tree)
    for name in ("session-wip", "session-recovery"):
        place.git("update-ref", f"refs/tico/{name}/t-1", "HEAD")
        said = ask()
        assert "saved work of a task" in said["problem"] and aside() == [], said
        place.git("update-ref", "-d", f"refs/tico/{name}/t-1")
    # So does a new clone that fails, or a remote that cannot be read now.
    said = ask(place.root / "gone.git")
    assert "new clone of it failed" in said["problem"] and aside() == [], said
    place.git("remote", "set-url", "origin", place.root / "gone.git")
    said = ask()
    assert "fetch failed" in said["problem"] and aside() == [], said
    place.git("remote", "set-url", "origin", place.remote)
    assert place.head() == ours and not part.exists()

    # What a killed attempt left is made again.
    part.mkdir()
    (part / "half").write_text("half")
    said = ask()
    assert said["problem"] == "" and (place.main / "AGENTS.md").read_text() == "# Back\n", said
    assert place.head() == place.remote_head() and not (place.main / "half").exists() and not part.exists()
    old, = aside()
    assert str(old) in said["notes"][0] and place.head(old) == ours, said
    for name, text in (("memory/state.md", "unsaved\n"), ("draft.md", "unsaved\n"), ("notes.private", "ignored\n")):
        assert (old / name).read_text() == text
    # The next turn works in the new folder, and nothing is replaced twice.
    assert place.place()["notes"] == [] and ask()["problem"] == "" and aside() == [old]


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


def install_boundary(place):
    """Never update Tico as a bot, including through aliases or shared refs."""
    install = place.main
    place.env["TICO_ROOT"] = str(install)
    before = place.head()
    place.elsewhere("new.txt", "should not be pulled")
    alias = place.root / "install-alias"
    alias.symlink_to(install, target_is_directory=True)
    linked = place.root / "elsewhere"
    place.git("worktree", "add", "-q", "--detach", linked, "HEAD")
    for path in (install, alias, install / "memory"):
        reply = place.ask("place", folder=path, refresh=True)
        assert reply["kind"] == "installation" and "inside the Tico install" in reply["problem"], reply
    for path in (linked, linked / "memory"):
        reply = place.ask("place", folder=path)
        assert "shares Git metadata" in reply["problem"], reply
    for verb in ("clone", "heal", "behind", "remove", "publish", "scrub"):
        reply = place.ask(verb, folder=alias / "new" / "bot", url=str(place.remote))
        assert reply["kind"] == "installation", (verb, reply)
    assert not (install / "new").exists()
    assert place.head() == before and not (install / "new.txt").exists()
    assert not (install / ".git" / "tico-lock").exists()
    # A separate clone of the identical repository has independent refs.
    independent = place.root / "bot-ops-other"
    place.git("clone", "-q", install, independent, cwd=place.root)
    assert place.ask("place", folder=independent)["head"] == before
    for verb in ("place", "scrub"):
        reply = place.ask(verb, folder=independent, checkouts=[str(linked)])
        assert reply["kind"] == "installation" and reply["unread"] is True, reply
    # The installation itself can be a linked checkout.
    place.env["TICO_ROOT"] = str(linked)
    assert "shares Git metadata" in place.place()["problem"]
    # A bad config on either side must not be mistaken for an unrelated repo.
    for repo in (independent, install):
        config = repo / ".git/config"
        original = config.read_bytes()
        try:
            config.write_text("[broken\n")
            reply = place.ask("place", folder=independent)
            assert "Cannot check repository identity" in reply["problem"], reply
        finally:
            config.write_bytes(original)


def main():
    failed = []
    for case in (install_boundary, pull, earlier_fetch, shared, beside, private_copy, task_trees, spare_trees, instructions, template, scrub, unreadable, marks_out_of_sight, publish, publish_at_once, publish_task, publish_trailers, clone, earlier_work, make_room, heal, killed, full_disk):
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
