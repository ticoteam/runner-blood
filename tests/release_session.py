"""Release is a claim label only. Drive session decisions on a fake Claude peer."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys

sys.dont_write_bytecode = True
import integration  # noqa: E402

integration.FAKE = Path(__file__).with_name("fake-release-session")
CONFIG = dict(harness="claude-code", runtime="claude", model="synthetic", session="bot")
FRESH = dict(job_kind="release", fresh_session=True)
FORK = dict(job_kind="release", fork_thread="latest-session")
GONE = dict(FRESH, fork_thread="gone-session")
ROOM = "room-session"
RESUME = ["--resume", ROOM]


def fork(parent, child):
    return ["--resume", parent, "--fork-session", "--session-id", child]


def read_sessions(hub):
    with closing(sqlite3.connect(hub.root / "runner.sqlite")) as db:
        return set(db.execute("SELECT bot, conversation, runtime, thread FROM sessions"))


def sequence(has_room, cases):
    rooms = {f"{name}-session": name for name in ("latest", "gone", "acted", "wrong", "other", "stale")}
    sources = {("fixture", f"conversation:{name}", "claude-code", f"{name}-session")
               for name in ("latest", "gone", "acted", "wrong")}
    sources.add(("other-bot", "conversation:other", "claude-code", "other-session"))
    sources.add(("fixture", "conversation:stale", "claude-code", "changed-session"))
    sources.add(("fixture", "conversation:hidden", "claude-code", "hidden-session"))
    ordinary = ("fixture", "bot", "claude-code", ROOM)
    with integration.fixture((), "resume") as hub:
        settings = hub.root / "runner.json"
        synthetic = dict(follow=True, fork_rooms=dict(fixture=rooms))
        settings.write_text(json.dumps(dict(json.loads(settings.read_text()), synthetic=synthetic)))
        original = hub.handle
        pending = []

        def handle(path, data, key):
            if path == f"runners/desired?kind={integration.KIND}":
                return 200, dict(version="0.5.4", features=dict(run_session=True))
            if path == "runners/assignments":
                return 200, [dict(bot="fixture", runner_id="test", config=CONFIG)]
            if path == "jobs/claim" and ("fixture" in data.get("busy_bots", []) or
                                         any(x.startswith("fixture|") for x in data.get("busy_lanes", []))):
                return 200, dict(attempt=None)
            status, answer = original(path, data, key)
            if path == "jobs/claim" and answer["attempt"]:
                row = answer["attempt"]
                row.update(config=CONFIG, conversation=dict(id="room"), **pending[hub.claims - 1])
                row["message"].update(id=f"m{hub.claims}", from_actor="human:reader", refs={})
            return status, answer

        hub.handle = handle
        integration.run(hub)
        initial = sources | ({ordinary} if has_room else set())
        with closing(sqlite3.connect(hub.root / "runner.sqlite")) as db, db:
            db.executemany("INSERT INTO sessions VALUES(?,?,?,?)", sorted(initial))
        assert read_sessions(hub) == initial

        for extra in cases:
            pending.append(extra)
            hub.pending.append("A synthetic question")
        integration.run(hub)
        assert len(hub.completions) == len(cases)
        sessions = read_sessions(hub)
        assert sources <= sessions
        first = ROOM if has_room else hub.starts["a1"]
        assert sessions == sources | {("fixture", "bot", "claude-code", first)}
        launches = hub.root / "launches"
        args = [json.loads(line) for line in launches.read_text().splitlines()] if launches.exists() else []
        return args, hub.starts, [hub.completions[f"a{i+1}"] for i in range(len(cases))]


def completed(receipts, reasons):
    assert len(receipts) == len(reasons)
    for result, why in zip(receipts, reasons):
        assert result["outcome"] == "completed" and result["text"] == "done"
        assert result["session"]["kind"] == ("new" if why else "resumed")
        assert result["session"]["why"] == why


def fresh():
    args, starts, receipts = sequence(True, [FRESH, {}])
    child = starts["a1"]
    assert child and child != ROOM and starts["a2"] == ROOM
    assert args == [["--session-id", child], RESUME]
    completed(receipts, ["fresh", None])


def empty_room():
    for extra, why in ((FRESH, "fresh"), (FORK, "forked")):
        args, starts, receipts = sequence(False, [extra, {}])
        child = starts["a1"]
        assert child and child != "latest-session" and starts["a2"] == child
        first = ["--session-id", child] if why == "fresh" else fork("latest-session", child)
        assert args == [first, ["--resume", child]]
        completed(receipts, [why, None])


def latest():
    args, starts, receipts = sequence(True, [FORK, {}, GONE, {}])
    first, retry = starts["a1"], starts["a3"]
    assert len({first, retry, ROOM, "latest-session", "gone-session"}) == 5
    assert starts["a2"] == starts["a4"] == ROOM
    assert args == [fork("latest-session", first), RESUME,
                    fork("gone-session", retry), ["--session-id", retry], RESUME]
    completed(receipts, ["forked", None, "fresh", None])
    assert receipts[2]["session"]["detail"] == "the session it was to fork is not on this computer"


def refused():
    cases = [
        dict(fork_thread="latest-session"),
        dict(FORK, fork_thread="other-session"),
        dict(FORK, fork_thread="stale-session"),
        dict(FORK, fork_thread="hidden-session"),
        dict(FORK, session_fence=1),
        dict(FORK, bot_session_epoch=2),
        dict(FORK, continue_thread=ROOM),
    ]
    args, starts, receipts = sequence(True, cases)
    assert not args and not starts
    assert all(row["outcome"] == "failed" and "session" not in row for row in receipts)
    args, starts, receipts = sequence(True, [dict(FORK, fork_thread=f"{x}-session") for x in ("acted", "wrong")])
    assert args == [fork("acted-session", starts["a1"]), fork("wrong-session", starts["a2"])]
    assert all(row["outcome"] == "failed" for row in receipts)


fresh()
empty_room()
latest()
refused()
print("PASS cold sessions, first-session persistence, isolated forks and a single missing-parent retry")
