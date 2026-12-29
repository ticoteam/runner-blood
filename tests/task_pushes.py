"""Managed push attribution. Only this test driver can reach the temporary bare peer."""

from contextlib import closing
import json
import sqlite3
import subprocess
import time

import integration
from worktrees import ENV, NAME, git, invoke

KEY = "fixture__project"
MINE = f"tasks/mine/{KEY}"
THEIRS = f"tasks/theirs/{KEY}"
BRANCH = f"task/mine/{KEY}"
IDENTITY = ["-c", "user.name=Fixture Driver", "-c", "user.email=fixture@example.invalid"]


def local(root, cwd, *args, age=0):
    bare = root / "peer.git"
    assert bare.is_dir() and bare.resolve().parent == root.resolve()
    assert cwd.resolve().is_relative_to(root.resolve())
    env = dict(ENV, GIT_ALLOW_PROTOCOL="file")
    if age:
        env["GIT_COMMITTER_DATE"] = f"@{int(time.time()) - age} +0000"
    subprocess.run(["/usr/bin/git", *IDENTITY, "-c", "maintenance.auto=false", "-c", "gc.auto=0",
                    "-c", f"remote.origin.url={bare}",
                    "-c", "remote.origin.fetch=+refs/heads/*:refs/remotes/origin/*", *args],
                   cwd=cwd, env=env, timeout=10, check=True, capture_output=True)


def commit_and_push(root, tree, label, age=0):
    git(tree, *IDENTITY, "commit", "-q", "--allow-empty", "-m", label)
    local(root, tree, "push", "-q", "origin", "HEAD", age=age)
    branch = git(tree, "symbolic-ref", "--short", "HEAD")
    assert git(root / "peer.git", "rev-parse", branch) == git(tree, "rev-parse", "HEAD")
    entry = git(tree, "reflog", "show", "-1", "--date=unix", "--format=%gd%x09%gs", "origin/" + branch)
    selector, subject = entry.split("\t")
    assert subject == "update by push"
    if age:
        stamp = int(selector.rsplit("@{", 1)[1].rstrip("}"))
        assert abs(stamp - (time.time() - age)) < 30, "the push must use the fixture clock"


def sibling_and_fetch(root):
    mine, theirs = root / MINE, root / THEIRS
    commit_and_push(root, theirs, "sibling")
    local(root, theirs, "push", "-q", "origin", "HEAD:refs/heads/main")
    assert git(mine, "reflog", "show", "-1", "--format=%gs", "origin/main") == "update by push"

    # An independent clone advances the active branch. Only the peer pushed.
    seed = root / "seed"
    git(root, "init", "-q", "--template=", "--initial-branch=main", "seed")
    local(root, seed, "fetch", "-q", "origin")
    git(seed, "checkout", "-q", "--no-track", "-b", BRANCH, "origin/main")
    commit_and_push(root, seed, "outside")
    local(root, mine, "fetch", "-q", "origin")
    tracking = "origin/" + BRANCH
    assert git(mine, "rev-parse", tracking) == git(seed, "rev-parse", "HEAD")
    assert git(mine, "reflog", "show", "-1", "--format=%gs", tracking).startswith("fetch ")
    git(mine, *IDENTITY, "merge", "-q", "--ff-only", tracking)


def wait_for(process, check, stage):
    deadline = time.monotonic() + 15
    while not check():
        assert process.poll() is None and time.monotonic() < deadline, stage
        time.sleep(.01)


def indexed_state(root, first, pending):
    # Use the expression index for a real managed receipt, including at
    # the crash boundary where recovery is still owed.
    with closing(sqlite3.connect((root / "runner.sqlite").as_uri() + "?mode=ro", uri=True)) as db:
        assert db.execute("PRAGMA journal_mode").fetchone() == ("wal",)
        assert db.execute("PRAGMA index_xinfo(attempts_unfinished)").fetchone()[1] == -2
        live = db.execute("SELECT id FROM attempts INDEXED BY attempts_unfinished "
                          "WHERE phase NOT IN ('synced','historical')").fetchall()
        assert live == ([("a1",)] if pending else [])
        saved, phase = db.execute("SELECT completion,phase FROM attempts WHERE id='a1'").fetchone()
        assert (phase == "synced") == (not pending)
        assert first == ("complete:a1", saved.encode())
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)


def exercise(case):
    with integration.fixture(["synthetic"], mode="resume") as hub:
        root = hub.root
        invoke(root, "sync")
        invoke(root, "add", "theirs")
        git(root, "init", "-q", "--bare", "--template=", "--initial-branch=main", "peer.git")
        config = root / "runner.json"
        config.write_text(json.dumps(dict(json.loads(config.read_text()), synthetic=dict(follow=True, follow_ms=50))))
        base = root / "repos" / KEY
        original_config = (base / ".git/config").read_bytes()
        # Hold the actual managed Pi prompt open while the driver runs Git.
        fake = root / "fake-provider"
        fake.write_text(fake.read_text().replace('    text = frame["message"]',
            '    open("opened", "x").close()\n    wait_for_marker("finish")\n    text = "synthetic"'))
        mine = root / MINE
        initial = case != "enable"
        enabled = initial
        flags, listings, lost = [], [], []
        restarted = False
        resume_flags = 0
        accepted = []
        hub.completion_bytes = []
        original = hub.handle

        def handle(path, data, key):
            if path.startswith("runners/desired?"):
                flags.append(enabled)
                return 200, dict(features=dict(run_pushes=enabled))
            if path == "runners/me/worktrees":
                listings.append(True)
                if case == "unavailable":
                    return 503, {}
                rows = [dict(owner="bot:fixture", task_id="mine", path=MINE),
                        dict(owner="bot:other", task_id="mine", path=THEIRS),
                        dict(owner="bot:fixture", task_id="theirs", path=THEIRS)]
                if case == "listed":
                    # The only matching path comes from the fresh listing, past
                    # the ordinary 64 KiB reply limit for asynchronous requests.
                    rows[:0] = [dict(owner="bot:other", task_id=f"other-{i}", path=THEIRS,
                                    detail_json=dict(summary="x" * 800)) for i in range(96)]
                    assert len(json.dumps(rows)) > 65536
                return 200, dict(worktrees=rows)
            status, answer = original(path, data, key)
            if path == "runners/assignments":
                answer[0]["fixture_repository"] = NAME
            if path == "jobs/claim" and answer.get("attempt"):
                a = answer["attempt"]
                a.update(task=dict(id="mine"), fixture_repository=NAME, worktrees=[dict(path=MINE)] * 2)
                if case == "listed":
                    a["worktrees"] = []
                if case == "hostless":
                    a["worktrees"] = [dict(path=THEIRS)]
                    # Gateway requires isolation. A tool lease accepts any valid scope.
                    a["fixture_services"] = [dict(op="relay", scope="task", service="gateway", verb="lend")]
            if path == "attempts/a1/complete" and case in ("lost", "restart"):
                if len(hub.completion_bytes) == 1:
                    return None, {}
                # Keep the receipt pending until both changes precede the
                # accepted retry. A slow discovery cannot weaken this test.
                if case == "lost" and (not lost or flags.count(False) < 2):
                    return 503, {}
                if case == "restart" and (not restarted or len(flags) < resume_flags + 2):
                    return 503, {}
            if path == "attempts/a1/complete":
                # The fixture records the receipt even if its reply is lost.
                # Count only the response we actually allow to acknowledge it.
                assert status == 200
                accepted.append(len(hub.completion_bytes))
            return status, answer

        def lost_reply(path):
            nonlocal enabled
            assert path == "attempts/a1/complete"
            enabled = False
            if case == "lost":
                commit_and_push(root, mine, "after-completion")
            lost.append(True)

        hub.handle = handle
        hub.lost_reply = lost_reply
        if case == "hostless":
            # A visible qualifying row even though service preparation will fail.
            commit_and_push(root, root / THEIRS, "no-host", age=-3600)
            integration.run(hub)
            assert not hub.starts and not listings
            assert not (mine / "launches").exists()
        else:
            with subprocess.Popen([integration.RUNNER, "run"], **hub.options) as process:
                try:
                    wait_for(process, (mine / "opened").exists, "provider prompt")
                    assert flags and flags[0] == initial
                    if case in ("sibling", "lost"):
                        sibling_and_fetch(root)
                    if case not in ("sibling", "empty"):
                        for label in ("one", "two"):
                            commit_and_push(root, mine, label, age=3600 if case == "cutoff" else 0)
                    if case in ("enable", "disable"):
                        enabled = case == "enable"
                        # Two fresh reads imply the runner consumed the first.
                        wait_for(process, lambda: flags.count(enabled) >= 2, "discovery")
                    (mine / "finish").touch()
                    if case == "restart":
                        wait_for(process, lambda: bool(lost), "lost completion")
                        process.kill()
                        process.wait(timeout=5)
                        indexed_state(root, hub.completion_bytes[0], pending=True)
                        commit_and_push(root, mine, "after-crash")
                        copies = len(hub.completion_bytes)
                        resume_flags = len(flags)
                        restarted = True
                        integration.run(hub)
                        assert len(hub.completion_bytes) > copies
                    else:
                        assert process.wait(timeout=25) == 0
                finally:
                    print(case, "discovery", len(flags), "enabled", sum(flags),
                          "listings", len(listings), "started", len(hub.starts),
                          "completions", len(hub.completion_bytes), "accepted", len(accepted), flush=True)
                    if process.poll() is None:
                        process.terminate()
            assert len(hub.starts) == 1 and (mine / "launches").read_text() == "started\n"
            assert len(listings) == int(case != "disable"), (case, len(listings))
        assert (base / ".git/config").read_bytes() == original_config
        result = hub.completions["a1"]
        assert result["outcome"] == ("failed" if case == "hostless" else "completed")
        if case in ("hostless", "disable", "sibling", "empty", "cutoff"):
            assert "pushes" not in result, case
        else:
            assert result["pushes"] == [dict(path=MINE, count=2)], case
        indexed_state(root, hub.completion_bytes[0], pending=False)
        assert accepted == [len(hub.completion_bytes)], case
        assert len(set(hub.completion_bytes)) == 1
        if case not in ("lost", "restart"):
            assert len(hub.completion_bytes) == 1
        else:
            assert len(hub.completion_bytes) >= 2 and lost == [True] and not flags[-1]
            assert git(mine, "reflog", "show", "--format=%gs", "origin/" + BRANCH).splitlines().count(
                "update by push") == 3
        print("PASS managed push attribution", case, flush=True)


if __name__ == "__main__":
    for scenario in ("empty", "sibling", "lost", "restart", "listed", "unavailable", "cutoff", "disable", "enable", "hostless"):
        print("Checking managed push attribution", scenario, flush=True)
        exercise(scenario)
