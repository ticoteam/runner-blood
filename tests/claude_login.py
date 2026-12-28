"""Managed full-login scheduling with private, integer-only turn markers."""
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import threading
import time

sys.dont_write_bytecode = True
from integration import RUNNER, fixture, run  # noqa: E402


CLI = r'''#!/usr/bin/python3
import json
import os
from pathlib import Path
import sys
import time

root = Path(__file__).resolve().parent
assert os.environ["TICO_SYNTHETIC"] == "1" and (root / ".synthetic").is_file()
assert sys.argv[1] == "claude-code"


def emit(**fields):
    print(json.dumps(fields), flush=True)


if sys.argv[2:] == ["auth", "status", "--json"]:
    assert os.environ["TICO_SYNTHETIC_CLAUDE_CHECK"] == "1" and os.environ["HOME"] == "."
    here = Path.cwd()
    assert here.parent == root and here.name.startswith(".page-") and not (here.stat().st_mode & 0o077)
    assert "TICO_FIXTURE_HOME" not in os.environ
    job = json.loads(sys.stdin.readline())
    assert set(job) == {"lease", "revision"} and job["revision"] == 3
    name = job["lease"]
    assert name in ("rotate", "partial", "spent", "stall")
    with (root / "probes").open("a") as record:
        print(name, file=record)
    if name == "stall":
        time.sleep(6)
    elif name == "spent":
        emit(loggedIn=False, empty=True)
    else:
        emit(loggedIn=True, access_changed=True, refresh_changed=name == "rotate")
    sys.exit(0)

session = sys.argv[sys.argv.index("--session-id") + 1]
home = Path(os.environ["TICO_FIXTURE_HOME"])
assert home.parent == root / "subscription-fixture" and not home.is_symlink()
assert not (home.stat().st_mode & 0o077)
frame = json.loads(sys.stdin.readline())
assert frame["type"] == "user"
emit(type="system", subtype="init", session_id=session)
marker = home / "revision.json"
assert marker.read_text() == "1"
(root / ("ready-" + session)).touch()
deadline = time.monotonic() + 10
while not (root / "acknowledged").exists() or marker.read_text() != "7":
    assert time.monotonic() < deadline
    time.sleep(.01)
assert [entry.name for entry in home.iterdir()] == ["revision.json"]
emit(type="assistant", message=dict(id="reply", content=[dict(type="text", text="updated")]))
emit(type="result", subtype="success", stop_reason="end_turn", result="updated", usage=dict(input_tokens=2, output_tokens=1))
'''


def configure(hub, *, enabled=True, **options):
    config = hub.root / "runner.json"
    offers = {"turn_homes": enabled, "claude_login": options}
    config.write_text(json.dumps(dict(json.loads(config.read_text()), synthetic=dict(account_offers=offers),
                                     idle_exit_ms=650)))
    (hub.root / "fake-provider").write_text(CLI)


def refresh(name):
    return dict(subscription="plan-1", lease=name, revision=3)


def probe_names(hub):
    return (hub.root / "probes").read_text().splitlines()


def private_result(root, name):
    record = root / ".claude-pending" / name
    assert record.is_file() and not record.is_symlink() and record.stat().st_nlink == 1
    assert record.stat().st_mode & 0o777 == 0o600 and record.read_bytes() == b"1"
    return record


def live(stored):
    with fixture(["first", "second"]) as hub:
        configure(hub, refreshes={"rotate": True})
        normal = hub.handle
        polls, posts, offered = [], [], []
        work = dict(refreshes=[refresh("rotate"), refresh("rotate")])
        homes = [hub.root / f"subscription-fixture/turn-a{i}-claude-plan-1-1" for i in (1, 2)]

        def revisions():
            return [int((home / "revision.json").read_text()) for home in homes]

        def handle(path, data, key):
            if path == "runners/heartbeat":
                offered.append("claude_login_v1" in data["capabilities"])
            if path == "runners/assignments":
                return 200, [dict(bot=f"bot{i}", runner_id="test",
                                  config=dict(runtime="claude", harness="claude-code")) for i in (1, 2)]
            if path == "runner-claude-logins":
                assert key and set(data) == {"live"}
                if not data["live"]:
                    return 200, {}
                assert len(data["live"]) == 1
                item, = data["live"]
                assert set(item) == {"subscription", "revision"} and item["subscription"] == "plan-1"
                polls.append(item["revision"])
                if not posts:
                    assert polls[-1] == 1
                    deadline = time.monotonic() + 5
                    while len(list(hub.root.glob("ready-*"))) != 2:
                        assert time.monotonic() < deadline, "a pending plan poll blocked turn dispatch"
                        time.sleep(.01)
                    assert revisions() == [1, 1]
                    return 200, dict(work, tokens=[dict(subscription="plan-1", revision=3, value="fixture")])
                assert polls[-1] == (7 if stored else 0)
                assert revisions() == ([7, 7] if stored else [4, 4])
                (hub.root / "acknowledged").touch()
                return 200, dict(work, tokens=[dict(subscription="plan-1", revision=5 if stored else 7, value="fixture")])
            if path == "runner-claude-logins/plan-1/refreshed":
                assert key and data == dict(lease="rotate", revision=3, state="succeeded", value="fixture")
                assert revisions() == [4, 4] and probe_names(hub) == ["rotate"]
                private_result(hub.root, "plan-1.rotate.3.succeeded")
                posts.append(data)
                if len(posts) == 1:
                    return 503, {}
                return 200, dict(stored=stored, revision=7)
            status, response = normal(path, data, key)
            if path == "jobs/claim" and response["attempt"]:
                response["attempt"].update(config=dict(runtime="claude", harness="claude-code"),
                                           subscriptions=[dict(id="plan-1", runtime="claude",
                                                               billing="subscription", kind="claude_login", revision=1)])
            return status, response

        hub.handle = handle
        run(hub)
        assert offered and all(offered) and len(posts) == 2
        assert polls == [1, 7 if stored else 0]
        assert len(hub.completions) == 2 and all(
            row["outcome"] == "completed" and row["text"] == "updated" for row in hub.completions.values())
        assert probe_names(hub) == ["rotate"] and not list(hub.root.glob(".page-*"))
        assert not list((hub.root / ".claude-pending").iterdir())
        assert not any(home.exists() for home in homes)


def usage_and_limits():
    reset = "2028-11-20T10:00:00Z"
    grants = [dict(id=name, type="weekly", resets_left=n, ends_at=reset, usable_now=True)
              for name, n in (("grant_one", 2), ("grant_two", 3))]
    grants.append(dict(grants[0], id="grant_paused", paused=True))
    source = dict(status=200, seven_day=dict(utilization=42.5, resets_at=reset),
                  five_hour=dict(percent=-2, resets_at=reset),
                  limits=[dict(is_active=active, percent=103, resets_at=reset, scope=dict(model=dict(display_name=model)))
                          for active, model in [(False, "Haiku"), (True, "Opus")]],
                  cedar_ember=dict(eligible=True, next_grant_id="grant_one", grants=grants))
    with fixture() as hub:
        usage = dict(week=source, legacy=source, limited=dict(status=429, retry_after=" 29 "),
                     missing=dict(status=200), skipped=source)
        configure(hub, timeout_ms=750, usage=usage,
                  refreshes={k: True for k in ("partial", "spent", "stall", "rotate")})
        normal = hub.handle
        updates, reads, polls = [], {}, []

        def handle(path, data, key):
            if path == "runner-claude-logins":
                assert data == {"live": []} and key
                polls.append(data)
                return 200, dict(refreshes=[refresh(k) for k in ("../bad", "partial", "spent", "stall", "rotate")],
                                 usage=[dict(subscription="plan-1", id=k, scoped_model=k == "week") for k in usage])
            if path == "runner-claude-logins/plan-1/refreshed":
                assert set(data) == {"lease", "revision", "state"} and data["revision"] == 3
                updates.append((data["lease"], data["state"]))
                return 409, {}
            if path == "runner-claude-logins/plan-1/usage":
                assert data["id"] not in reads
                reads[data["id"]] = data
                return 200, {}
            return normal(path, data, key)

        hub.handle = handle
        run(hub)
        assert len(polls) == 2 and probe_names(hub) == ["partial", "spent", "stall"]
        assert updates == [("partial", "failed"), ("spent", "rejected"), ("stall", "failed")]
        assert list(reads) == ["week", "legacy", "limited", "missing"]
        assert reads["limited"] == dict(id="limited", state="limited", retry_after=29)
        assert reads["missing"] == dict(id="missing", state="failed")
        expiry = "2028-11-20T10:00:00+00:00"
        weekly = dict(state="succeeded", seven_day=dict(used_percent=42.5, resets_at=reset),
                      five_hour=dict(used_percent=0, resets_at=reset),
                      models=[dict(model="Opus", used_percent=100, resets_at=reset)],
                      reset_credits=dict(available=5, next_expires_at=expiry,
                                         options=[dict(kind="weekly", count=5, expires_at=expiry)]))
        assert reads["week"] == dict(weekly, id="week", scoped_model="Haiku")
        assert reads["legacy"] == dict(weekly, id="legacy")
        assert not list(hub.root.glob(".page-*")) and not list((hub.root / ".claude-pending").iterdir())


def restart():
    with fixture() as hub:
        configure(hub, refreshes={"rotate": True})
        normal = hub.handle
        delivered = threading.Event()
        stopped = threading.Event()
        calls = []

        def handle(path, data, key):
            if path == "runner-claude-logins":
                calls.append("ask")
                return 200, {"refreshes": [refresh("rotate")]}
            if path == "runner-claude-logins/plan-1/refreshed":
                assert data == dict(lease="rotate", revision=3, state="succeeded", value="fixture")
                calls.append("sent")
                private_result(hub.root, "plan-1.rotate.3.succeeded")
                if not stopped.is_set():
                    delivered.set()
                    return 503, {}
                return 200, {"stored": True, "revision": 4}
            return normal(path, data, key)

        hub.handle = handle
        with subprocess.Popen([RUNNER, "run"], **hub.options) as child:
            try:
                assert delivered.wait(6)
                child.send_signal(signal.SIGKILL)
            finally:
                if child.poll() is None:
                    child.kill()
                child.wait()
        assert calls[0] == "ask" and set(calls[1:]) == {"sent"}
        marker = private_result(hub.root, "plan-1.rotate.3.succeeded")
        sibling = hub.root / "unmanaged"
        sibling.write_text("1")
        sibling.chmod(0o600)
        (marker.parent / "plan-1.fake.3.succeeded").symlink_to(sibling)
        os.link(sibling, marker.parent / "plan-1.linked.3.failed")
        stopped.set()
        calls.clear()
        run(hub)
        assert calls == ["sent", "ask"] and probe_names(hub) == ["rotate"]
        assert not marker.exists() and sibling.read_text() == "1" and sibling.stat().st_nlink == 2


def disabled():
    with fixture() as hub:
        configure(hub, enabled=False)
        normal = hub.handle

        def handle(path, data, key):
            assert not path.startswith("runner-claude-logins")
            if path == "runners/heartbeat":
                assert "claude_login_v1" not in data["capabilities"]
            return normal(path, data, key)

        hub.handle = handle
        run(hub)


disabled()
live(True)
live(False)
usage_and_limits()
restart()
print("PASS Claude offer, live rotation, stale revision, bounded jobs, usage and private refresh replay")
