"""Burst recovery with a private local mirror, SQLite receipts and a loopback hub."""

import json
import sqlite3
from contextlib import closing

from integration import fixture, run
from worktrees import NAME, git, invoke


def burst_recovery():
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
