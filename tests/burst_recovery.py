"""Burst recovery with a private local mirror, SQLite receipts and a loopback hub."""

import json
import sqlite3
import subprocess
import sys
from contextlib import closing

from integration import fixture, run
from worktrees import NAME, git, invoke


def cache_probe(root):
    # The child host sets HOME to its working directory. Observe the system
    # Python's behavior in a separate empty fixture, outside all Git trees.
    for mode in ([], ["-B"]):
        scratch = root / ("python-no-bytecode" if mode else "python-default")
        scratch.mkdir()
        result = subprocess.run(
            ["/usr/bin/python3", *mode, "-c", "import json, os, subprocess, sys, time"],
            cwd=scratch, env={"HOME": ".", "PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"},
            capture_output=True, timeout=10,
        )
        assert result.returncode == 0, ("python probe", result.returncode)
        print("burst cache probe", {"bytecode_disabled": bool(mode), "created_files": any(scratch.iterdir()),
                                    "python_cache": (scratch / "Library/Caches/com.apple.python").exists()},
              flush=True)


def publication_report(root, main, mirror, original):
    # Emit only fixed stage labels and booleans. Neither child output nor
    # Git paths, contents, configuration, or object IDs belong in the log.
    stage = root / "provider-stage"
    value = stage.read_text() if stage.is_file() else "not_started"
    result = {"provider": value if value in ("not_started", "edit", "commit", "git_error",
                                            "git_timeout", "committed") else "unknown",
              "launches": (main / "launches").exists(),
              "python_cache": (main / "Library/Caches/com.apple.python").exists(),
              "index_locked": (main / ".git/index.lock").exists()}
    try:
        state = git(main, "status", "--porcelain", "--untracked-files=normal").splitlines()
        local = git(main, "rev-parse", "HEAD")
        remote = git(mirror, "rev-parse", "HEAD")
        result.update(local_changed=local != original, mirror_changed=remote != original,
                      equal_heads=local == remote, clean=not state,
                      fixture_changed=any(line.endswith(" fixture.txt") for line in state),
                      untracked=any(line.startswith("??") for line in state),
                      library_untracked="?? Library/" in state,
                      counter_untracked="?? launches" in state)
    except (OSError, subprocess.SubprocessError):
        result["inspection_failed"] = True
    return result


def burst_turns():
    # The first two turns contend for one main checkout. The provider's
    # launch counter is ignored by Git so clean work remains publishable.
    with fixture(["publish", "edit", "local", "mismatch", "changed", "missing", "unassigned", "invalid"]) as hub:
        if sys.platform == "darwin":
            cache_probe(hub.root)
        normal = hub.handle
        published = invoke(hub.root, "sync")["head"]
        main = hub.root / "repos/fixture__project"
        mirror = hub.root / "mirrors/fixture__project.git"
        pending = hub.root / "repos/fixture__pending"
        changed = hub.root / "repos/fixture__changed"
        old = invoke(hub.root, "sync", name="fixture/pending")["head"]
        invoke(hub.root, "sync", name="fixture/changed")
        invoke(hub.root, "sync", name="fixture/invalid")
        (pending / "fixture.txt").write_text("held")
        git(pending, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
            "commit", "-am", "interrupted")
        (main / ".git/info").mkdir(exist_ok=True)
        (main / ".git/info/exclude").write_text("launches\n")
        provider = hub.root / "fake-provider"
        script = provider.read_text()
        assert script.startswith("#!/usr/bin/python3\n") and script.count('    if text == "wait":') == 1
        script = script.replace("#!/usr/bin/python3\n", "#!/usr/bin/python3 -B\n", 1)
        provider.write_text(script.replace('    if text == "wait":', '''
    if text == "publish":
        import subprocess
        def mark(stage):
            with open(os.path.join(os.path.dirname(__file__), "provider-stage"), "w") as output:
                output.write(stage)
        mark("edit")
        with open("fixture.txt", "w") as note:
            note.write("published turn")
        mark("commit")
        try:
            subprocess.run(["/usr/bin/git", "-c", "maintenance.auto=false", "-c", "gc.auto=0",
                            "commit", "-am", "completed"], capture_output=True, timeout=10, check=True,
                           env={"PATH": "/usr/bin:/bin", "HOME": "/dev/null", "LC_ALL": "C",
                                "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1",
                                "GIT_ATTR_NOSYSTEM": "1", "GIT_ALLOW_PROTOCOL": "", "GIT_TERMINAL_PROMPT": "0",
                                "GIT_NO_REPLACE_OBJECTS": "1", "GIT_OPTIONAL_LOCKS": "0",
                                "GIT_AUTHOR_NAME": "Fixture", "GIT_COMMITTER_NAME": "Fixture",
                                "GIT_AUTHOR_EMAIL": "fixture@example.invalid",
                                "GIT_COMMITTER_EMAIL": "fixture@example.invalid"})
        except subprocess.TimeoutExpired:
            mark("git_timeout")
            raise
        except (OSError, subprocess.CalledProcessError):
            mark("git_error")
            raise
        mark("committed")
    if text == "edit":
        with open("draft", "w") as note:
            note.write("unpublished turn")
    if text == "wait":'''))
        assignments = [dict(bot="alias", fixture_repository="fixture/pending")]
        for index, repository in enumerate([NAME, NAME, "fixture/pending", NAME, "fixture/changed", NAME], 1):
            assignments.append(dict(bot=f"bot{index}", runner_id="test", config=dict(harness="pi"),
                                    burst_guest=True, burst_preparation=f"ticket-{index}",
                                    fixture_repository=repository, repository=repository))
        assignments.append(dict(bot="bot8", runner_id="test", config=dict(harness="pi"), manifest=dict(name="wrong"),
                                burst_guest=True, burst_preparation="ticket-8", fixture_repository="fixture/invalid"))
        reports = []

        def handle(path, data, key):
            status, reply = normal(path, data, key)
            if path == "runners/assignments":
                reply.extend(assignments)
            if path == "runners/heartbeat":
                reports.append(data["readiness"]["bots"])
            if path == "jobs/claim" and reply["attempt"]:
                a = reply["attempt"]
                if a["id"] != "a6":
                    a["burst_repository"] = {"a3": "fixture/pending", "a4": "fixture/other",
                                             "a5": "fixture/changed", "a8": "fixture/invalid"}.get(a["id"], NAME)
            if path == "attempts/a2/started":
                assert hub.completions["a1"]["outcome"] == "completed"
                assert git(mirror, "show", "main:fixture.txt") == "published turn"
            if path == "attempts/a5/started":
                (changed / "draft").write_text("changed after admission")
            return status, reply

        hub.handle = handle
        run(hub)
        assert reports[0]["bot1"]["burst_preparation"] == "ticket-1"
        assert reports[0]["bot1"]["published"]
        assert not reports[0]["bot3"]["ready"] and not reports[0]["bot3"]["published"]
        assert "burst_preparation" not in reports[0]["bot3"]
        assert "burst_preparation" not in reports[0]["bot8"] and not reports[0]["bot8"]["configuration_valid"]
        assert set(hub.starts) == {"a1", "a2", "a5"}, (
            hub.claims, sorted(hub.starts),
            publication_report(hub.root, main, mirror, published),
            {aid: (row["outcome"], row.get("burst_checkout")) for aid, row in hub.completions.items()})
        assert hub.completions["a1"]["outcome"] == "completed"
        assert "burst_checkout" not in hub.completions["a1"]
        assert git(mirror, "rev-parse", "HEAD") != published
        for aid in ("a2", "a5"):
            assert hub.completions[aid]["outcome"] == "interrupted"
            assert hub.completions[aid]["burst_checkout"] == "unpublished"
        for aid in ("a3", "a4", "a6", "a7", "a8"):
            assert hub.completions[aid]["outcome"] == "interrupted"
            assert hub.completions[aid]["burst_checkout"] == "mismatch"
        assert git(hub.root / "mirrors/fixture__pending.git", "rev-parse", "HEAD") == old
        assert (main / "draft").read_text() == "unpublished turn"
        assert (main / "launches").read_text() == "started\nstarted\n"
        assert not (pending / "launches").exists() and not (changed / "launches").exists()
        assert not (hub.root / "launches").exists()


def burst_recovery():
    burst_turns()
    with fixture() as hub:
        run(hub)  # Create the runner's real on-disk schema.
        db_path = hub.root / "runner.sqlite"
        base = hub.root / "repos/fixture__project"
        mirror = hub.root / "mirrors/fixture__project.git"
        published = invoke(hub.root, "sync")["head"]
        saved = {"outcome": "completed", "text": "already saved", "last_seq": 0}

        def seed(aid, phase, repository, completion=None):
            row = {"id": aid, "bot": "worker", "burst_repository": repository}
            with closing(sqlite3.connect(db_path)) as db:
                db.execute("INSERT INTO attempts(id,payload,phase,completion,ack) VALUES(?,?,?,?,0)",
                           (aid, json.dumps(row), phase, json.dumps(completion) if completion else None))
                db.commit()

        # A clean published checkout needs no warning. A lost mirror must not
        # cause a claimed-only turn to be treated as unpublished work.
        seed("published", "running", NAME)
        seed("claimed", "claimed", "fixture/missing")
        seed("missing", "running", "fixture/missing")
        seed("saved", "uploading", "fixture/missing", saved)
        seed("ordinary", "running", None)
        run(hub)
        for aid in ("published", "claimed", "ordinary"):
            result = hub.completions[aid]
            assert result["outcome"] == "interrupted" and "burst_checkout" not in result
        assert hub.completions["missing"]["burst_checkout"] == "unpublished"
        assert hub.completions["saved"] == saved

        # A local commit has never been reviewed after the interrupted turn.
        # A lying stale tracking ref cannot cause publication during recovery.
        (base / "fixture.txt").write_text("stopped midway")
        git(base, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
            "commit", "-am", "interrupted")
        local = git(base, "rev-parse", "HEAD")
        git(base, "update-ref", "refs/remotes/origin/main", local)
        seed("local-commit", "running", NAME)
        run(hub)
        result = hub.completions["local-commit"]
        assert result["outcome"] == "interrupted" and result["burst_checkout"] == "unpublished"
        assert git(mirror, "rev-parse", "HEAD") == published
        assert git(base, "rev-parse", "HEAD") == local
        assert (base / "fixture.txt").read_text() == "stopped midway"
        with closing(sqlite3.connect(db_path)) as db:
            assert db.execute("SELECT count(*) FROM attempts WHERE phase='synced'").fetchone() == (6,)


if __name__ == "__main__":
    burst_recovery()
    print("PASS burst_recovery")
