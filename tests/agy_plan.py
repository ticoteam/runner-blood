"""Synthetic plan metadata and managed Antigravity ACP, no provider credentials."""
from contextlib import closing, contextmanager
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import time
import uuid

sys.dont_write_bytecode = True
import integration  # noqa: E402

integration.FAKE = Path(__file__).with_name("fake-agy-plan")
CONFIG = dict(runtime="antigravity", harness="antigravity", model="gemini-4-neon")
PLAN = dict(runtime="antigravity", id="one", revision=1, billing="subscription", kind="antigravity_login")
# The peer's conversations with and without a plan. The runner names its own threads.
THREAD = "00000000-0000-4000-8000-000000000001"
UNPLANNED = "00000000-0000-4000-8000-000000000002"


def stages(root):
    path = root / "agy-stages"
    return [line.split() for line in path.read_text().splitlines()] if path.exists() else []


@contextmanager
def fixture(attempts, *, connect=False, installed=True, check=True, homes=True):
    with integration.fixture(mode="resume") as hub:
        root = hub.root
        options = root / "runner.json"
        config = json.loads(options.read_text())
        control = dict(accepted=True, acp_check=check, acp_timeout_ms=5000)
        config.update(computer_logins_v1=True, idle_exit_ms=2200 if connect else 500, synthetic={
            "installed": {"antigravity": installed}, "accounts": {"operations": []},
            "account_offers": {"turn_homes": homes, "logins": {"probe": control}},
        })
        options.write_text(json.dumps(config))
        original = hub.handle
        states, advertised, saves = [], [], []

        def handle(path, data, key):
            # Keep paths, local revision markers and synthetic account input off the wire.
            wire = json.dumps(data)
            assert "subscription-fixture" not in wire and "revision.json" not in wire
            assert "synthetic-rejected-input" not in wire
            if path == "runners/assignments":
                return 200, [dict(bot="fixture", runner_id="test", config=CONFIG, computer_logins_v1=True)]
            if path == "runners/heartbeat":
                advertised.append("antigravity_plan_v1" in data["capabilities"])
                assert advertised[-1] == (installed and check and homes)
                if advertised[-1]:
                    assert "antigravity_acp_v1" in data["capabilities"]
            if path == "runner-logins":
                offer = dict(id="probe", runtime="antigravity", kind="connect",
                             subscription_kind="antigravity_login")
                return 200, {"logins": [offer] if connect and "done" not in states else []}
            if path == "runner-logins/probe/report":
                assert connect and data["message"] == data["code"] == data["url"] == ""
                states.append(data["state"])
                return 200, {"state": data["state"]}
            if path == "runner-logins/probe/subscription":
                assert states == ["starting"] and data == {"value": "fixture"}
                assert [row[0] for row in stages(root)] == ["probe", "checked"]
                saves.append(key)
                return 200, {"state": "done"}
            if path == "jobs/claim" and connect and "done" not in states:
                return 200, {"attempt": None}
            status, response = original(path, data, key)
            if path == "jobs/claim" and response["attempt"]:
                row = response["attempt"]
                row["config"] = CONFIG
                row.update(attempts[int(row["id"][1:]) - 1])
            return status, response

        hub.handle = handle
        hub.options["env"].update(GOOGLE_CLOUD_PROJECT="unused-fixture", AGY_UNIFIED_LOGIN="unused-fixture")
        yield hub
        assert advertised and not list((root / "subscription-fixture").glob("turn-*"))
        if connect:
            assert states == ["starting", "done"] and saves == ["connect:probe"]
            assert not list(root.glob(".page-*"))


def run_series():
    revised = dict(PLAN, revision=2)
    other = dict(revised, id="two")
    attempts = [dict(subscriptions=[item]) if item else {} for item in (PLAN, PLAN, revised, other, None, other)]
    with fixture(attempts, connect=True) as hub:
        hub.pending.extend(["one", "two", "three", "four", "unplanned"])
        integration.run(hub)
        assert not list((hub.root / "subscription-fixture").glob("turn-*"))
        journal = stages(hub.root)
        assert [row[0] for row in journal] == [
            "probe", "checked", "spawn", "session/new", "prompt", "prompt",
            "spawn", "session/resume", "prompt", "spawn", "session/resume", "prompt",
            "spawn", "session/new", "prompt",
        ]
        turns = [row for row in journal if row[0] == "prompt"]
        assert turns[0][1] == turns[1][1] and len({row[1] for row in turns}) == 4
        assert [int(row[2]) for row in turns] == [1, 1, 2, 2, 0]
        hub.pending.append("after restart")
        integration.run(hub)
        assert [row[0] for row in stages(hub.root)[-3:]] == ["spawn", "session/resume", "prompt"]
        for i, count in enumerate((1, 2, 3, 4, 1, 5), 1):
            result = hub.completions[f"a{i}"]
            assert result["outcome"] == "completed" and result["text"] == f"synthetic reply {count}", i
        planned, unplanned = hub.starts["a1"], hub.starts["a5"]
        assert all(hub.starts[aid] == planned for aid in ("a2", "a3", "a4", "a6")) and planned != unplanned
        for thread in (planned, unplanned):
            assert str(uuid.UUID(thread)) == thread and uuid.UUID(thread).version == 4
            assert thread not in (THREAD, UNPLANNED)
        assert (hub.root / "subscription-fixture/conversation-fixture" / THREAD).read_text() == "5"
        # One append per planned turn, across three plan homes and a restart.
        assert (hub.root / "subscription-fixture/temp-fixture/left").read_text() == "xxxxx"
        assert not list((hub.root / ".agy-scratch").iterdir())
        with closing(sqlite3.connect(hub.root / "runner.sqlite")) as db:
            sessions = dict(db.execute("SELECT conversation,thread FROM sessions WHERE runtime='antigravity'"))
            assert sessions["bot:subscriptions"] == planned and sessions["bot"] == unplanned
            remotes = dict(db.execute("SELECT thread,digest FROM session_repo_rules "
                                      "WHERE thread LIKE 'acp-conversation:%'"))
            assert remotes["acp-conversation:" + planned] == THREAD
            assert remotes["acp-conversation:" + unplanned] == UNPLANNED


def fallback():
    config = dict(runtime="pi", harness="pi", fallback=CONFIG)
    with fixture([dict(config=config, subscriptions=[PLAN])]) as hub:
        hub.pending.append("fallback")
        integration.run(hub)
        assert [row[0] for row in stages(hub.root)] == ["pi", "spawn", "session/new", "prompt"]
        result = hub.completions["a1"]
        assert result["outcome"] == "completed" and result["fallback"] == "antigravity"


def refused():
    plans = [[dict(PLAN, kind="other")], [dict(PLAN, file="synthetic-rejected-input")],
             [PLAN, PLAN], [dict(PLAN, revision=0)], [dict(PLAN, billing="api")]]
    with fixture([dict(subscriptions=rows) for rows in plans]) as hub:
        hub.pending.extend(["refuse"] * len(plans))
        integration.run(hub)
        assert not stages(hub.root) and len(hub.completions) == len(plans)
        assert all(result["outcome"] == "failed" for result in hub.completions.values())
    for name, shape in (("conversation", "link"), ("temp", "link"), ("temp", "open"), ("temp", "file")):
        with fixture([dict(subscriptions=[PLAN])]) as hub:
            folder = hub.root / "subscription-fixture"
            folder.mkdir(mode=0o700)
            outside = hub.root / "separate"
            outside.mkdir(mode=0o700)
            target = folder / f"{name}-fixture"
            if shape == "link":
                target.symlink_to(outside, target_is_directory=True)
            elif shape == "open":
                target.mkdir()
                target.chmod(0o755)
            else:
                target.write_text("keep")
            hub.pending.append("unsafe")
            integration.run(hub)
            assert not stages(hub.root) and not list(outside.iterdir())
            assert hub.completions["a1"]["outcome"] == "failed", (name, shape)
            assert target.is_symlink() if shape == "link" else target.exists()


def killed_check(case):
    """Kill the runner during a check, then require the next start to clear only what it recorded."""
    with integration.fixture(mode="resume") as hub:
        root = hub.root
        options = root / "runner.json"
        config = json.loads(options.read_text())
        config.update(computer_logins_v1=True, idle_exit_ms=500, synthetic={
            "installed": {"antigravity": True}, "accounts": {"operations": []},
            "account_offers": {"turn_homes": True, "logins": {
                "probe": dict(accepted=True, acp_check=True, acp_timeout_ms=10000)}},
        })
        options.write_text(json.dumps(config))
        original = hub.handle
        offers = [dict(id="probe", runtime="antigravity", kind="connect", subscription_kind="antigravity_login")]
        states = []

        def handle(path, data, key):
            if path == "runners/assignments":
                return 200, [dict(bot="fixture", runner_id="test", config=CONFIG, computer_logins_v1=True)]
            if path == "runner-logins":
                return 200, {"logins": list(offers)}
            if path == "runner-logins/probe/report":
                states.append(data["state"])
                if data["state"] == "failed":
                    offers.clear()
                return 200, {"state": data["state"]}
            assert path != "runner-logins/probe/subscription"
            return original(path, data, key)

        hub.handle = handle
        (root / "agy-check-hangs").touch()
        with subprocess.Popen([integration.RUNNER, "run"], **hub.options) as child:
            try:
                deadline = time.monotonic() + 10
                while not stages(root):
                    assert child.poll() is None and time.monotonic() < deadline
                    time.sleep(.01)
            finally:
                child.kill()
                child.wait()
        offers.clear()
        scratch = root / ".agy-scratch"
        folder, = root.glob(".page-*")
        record, = scratch.iterdir()
        assert scratch.stat().st_mode & 0o777 == 0o700
        assert record.name == "check-" + folder.name[6:]
        assert record.read_text().startswith(folder.name + ":")
        assert record.read_text().endswith(f":{folder.stat().st_ino}")

        # Never recorded, so never removed. A record with no folder is spent.
        stranger = root / (".page-" + "b" * 64)
        stranger.mkdir(mode=0o700)
        (stranger / "keep").write_text("theirs")
        notes = scratch / "notes"
        notes.write_text("keep")
        spent = scratch / ("check-" + "c" * 64)
        spent.write_text(".page-" + "c" * 64 + ":1:2")
        aside = root / "aside"
        if case in ("replaced", "linked"):
            folder.rename(aside)
            if case == "linked":
                folder.symlink_to(aside, target_is_directory=True)
            else:
                folder.mkdir(mode=0o700)
                (folder / "keep").write_text("theirs")
        elif case == "misnamed":
            info = stranger.stat()
            record.write_text(f"{stranger.name}:{info.st_dev}:{info.st_ino}")
        elif case == "root":
            scratch.rename(aside)
            scratch.symlink_to(aside, target_is_directory=True)

        integration.run(hub)
        assert (stranger / "keep").read_text() == "theirs" and notes.read_text() == "keep"
        assert spent.exists() == (case == "root")
        assert record.exists() == (case != "killed")
        if case == "killed":
            assert not folder.exists()
        elif case == "replaced":
            assert (folder / "keep").read_text() == "theirs"
            assert (aside / "runtime/blob").read_text() == "unpacked"
        else:
            assert (folder / "runtime/blob").read_text() == "unpacked"
        if case == "root":
            # A linked record root also refuses a new check before it starts.
            before = stages(root)
            offers.append(dict(id="probe", runtime="antigravity", kind="connect",
                               subscription_kind="antigravity_login"))
            integration.run(hub)
            assert states[-1] == "failed" and stages(root) == before
            assert set(root.glob(".page-*")) == {folder, stranger}


for disabled in ("installed", "check", "homes"):
    with fixture([], **{disabled: False}) as hub:
        integration.run(hub)
        assert not stages(hub.root)
run_series()
fallback()
refused()
for case in ("killed", "replaced", "linked", "misnamed", "root"):
    killed_check(case)
print("PASS synthetic ACP plan gates, process reuse, conversation continuity, fallback and refusal")
print("PASS private temporary folder, check scratch records and startup clearing")
