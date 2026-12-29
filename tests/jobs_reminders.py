"""Scheduler, private loopback hub, and an echoing synthetic Pi provider."""

from contextlib import contextmanager
import json
import subprocess
from threading import Event
import time

from integration import PLATFORM, RUNNER, fixture, run
from jobs import ID, WITHHELD, fake_rewriter, rewrite
from jobs_push import pushed_checkout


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


def managed_importers():
    with fixture([], "stream-events") as hub:
        normal = hub.handle
        config = hub.root / "runner.json"
        config.write_text(json.dumps(dict(json.loads(config.read_text()), synthetic={"plain_probe": True})))
        first, began, leased, catchup = Event(), Event(), Event(), Event()
        queries, advertised, claims, endings = [], [], [], []
        job = dict(id=ID, assigned_at="one")
        compute = PLATFORM == "linux"

        def stream(_, out):
            assert first.wait(6) and leased.wait(6)
            if compute:
                assert began.wait(6)
            out.write(b'event: ready\ndata: {"seq":1}\n\n')
            out.flush()
            assert catchup.wait(6)
            out.write(b'event: runner\nid: 2\ndata: {"kind":"importers"}\n\n')
            out.flush()
            hub.release.wait(15)

        def handle(path, data, key):
            if path == "runners/importers":
                queries.append(path)
                if len(queries) == 1:
                    first.set()
                if len(queries) == 2:
                    catchup.set()
                return 200, {"importers": [{"source": "granola"}] if len(queries) == 3 else []}
            if path == f"runners/compute/{ID}":
                assert compute
                if not data:
                    return 200, dict(job, command="fixture:hold", memory_gb=0.25, hours=1)
                assert key and data["assigned_at"] == "one"
                if data.get("starting"):
                    assert not began.is_set()
                    began.set()
                else:
                    endings.append(data["state"])
                return 200, {"stop": False}
            status, answer = normal(path, data, key)
            if path == "jobs/claim":
                claims.append(data.get("start_places"))
                if not leased.is_set():
                    answer["burst_lease"] = dict(confirmed_at_ms=10, run_seconds=30, draining=False)
                    leased.set()
            if path == "runners/heartbeat":
                offered = set(data["capabilities"])
                assert {"relay_hints_v1", "push_hints_v1", "burst_preparation_v1"} <= offered
                assert ("burst_lease_v1" in offered) == leased.is_set()
                if leased.is_set():
                    # An older confirmation cannot fence the newer claim lease.
                    answer["burst_lease"] = dict(confirmed_at_ms=9, run_seconds=1, draining=True)
                for cap in ("compute_jobs_v1", "compute_jobs_v2"):
                    assert (cap in offered) == compute
                if compute:
                    assert not data["readiness"]["compute"]["plain"]
                    assert not data["readiness"]["compute"]["docker"]
                    advertised.append(data["compute_running"])
                else:
                    assert "compute" not in data["readiness"] and "compute_running" not in data
                    advertised.append([])
                answer.update(side_jobs=True, start_places=True)
                if compute:
                    answer["compute_jobs"] = [dict(job, stop=began.is_set())] if not endings else []
            return status, answer

        hub.stream, hub.handle = stream, handle
        run(hub)
        assert claims and all(claims) and len(queries) == 3
        assert len(advertised) >= 2 and advertised[0] == []
        if compute:
            assert [job] in advertised and endings == ["stopped"]
        else:
            assert not endings and not any(advertised)


def managed_login_hint():
    with fixture([], "stream-events") as hub:
        fake_rewriter(hub.root)
        normal = hub.handle
        first, caught = Event(), Event()
        polls, claims, completions, offers = [], [], [], []
        account_gets = []
        live = [dict(subscription=f"fixture-member-{i}", revision=i) for i in range(51)]

        def stream(_, out):
            assert first.wait(6)
            out.write(b'event: ready\ndata: {"seq":1}\n\n')
            out.flush()
            assert caught.wait(6)
            out.write(b'event: runner\nid: 2\ndata: {"kind":"subscription_refresh"}\n\n')
            out.flush()
            hub.release.wait(15)

        def handle(path, data, key):
            if path == "runner-logins":
                assert not data and not key
                account_gets.append(path)
                return 200, {"logins": [], "inbox_rewrites": True}
            if path == "runner-claude-logins":
                assert key and data == {"live": live[:50] if len(polls) % 2 == 0 else live[50:]}
                polls.append(data)
                if len(polls) == 2:
                    first.set()
                if len(polls) == 4:
                    caught.set()
                return 200, {"inbox_rewrites": [False, True, "true", True, True, False][len(polls)-1]}
            if path == "runner-inbox-rewrites/claim":
                assert data == {} and len(polls) == 6
                claims.append(path)
                return 200, {"job": rewrite("claude") if len(claims) == 1 else None}
            if path == "runner-inbox-rewrites/complete":
                completions.append(data)
                return 200, {}
            if path == "runners/heartbeat":
                caps = data["capabilities"]
                assert "inbox_rewrites_v1" in caps
                offers.append(caps)
                if len(offers) == 1:
                    rejected = ["inbox_rewrites_v2"]
                    if PLATFORM == "linux":
                        rejected.append("compute_jobs_v2")
                    detail = "; ".join(f"body.capabilities.{caps.index(name)}: unsupported" for name in rejected)
                    return 422, {"error": {"code": "validation", "detail": detail}}
                assert "inbox_rewrites_v2" not in caps and "compute_jobs_v2" not in caps
                assert ("compute_jobs_v1" in caps) == (PLATFORM == "linux")
            status, answer = normal(path, data, key)
            if path == "runners/heartbeat":
                answer["start_places"] = True
                if len(offers) == 2:
                    answer["fixture_poll_inbox"] = True
            return status, answer

        config = hub.root / "runner.json"
        accounts = dict(logins={}, claude_logins={"live": live})
        config.write_text(json.dumps(dict(json.loads(config.read_text()), synthetic={"plain_probe": True, "account_offers": accounts})))
        hub.stream, hub.handle = stream, handle
        run(hub)
        assert account_gets and len(offers) >= 3 and len(polls) == 6 and len(claims) == 2
        assert len(completions) == 1 and completions[0]["id"] == "claude-ok"
        assert isinstance(completions[0]["result"], str)
        assert json.loads(completions[0]["result"]) == {"ask": "Continue?"}


if __name__ == "__main__":
    for case in (reminders_across_turns, refused_wake_restart, managed_importers, managed_login_hint,
                 pushed_checkout):
        case()
        print("PASS", PLATFORM, case.__name__, flush=True)
