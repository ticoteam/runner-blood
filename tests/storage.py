"""Python SQLite interchange, unacknowledged restart and bounded retention."""
import json
from pathlib import Path
import sqlite3
import stat
import subprocess
import sys
import tempfile

from storage_retry import compare_delivery


def run():
    binary = Path(sys.argv[1]).resolve()
    with tempfile.TemporaryDirectory(prefix="blood-runner-", dir="/tmp") as scratch:
        root = Path(scratch)
        (root / ".synthetic").touch()
        path = root / "runner.sqlite"
        db = sqlite3.connect(path)
        db.executescript("""
            PRAGMA journal_mode = WAL;
            CREATE TABLE attempts(id TEXT PRIMARY KEY,payload TEXT NOT NULL,
                phase TEXT NOT NULL,completion TEXT,ack INTEGER NOT NULL DEFAULT 0);
            CREATE INDEX attempts_unfinished ON attempts(1)
                WHERE phase NOT IN ('synced','historical');
            CREATE TABLE sessions(bot TEXT NOT NULL,conversation TEXT NOT NULL,
                runtime TEXT NOT NULL,thread TEXT NOT NULL,PRIMARY KEY(bot,conversation,runtime));
            INSERT INTO sessions VALUES('legacy','main','codex','old-thread');
            CREATE TABLE session_sizes(thread TEXT PRIMARY KEY,turns INTEGER NOT NULL,last_input INTEGER NOT NULL);
            INSERT INTO session_sizes VALUES('old-thread',90,24000);
            INSERT INTO attempts VALUES('keeper','{}','historical',NULL,0);
        """)
        db.executemany("INSERT INTO attempts VALUES(?,'{}','synced',NULL,0)",
                       [(f"old-{n}",) for n in range(230)])
        db.commit()
        db.close()

        def invoke():
            proc = subprocess.run([binary, "storage-fixture"], cwd=root, check=True,
                                  stdout=subprocess.PIPE, timeout=30)
            return json.loads(proc.stdout)

        original = invoke()
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        db = sqlite3.connect(path)
        assert db.execute("PRAGMA journal_mode").fetchone() == ("wal",)
        assert db.execute("SELECT ack FROM attempts WHERE id='synthetic'").fetchone() == (0,)
        assert len(original["events"]) == 100
        assert db.execute("SELECT * FROM import_cursors").fetchall() == [("zoom", "page-1")]
        assert db.execute("SELECT * FROM imports ORDER BY source").fetchall() == [
            ("google-meet", "call-1", "pending", None), ("zoom", "call-1", "created", "meeting-1")]
        assert db.execute("SELECT * FROM close_transcript_pending ORDER BY last_checked").fetchall() == [
            ("call", "call-1", "2026-01-01", "2026-01-01"),
            ("meeting", "call-1", "2026-01-02", "2026-01-02")]
        db.execute("INSERT INTO import_cursors VALUES('granola', 'python-page')")
        db.execute("INSERT INTO imports VALUES('granola','call-1','done','python-meeting')")
        db.execute("INSERT INTO close_transcript_pending VALUES('call','py','2026-01-05','2026-01-06')")
        db.execute("INSERT INTO inputs VALUES('old-0','first','accepted')")
        db.execute("INSERT INTO events VALUES('old-0',1,'delta',?)",
                   (json.dumps({"text": "x" * 1_048_576}),))
        db.commit()
        # Keep the Python reader open across recovery and verify a refreshed snapshot.
        resumed = invoke()
        assert resumed["key"] == "events:synthetic:1:100"
        assert resumed["replay"] == original
        received = {}
        for part in [original, resumed["replay"], resumed["tail"]]:
            for event in part["events"]:
                seq = event["seq"]
                if seq in received:
                    assert received[seq] == event
                else:
                    assert seq == len(received) + 1
                    received[seq] = event
        assert list(received.values()) == [
            {"seq": i + 1, "kind": "delta", "payload": {"text": i}} for i in range(150)
        ]
        before = db.execute("PRAGMA page_count").fetchone()[0]
        assert db.execute("PRAGMA freelist_count").fetchone()[0] > before // 2
        assert db.execute("SELECT count(*) FROM events WHERE attempt_id='old-0'").fetchone() == (0,)
        assert invoke() == {"events": []}
        assert db.execute("PRAGMA page_count").fetchone()[0] < before // 2
        assert db.execute("PRAGMA freelist_count").fetchone() == (0,)
        assert db.execute("SELECT * FROM import_cursors ORDER BY source").fetchall() == [
            ("granola", "python-page"), ("zoom", "page-2")]
        assert db.execute("SELECT * FROM imports ORDER BY source").fetchall() == [
            ("google-meet", "call-1", "pending", None), ("granola", "call-1", "done", "python-meeting"),
            ("zoom", "call-1", "uploaded", "meeting-1")]
        assert db.execute("SELECT * FROM close_transcript_pending ORDER BY last_checked").fetchall() == [
            ("call", "call-1", "2026-01-01", "2026-01-04"), ("call", "py", "2026-01-05", "2026-01-06")]
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert db.execute("SELECT * FROM session_sizes").fetchall() == [("old-thread", 90, 24000)]
        assert db.execute("SELECT * FROM sessions ORDER BY bot").fetchall() == [
            ("legacy", "main", "codex", "old-thread"),
            ("sample", "main", "claude", "thread-a"),
        ]
        assert db.execute("SELECT * FROM inputs").fetchall() == [("synthetic", "request", "accepted")]
        payload, phase, completion, ack = db.execute(
            "SELECT payload,phase,completion,ack FROM attempts WHERE id='synthetic'"
        ).fetchone()
        assert json.loads(payload) == {"id": "synthetic", "bot": "sample"}
        assert (phase, ack) == ("synced", 150)
        assert json.loads(completion) == dict(last_seq=150, outcome="interrupted",
                                              text="Runner restarted during execution")
        assert db.execute("SELECT count(*) FROM attempts WHERE id LIKE 'old-%'").fetchone() == (227,)
        assert db.execute("SELECT phase FROM attempts WHERE id='keeper'").fetchone() == ("historical",)
        assert {name for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type='table'")} == {
            "attempts", "attempt_stderr", "attempt_failed_tools", "events", "sessions",
            "inputs", "session_epochs", "session_cursors", "session_repo_rules", "session_sizes",
            "import_cursors", "imports", "left_out_reported", "close_transcript_pending",
        }
        assert db.execute("PRAGMA index_xinfo(attempts_unfinished)").fetchone()[1] == -2
        # Upgrade an older database missing the expression index. Alphabetic
        # order would be the reverse of the two live rows' insertion order.
        db.executescript("""
            DROP INDEX attempts_unfinished;
            INSERT INTO attempts(id,payload,phase) VALUES
                ('z-first','{}','running'), ('sent','{}','synced'),
                ('archived','{}','historical'), ('a-last','{}','claimed');
        """)
        assert not db.execute("PRAGMA index_xinfo(attempts_unfinished)").fetchall()
        db.close()
        upgraded = invoke()
        assert upgraded["unfinished"] == ["z-first", "a-last"]
        assert any("attempts_unfinished" in row for row in upgraded["plan"]), upgraded["plan"]
        db = sqlite3.connect(path)
        assert db.execute("PRAGMA index_xinfo(attempts_unfinished)").fetchone()[1] == -2
        assert db.execute("SELECT partial FROM pragma_index_list('attempts') "
                          "WHERE name='attempts_unfinished'").fetchone() == (1,)
        db.execute("UPDATE attempts SET phase='synced' WHERE id='z-first'")
        db.commit()
        db.close()
        assert invoke()["unfinished"] == ["a-last"]


if __name__ == "__main__":
    run()
    compare_delivery(Path(sys.argv[1]).resolve(strict=True))
