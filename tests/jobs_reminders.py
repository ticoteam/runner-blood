"""Scheduler, private loopback hub, and an echoing synthetic Pi provider."""

from contextlib import contextmanager
import json
import subprocess
from threading import Event
import time

from integration import RUNNER, fixture, run
from jobs import WITHHELD


@contextmanager
def running(hub):
    """Stop a live scheduler without waiting for a deliberately pending wake."""
    with subprocess.Popen([RUNNER, "run"], **hub.options) as child:
        try:
            yield child
        finally:
            if child.poll() is None:
                child.terminate()
            try:
                code = child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()
                raise
            assert code == 0
    assert not hub.errors


def reminders_across_turns():
    with fixture(["first", "again", "other room", "other bot"], "resume") as hub:
        normal = hub.handle
        pending = hub.root / "background.json"
        late_seen = Event()
        settled = Event()
        concurrent_turn = Event()
        wakes, replies = [], []

        def handle(path, data, key):
            if path == "attempts/a2/late-reply":
                replies.append((key, data))
                late_seen.set()
                return 503, {}
            if path == "attempts/a1/background-done":
                wakes.append((key, data))
                # Release the provider's delta, then hold this HTTP reply
                # until that turn reaches its own completion endpoint.
                (hub.root / "lease-writer-locked").touch()
                assert concurrent_turn.wait(1.8), "wake delivery blocked another turn"
                return 200, {"woke": True}
            status, answer = normal(path, data, key)
            if path == "runners/heartbeat":
                answer["turns_at_once"] = 1
            if path == "attempts/a5/events" and any(row["kind"] == "delta" for row in data["events"]):
                assert wakes
                (hub.root / "lease-delta-received").touch()
            if path == "attempts/a5/complete":
                concurrent_turn.set()
            if path == "jobs/claim":
                attempt = answer.get("attempt")
                if not attempt:
                    if "a4" in hub.completions:
                        settled.set()
                elif attempt["id"] == "a1":
                    attempt["fixture_background"] = dict(secrets=True, limit_ms=60000, kept=[
                        dict(command="fixture:summary", description="Finished", ci_watch=True),
                        dict(command="fixture:hold", description="Waiting synthetic-private"),
                    ])
                elif attempt["id"] == "a2":
                    attempt["fixture_background"] = dict(late=True, text="Late synthetic-private",
                                                         asked=["Should I retry synthetic-private?"])
                elif attempt["id"] == "a3":
                    attempt["config"]["session"] = "task"
                    attempt["conversation"] = {"id": "different"}
                elif attempt["id"] == "a4":
                    attempt["bot"] = "other"
            return status, answer

        hub.handle = handle
        with running(hub) as child:
            assert settled.wait(8) and late_seen.wait(3)
            deadline = time.monotonic() + 3
            while True:
                saved = json.loads(pending.read_text())
                assert [row["aid"] for row in saved] == ["a1"]
                finished, waiting = saved[0]["commands"]
                if finished.get("exit") == 0:
                    break
                assert time.monotonic() < deadline, ("command exits", finished.get("exit"), waiting.get("exit"))
                time.sleep(.01)
            assert child.poll() is None
            assert waiting.get("ended") is None and finished.get("ended") is not None
            assert not wakes and "synthetic-private" not in json.dumps(saved)

        assert list(hub.completions) == ["a1", "a2", "a3", "a4"]
        assert all(row["outcome"] == "completed" for row in hub.completions.values())
        assert hub.starts["a1"] == hub.starts["a2"]
        reminder = hub.completions["a2"]["text"]
        assert reminder.startswith("again") and '"Waiting [redacted]"' in reminder
        assert "kept since " in reminder and "Do not start them again" in reminder
        assert "synthetic-private" not in reminder
        for aid in ("a1", "a3", "a4"):
            text = hub.completions[aid]["text"]
            assert "Waiting" not in text and "Do not start them again" not in text

        hub.pending.append("sqlite-lease")
        run(hub)
        assert concurrent_turn.is_set() and (hub.root / "lease-provider-ready").is_file()
        assert hub.completions["a5"]["text"] == "sqlite-lease"
        assert hub.completions["a5"]["outcome"] == "completed"
        assert any(row["kind"] == "delta" and row["payload"]["text"] == "lease-delta"
                   for row in hub.events["a5"].values())
        assert json.loads(pending.read_text()) == []
        assert not list((hub.root / "jobs").glob("watch-*"))
        run(hub)
        assert hub.claims == 5
        assert replies == [("late-reply:a2", dict(text="Late [redacted]",
                                                  asked=["Should I retry [redacted]?"]))]
        assert wakes == [("background-done:a1", dict(commands=[
            dict(description="Finished", ci_watch=True, exit=0, killed=False, tail=WITHHELD),
            dict(description="Waiting [redacted]", ci_watch=None, exit=None, killed=False, tail=WITHHELD),
        ]))]


def refused_wake_restart():
    with fixture(["report"]) as hub:
        normal = hub.handle
        pending = hub.root / "background.json"
        refused = Event()
        receipts = []

        def handle(path, data, key):
            if path == "attempts/a1/background-done":
                assert hub.completions["a1"]["outcome"] == "completed"
                saved = json.loads(pending.read_text())
                assert saved[0]["commands"][0]["exit"] == 0
                receipts.append((key, data))
                if len(receipts) == 1:
                    refused.set()
                    return 503, {}
                return 200, {"woke": False}
            status, answer = normal(path, data, key)
            if path == "jobs/claim" and answer.get("attempt"):
                answer["attempt"]["fixture_background"] = dict(command="fixture:success",
                                                                description="Run checks")
            return status, answer

        hub.handle = handle
        with running(hub):
            assert refused.wait(8)
        assert len(receipts) == 1 and json.loads(pending.read_text())[0]["aid"] == "a1"
        run(hub)
        assert receipts == [("background-done:a1", dict(commands=[
            dict(description="Run checks", exit=0, killed=False, ci_watch=None, tail="fixture complete\n")
        ]))] * 2
        assert hub.claims == 1 and (hub.root / "launches").read_text().splitlines() == ["started"]
        assert json.loads(pending.read_text()) == []


if __name__ == "__main__":
    for case in (reminders_across_turns, refused_wake_restart):
        case()
        print("PASS", case.__name__, flush=True)
