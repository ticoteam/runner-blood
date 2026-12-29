"""Exercise the public CLI entirely in temporary synthetic state."""
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import time

from integration import fixture as hub_fixture


def check_build_id(stamp):
    """Recompute from the source tree without invoking the bootstrap script."""
    assert len(stamp) == 16 and set(stamp) <= set("0123456789abcdef")
    root = Path(__file__).resolve().parents[1]
    names = ["package.blood", "ci/bootstrap.sh"]
    for folder, _, files in os.walk(root / "src"):
        names.extend((Path(folder) / name).relative_to(root).as_posix() for name in files)
    chunks = []
    for name in sorted(names):
        data = (root / name).read_bytes()
        if name == "src/main.blood":
            declaration = f'priv const BUILD_ID: str = "{stamp}"'.encode()
            assert data.count(declaration) == 1
            data = data.replace(declaration, b'priv const BUILD_ID: str = "unstamped"')
        chunks.extend([f"{name}\0{len(data)}\0".encode(), data])
    assert hashlib.sha256(b"".join(chunks)).digest()[:8].hex() == stamp


def hub_commands(binary):
    with hub_fixture() as hub:
        assignments = [dict(bot="here", runner_id="test")]
        eligible = [
            dict(bot="first", team="eng", runner_id="other", generation=7),
            dict(bot="here", team="eng", runner_id="test", generation=2),
            dict(bot="last", team="ops", runner_id="other", generation=8),
        ]
        calls = []
        refuse = ""

        def handle(path, data, key):
            calls.append((path, data, key))
            if path == refuse and (not data or data["bot"] == "last"):
                return 409, {"error": {"detail": "hidden-synthetic-value"}}
            if path == "runners/assignments":
                return 200, assignments
            if path == "runners/eligible":
                return 200, eligible
            if path == "config":
                return 200, {"computer_logins_v1": True}
            if path == "runners/me/repositories":
                return 200, {"repositories": [{"full_name": "team/demo"}]}
            assert path == "runners/adopt"
            return 200, {}

        hub.handle = handle

        def invoke(*args, expected=0):
            calls.clear()
            proc = subprocess.run([binary, *args], **hub.options, capture_output=True,
                                  text=True, timeout=8, stdin=subprocess.DEVNULL)
            assert proc.returncode == expected, (args[0], proc.returncode, expected)
            assert "hidden-synthetic-value" not in proc.stdout + proc.stderr
            if expected:
                assert not proc.stdout and "tico-runner:" in proc.stderr
            return proc.stdout

        assert json.loads(invoke("status", "--config=runner.json")) == dict(
            runner_id="test", assignments=assignments, eligible=eligible)
        assert [path for path, _, _ in calls] == ["runners/assignments", "runners/eligible"]
        refuse = "runners/assignments"
        for command in ("status", "doctor"):
            invoke(command, expected=1)
            assert [path for path, _, _ in calls] == [refuse]
        refuse = ""
        for words in [
            ("run", "--extra"), ("status", "extra"), ("doctor", "--extra"),
            ("--config", "runner.json", "status", "--config", "runner.json"),
            ("adopt",), ("adopt", "--team", ""), ("adopt", "--bot"),
            ("adopt", "--bot", "--team", "eng"), ("adopt", "--team", "eng", "--team", "ops"),
            ("adopt", "--bot", "first", "--unknown", "last"),
        ]:
            invoke(*words, expected=2)
            assert not calls
        invoke("adopt", "--bot", "absent", expected=2)
        assert [path for path, _, _ in calls] == ["runners/eligible"]
        assert invoke("adopt", "--bot=here") == ""
        assert [path for path, _, _ in calls] == ["runners/eligible"]
        assert invoke("adopt", "--team", "eng").splitlines() == ["Assigned first to this machine"]
        assert [path for path, _, _ in calls] == ["runners/eligible", "runners/adopt"]
        assert calls[1][1] == {"bot": "first", "expected_generation": 7} and calls[1][2]
        result = invoke("adopt", "--bot=last", "--team", "eng", "--bot", "first")
        assert result.splitlines() == ["Assigned first to this machine", "Assigned last to this machine"]
        assert [path for path, _, _ in calls] == ["runners/eligible", "runners/adopt", "runners/adopt"]
        assert [data for _, data, _ in calls[1:]] == [
            dict(bot="first", expected_generation=7), dict(bot="last", expected_generation=8)]
        assert calls[1][2] and calls[2][2] and calls[1][2] != calls[2][2]
        refuse = "runners/adopt"
        invoke("adopt", "--bot", "first", "--bot", "last", expected=1)
        assert len(calls) == 3
        assignments[:] = [dict(bot="demo", config={"runtime": "codex"}, probe={"installed": True,
                         "authenticated": "ready"})]
        for refuse in ("config", "runners/me/repositories", ""):
            report = json.loads(invoke("doctor"))
            assert [path for path, _, _ in calls] == ["runners/assignments", "config", "runners/me/repositories"]
            assert report["checks"][0]["ready"]
            assert report["repositories"] == ([] if refuse == "runners/me/repositories" else [
                dict(full_name="team/demo", state="cloning", last_fetch=None, size_mb=0)])


def doctor_harnesses(obj, fixture):
    options = {"claude-code": {"source": "tools", "pin": "2.1.299", "latest": "2.1.300"}}
    cli = dict(bot="demo", config=dict(runtime="claude"))
    probe = dict(installed=True, authenticated="rejected", version="2.1.299", goals=True)
    fixture(assignments=[dict(cli, probe=probe)], harnesses=options, accounts={}, installed={})
    report = obj("doctor", expected=1)["readiness"]
    assert report["runtimes"]["claude"]["authenticated"] == "rejected"
    assert set(report["harnesses"]) == {"claude-code", "codex", "antigravity", "pi"}
    assert report["harnesses"]["claude-code"] == dict(
        name="Claude Code", runtime="claude", installed=True, version="2.1.299", managed=True,
        source="tools", pinned=True, pin="2.1.299", authenticated="failed", update_available=True,
        latest="2.1.300", wanted=True, state="idle", detail="", goals=True)
    for key in ("codex", "pi", "antigravity"):
        row = report["harnesses"][key]
        assert row["authenticated"] == "missing" and row["source"] == ""
        assert not row["installed"] and not row["wanted"]
    fixture(assignments=[dict(cli, probe=dict(probe, authenticated="ready"))], harnesses={})
    row = obj("doctor")["readiness"]["harnesses"]["claude-code"]
    assert row["authenticated"] == "ready" and row["source"] == "path"
    assert not row["managed"] and not row["update_available"] and not row["pinned"]
    fixture(assignments=[dict(cli, probe=dict(probe, authenticated="ready", version="2.1.73"))])
    row = obj("doctor", expected=1)["readiness"]["harnesses"]["claude-code"]
    assert row["state"] == "idle" and row["source"] == "path"
    assert "2.1.73 is older than 2.1.74" in row["detail"]


def managed_harness(obj, fixture, version="2.1.300", events=None, **options):
    """Read one synthetic harness through doctor, optionally after replayed events."""
    probe = dict(installed=True, authenticated="ready", version=version)
    if events is not None:
        options["events"] = events
    fixture(assignments=[dict(bot="demo", config=dict(runtime="claude"), probe=probe)],
            harnesses={"claude-code": options}, accounts={}, installed={})
    return obj("doctor")["readiness"]["harnesses"]["claude-code"]


def harness_versions(obj, fixture):
    base = 1_800_000_000

    def row(version, **options):
        return managed_harness(obj, fixture, version, **options)

    # A broken newest release holds the daily update, a later one does not.
    options = dict(source="tools", checked=base, broken=[" >=2.1.400   <2.1.402 "], events=[dict(op="step", at=base)])
    held = "Claude Code 2.1.401 is a known-broken release (>=2.1.400 <2.1.402); staying on 2.1.316"
    result = row("2.1.316", latest="2.1.401", **options)
    assert (result["version"], result["update_available"], result["state"], result["detail"]) == (
        "2.1.316", False, "idle", held)
    assert result["simulation"]["job"] == "" and result["simulation"]["notes"] == [held]
    result = row("2.1.316", latest="2.1.402", **options)
    assert result["update_available"] and result["simulation"]["job"] == "update"
    assert result["simulation"]["job_version"] == ""
    result = row("2.1.316", latest="2.1.401", pin="2.1.316", **options)
    assert result["simulation"]["job"] == "" and result["detail"] == "" and result["pinned"]

    # An installed release is reported without touching a person's own copy.
    result = row("2.1.220", minimum="2.1.300")
    assert (result["source"], result["state"], result["detail"]) == (
        "path", "idle", "Claude Code 2.1.220 is older than 2.1.300, the oldest Tico supports; update it")
    assert "simulation" not in result
    result = row("2.1.220", broken=["2.1.220"])
    assert result["detail"] == "Claude Code 2.1.220 is a known-broken release (2.1.220); update it"
    for rules in (dict(broken=["~2.1.0"]), dict(minimum="2.1")):
        result = row("2.1.220", source="tools", latest="2.1.400", events=[dict(op="step", at=base)], **rules)
        assert result["state"] == "failed" and not result["update_available"]
        assert result["simulation"]["job"] == "" and "is not a version (1.2.3)" in result["detail"]

    # A path copy is left alone, even beside a managed one, unless Tico owns the machine.
    step = [dict(op="step", at=base)]
    result = row("2.1.220", latest="2.1.400", events=step)
    assert result["source"] == "path" and not result["update_available"] and result["simulation"]["job"] == ""
    both = dict(source="tools", path_version="2.1.220", checked=base, events=step)
    assert row("2.1.316", **both)["version"] == "2.1.220"
    assert row("2.1.316", owned=True, **both)["version"] == "2.1.316"


def harness_updates(obj, fixture):
    base = 1_800_000_000
    events = []

    def play(*added, version="2.1.300", **options):
        events.extend(added)
        return managed_harness(obj, fixture, version, events=events, **options)

    def step(after, **state):
        return dict(op="step", at=base + after, **state)

    def reply(after, **state):
        return dict(op="reply", at=base + after, **state)

    def request(after, action):
        return dict(op="request", at=base + after, action=action, id="r1")

    # A managed install takes over between turns and is then kept current.
    path = dict(version="2.1.220", owned=True, published="2.1.316")
    result = play(step(0), **path)
    assert result["state"] == "installing" and result["simulation"]["job"] == "install"
    result = play(reply(1), step(2, busy=True), **path)
    assert (result["source"], result["managed"], result["version"], result["state"], result["detail"]) == (
        "path", False, "2.1.220", "updating", "Waiting for a running turn to finish")
    result = play(step(3), **path)
    assert (result["source"], result["managed"], result["version"], result["latest"], result["update_available"]) == (
        "tools", True, "2.1.316", "2.1.316", False)
    assert result["simulation"]["job"] == "check" and result["state"] == "idle"
    result = play(dict(op="publish", at=base + 4, version="2.1.400"), reply(5), **path)
    assert result["update_available"] and result["latest"] == "2.1.400"
    result = play(step(6), **path)
    assert result["simulation"]["job"] == "update" and result["simulation"]["job_version"] == ""

    # A failed install leaves the path copy in use and retries with growing delays.
    events.clear()
    now, downloads = 0, 0
    for wait in (60, 120, 240, 480, 960, 1800, 1800):
        downloads += 1
        result = play(step(now), reply(now, error="npm exited 1:\n no network"), **path)
        assert (result["installed"], result["source"], result["managed"], result["state"], result["detail"]) == (
            True, "path", False, "failed", "npm exited 1: no network")
        assert result["simulation"]["retry_after"] == wait and result["simulation"]["copies"] == []
        result = play(step(now + wait - 5), **path)
        assert result["state"] == "failed" and result["simulation"]["job"] == ""
        assert result["simulation"]["downloads"] == downloads
        now += wait + 1
    result = play(step(now), reply(now), step(now), **path)
    assert result["source"] == "tools" and result["state"] == "idle" and result["simulation"]["retry_after"] == 0

    # A failed daily update waits the full half hour.
    daily = dict(source="tools", latest="2.1.316", checked=base)
    events.clear()
    result = play(step(0), reply(0, error="x"), step(1795), **daily)
    assert result["version"] == "2.1.300" and result["state"] == "failed"
    assert result["simulation"]["retry_after"] == 1800 and result["simulation"]["job"] == ""
    assert play(step(1801), **daily)["simulation"]["job"] == "update"

    # It waits for an hour without turns and never switches during one.
    events.clear()
    result = play(step(0), reply(1), step(2, quiet_s=59 * 60), step(3, quiet_s=61 * 60, busy=True), **daily)
    assert result["version"] == "2.1.300" and result["simulation"]["staged"] == "2.1.316"
    assert result["simulation"]["cold_since"] == base + 2
    warm = list(events)
    result = play(step(4, quiet_s=61 * 60), **daily)
    assert result["version"] == "2.1.316" and result["simulation"]["staged"] == ""
    assert result["simulation"]["cold_since"] == 0
    assert "no turn on this computer has used it for 61 minutes" in result["simulation"]["notes"][-1]

    # A pin set during that wait drops the update and its copy.
    events[:] = warm
    result = play(request(4, "pin"), step(5, quiet_s=61 * 60), **daily)
    assert result["version"] == result["pin"] == "2.1.300" and result["pinned"]
    trace = result["simulation"]
    assert trace["results"] == [dict(id="r1", state="done", message="Claude Code is pinned to 2.1.300")]
    assert trace["copies"] == [] and trace["staged"] == "" and trace["cold_since"] == 0 and trace["job"] == ""
    result = play(request(6, "unpin"), step(7), **daily)
    assert not result["pinned"] and result["pin"] == "" and result["simulation"]["job"] == "update"

    # The 48-hour limit survives a restart, which reuses the finished copy.
    events[:] = warm
    limit = 2 + 48 * 3600
    result = play(dict(op="restart", at=base + 10), step(11), step(limit - 60, quiet_s=300),
                  step(limit + 1, quiet_s=300, busy=True), **daily)
    assert result["simulation"]["staged"] == "2.1.316" and result["simulation"]["downloads"] == 1
    assert result["simulation"]["cold_since"] == base + 2 and result["version"] == "2.1.300"
    result = play(step(limit + 2, quiet_s=300), **daily)
    assert result["version"] == "2.1.316"
    assert "no turn running; sessions stayed warm for 48 hours" in result["simulation"]["notes"][-1]

    # Only a complete copy of the exact expected release is reused.
    copies = [dict(version="2.1.310", whole=True), dict(version="2.1.316", whole=False),
              dict(version="2.1.316", whole=True)]
    for options in (daily, dict(source="tools", pin="2.1.316", checked=base)):
        events.clear()
        trace = play(step(0), copies=copies, **options)["simulation"]
        assert trace["staged"] == "2.1.316" and trace["copies"] == ["2.1.316"] and trace["downloads"] == 0

    # An owner's Update asks for the newest release, keeps a waiting copy
    # until the switch, ignores warm sessions and moves an existing pin.
    result = play(request(1, "update"), copies=copies, **daily)
    assert (result["state"], result["simulation"]["results"][-1]["state"]) == ("updating", "queued")
    result = play(request(1, "update"), step(2), copies=copies, **daily)
    assert result["simulation"]["results"][-1]["message"] == "An update is already waiting"
    assert result["simulation"]["copies"] == ["2.1.316"] and result["simulation"]["downloads"] == 1
    result = play(dict(op="publish", at=base + 3, version="2.1.317"), reply(4), step(5), copies=copies, **daily)
    assert result["version"] == "2.1.317" and result["simulation"]["copies"] == []
    assert result["simulation"]["results"][-1] == dict(id="r1", state="done", message="Claude Code is at 2.1.317")
    events.clear()
    result = play(request(0, "update"), step(1), reply(2), step(3), source="tools", pin="2.1.300",
                  published="2.1.316", checked=base)
    assert result["version"] == result["pin"] == "2.1.316" and result["pinned"]

    # An update past a broken newest release takes the newest supported one below it.
    choice = dict(source="tools", checked=base, published="2.1.305", minimum="2.1.74", broken=["2.1.305", "2.1.304"])
    releases = ["2.1.70", "2.1.302", "2.1.303-beta.1", "2.1.303", "2.1.304", "2.1.305", "2.1.306"]
    events.clear()
    result = play(request(0, "update"), step(1), reply(2), step(3), releases=releases, **choice)
    assert result["version"] == "2.1.303"
    result = play(releases=["2.1.70"], **choice)
    assert result["version"] == "2.1.300" and result["state"] == "failed"
    assert result["simulation"]["results"][-1]["state"] == "failed"
    assert "no earlier release can be taken" in result["detail"] and result["simulation"]["downloads"] == 0

    # Owner actions refuse unknown actions and copies Tico did not install.
    events.clear()
    result = play(request(0, "nope"), request(0, "pin"), request(0, "unpin"))
    assert [(entry["state"], entry["message"]) for entry in result["simulation"]["results"]] == [
        ("failed", "This computer does not know that harness"),
        ("failed", "Claude Code was installed outside Tico; update it where it was installed"),
        ("done", "Claude Code follows the newest release again")]

    # A saved check holds for a day. A wake on an owned machine checks at once,
    # and retries a failed check in half an hour.
    events.clear()
    saved = dict(source="tools", checked=base)
    assert play(dict(op="restart", at=base), step(86399), **saved)["simulation"]["job"] == ""
    assert play(step(86400), **saved)["simulation"]["job"] == "check"
    events.clear()
    owned = dict(source="tools", owned=True, published="2.1.300")
    result = play(step(0), reply(1), dict(op="restart", at=base + 2), step(3), **owned)
    assert result["simulation"]["job"] == "check"
    result = play(reply(4, error="npm view failed"), step(5), **owned)
    assert result["state"] == "idle" and result["simulation"]["job"] == ""
    assert play(step(4 + 1801), **owned)["simulation"]["job"] == "check"
    fixture(harnesses={})


def doctor_candidates(obj, fixture, build):
    current = dict(bot="z", profile="recover", config=dict(runtime="codex"), computer_logins_v1=True)
    old = dict(current, config=dict(runtime="codex", harness="hermes"))
    archived = dict(old, state="archived", computer_logins_v1=False)
    other = dict(current, bot="a", profile="other")
    fixture(computer_logins=True, installed={"codex": True}, logins={"codex": {"state": "ready"}},
            assignments=[old, current, archived, other, dict(archived, bot="unused")],
            repositories={"repositories": [{"full_name": name} for name in
                          ("a-b/test_1.0", "owner.invalid/test", "owner_X/test", "owner/..", "owner/x/y")]})
    report = obj("doctor")
    assert report["readiness"]["engine"] == {"name": "blood", "build": build}
    assert list(report["readiness"]["bots"]) == ["a", "z"]
    assert [r["bot"] for r in report["checks"]] == ["a", "z"]
    assert all(r["profile"] == "test-1" and r["harness"] == "codex" and r["ready"] for r in report["checks"])
    assert [r["full_name"] for r in report["repositories"]] == ["a-b/test_1.0"]
    fixture(assignments=[current, dict(other, computer_logins_v1=False)])
    assert [r["profile"] for r in obj("doctor")["checks"]] == ["other", "recover"]
    fixture(computer_logins=False, assignments=[dict(current, profile="gone")])
    report = obj("doctor", expected=1)
    row = report["checks"][0]
    assert not row["ready"] and row["profile"] == "" and "not on this computer" in row["problems"][0]
    assert report["readiness"]["bots"]["z"]["problems"] == row["problems"]
    fixture(assignments=[dict(current, config=dict(runtime="pi"), probe=dict(installed=True, authenticated="ready"))])
    row = obj("doctor", expected=1)["checks"][0]
    assert not row["ready"] and "does not cover" in row["problems"][0]


def flight_phases(state, run):
    stamp = time.time()
    turn = dict(ts=stamp, kind="runner.turn", bot="ops", runtime="claude", outcome="completed", total_ms=9000)
    refresh = dict(claimed=0, prepared=400, refreshed=460, placed=500, acknowledged=600, done=9000)
    rows = [
        dict(turn, bot="stale-bot", ts=stamp - 9000),
        dict(turn, bot="other", total_ms=84000, phases=dict(claimed=0, placed=1200, harness_started=1500,
             first_output=6000, finished=80000, complete_posted=81000, done=84000)),
        dict(turn, runtime="codex", total_ms=76100, phases=dict(claimed=0, first_output=2000, model_done=30000,
             scrubbed=75000, saved=75100, finished=75100, flushed=75200, complete_posted=76000, done=76100)),
        dict(turn, phases=dict(refresh, fetch_skipped=420)),
        dict(turn, phases=dict(refresh, start_asked=5, fetched_first=1250, refreshed=1300, placed=1350, acknowledged=1600)),
        dict(ts=stamp, kind="runner.heartbeat", ok=True, tries=1, ms=4200),
        dict(ts=stamp, kind="runner.git", verb="fetch", repo="other", ms=9000),
        dict(ts=stamp, kind="runner.process", rss_bytes=50 * 1048576, dropped=3, turns=1),
    ]
    path = state / "flight.ndjson"
    path.write_text("\n".join(map(json.dumps, rows)))
    report = run("flight", "summary")
    for part in ("Turns: 4", "ops claude completed 9.0s prepared+0.4s refreshed+0.5s placed+0.5s",
                 "0.1s on the runner's recent fetch (1 turns), 0.9s fetching first (1 turns)",
                 "other claude completed 84.0s placed+1.2s", "first_output -> finished: 74.0s max",
                 "model_done -> scrubbed: 45.0s max", "model_done+30.0s scrubbed+75.0s finished+75.1s saved+75.1s flushed+75.2s",
                 "4.2s tries 1", "git fetch other 9.0s", "Dropped records: 3",
                 "Start-place asks before `started`: 1 of 2 turns asked at least once"):
        assert part in report, part
    assert "stale-bot" not in report
    path.unlink()


def login_status(run, obj, fixture):
    def check(runtime, **observation):
        fixture(logins={runtime: observation})
        return obj("login", "status", runtime)

    # Connect uses a five-minute deadline. Slow startup and missing links
    # are two hints, never terminal verdicts.
    waiting = dict(runtime="antigravity", state="waiting", synthetic=True)
    start = dict(state="starting", action="connect")
    for age in (0, 30, 90):
        assert check("antigravity", **start, elapsed_s=age) == waiting
    assert check("antigravity", **start, elapsed_s=91) == dict(waiting, hint="not_started")
    assert check("antigravity", **start, elapsed_s=130, first_output_s=100) == waiting
    assert check("antigravity", **start, elapsed_s=131, first_output_s=100) == dict(waiting, hint="no_link")
    assert check("antigravity", state="waiting", action="connect", elapsed_s=299, first_output_s=0) == waiting
    assert check("antigravity", **start, elapsed_s=300) == dict(waiting, state="expired")
    assert check("antigravity", state="starting", elapsed_s=300) == waiting
    assert check("antigravity", state="waiting", elapsed_s=900) == dict(waiting, state="expired")
    assert check("codex", state="ready", elapsed_s=901)["state"] == "ready"
    assert check("codex", state="finishing", elapsed_s=120, finishing_s=30)["state"] == "finishing"
    assert check("codex", state="finishing", elapsed_s=120, finishing_s=31)["state"] == "failed"
    assert check("codex", state="waiting", elapsed_s=900)["state"] == "expired"
    run("profile", "login", "test-1", "codex", expected=1)
    for status, expected in [(2, 2), (17, 17), (255, 255), (-1, 1), (256, 1)]:
        fixture(logins={"codex": dict(state="failed", exit_code=status)})
        assert "Synthetic login failed" in run("profile", "login", "test-1", "codex", expected=expected)
    base = 1_800_000_000
    activity = [dict(op="begin_login", runtime="antigravity", action="connect"),
                dict(op="observe", runtime="antigravity", state="printed", login_id=1, now=base+5),
                dict(op="report", runtime="codex", now=base+36)]
    fixture(accounts=dict(operations=activity))
    assert obj("login", "status", "antigravity") == dict(waiting, hint="no_link", account_state="signed_out")
    activity.append(dict(op="report", runtime="codex", now=base+300))
    fixture(accounts=dict(operations=activity))
    assert obj("login", "status", "antigravity") == dict(waiting, state="expired", account_state="signed_out")
    reply = dict(account=dict(type="chatgpt", email="demo@example.invalid"))
    switch = [dict(op="login", reply=reply), dict(op="begin_login", action="switch"),
              dict(op="verdict", login_id=1, accepted=True, reply=reply)]
    fixture(accounts=dict(operations=switch))
    assert obj("login", "status", "codex") == dict(runtime="codex", state="finishing", synthetic=True, account_state="ready")
    assert "Synthetic login ready" in run("profile", "login", "test-1", "codex")
    switch.append(dict(op="ack_login", login_id=1, status=200, server_state="cancelled"))
    fixture(accounts=dict(operations=switch))
    assert obj("login", "status", "codex") == dict(runtime="codex", state="cancelled", synthetic=True, account_state="ready")
    fixture(accounts={}, logins={})
    run("login", "status", "unknown", expected=2)
    run("login", "status", "codex", "--extra", expected=2)


def private_profile_peer(root, run, obj, fixture):
    """Exercise the same inherited home marker in selection and a real fixture child."""
    outside = root / "outside"
    outside.mkdir()
    (outside / "sentinel").write_text("unchanged")
    peer = root / "fake-provider"
    peer.write_text(r'''#!/usr/bin/python3
from pathlib import Path
import os
import sys

assert Path(".synthetic").is_file() and os.environ["TICO_SYNTHETIC"] == "1"
assert "FIXTURE_HIDDEN" not in os.environ
if sys.argv[1:] == ["claude", "auth", "login"]:
    assert os.environ["HOME"] == "profiles/test-1/claude"
    assert "CLAUDE_CONFIG_DIR" not in os.environ and "CODEX_HOME" not in os.environ
    target = Path(os.environ["HOME"]) / ".claude"
else:
    assert sys.argv[1:] == ["codex", "login"]
    assert os.environ["CODEX_HOME"] == "profiles/test-1/codex"
    assert os.environ["CLAUDE_CONFIG_DIR"] == "outside"
    target = Path(os.environ["CODEX_HOME"])
with (target / "fixture-login").open("x") as marker:
    marker.write("synthetic")
print("profile verified")
''')
    peer.chmod(0o700)
    fixture(profile_peer=True, profile_environment={"CLAUDE_CONFIG_DIR": "outside",
            "FIXTURE_HIDDEN": "hidden-synthetic-value"}, computer_logins=False)
    for runtime, profile, expected in [
        ("claude", "test-1", {"HOME": "profiles/test-1/claude"}),
        ("claude", "other", {"CLAUDE_CONFIG_DIR": "outside"}),
        ("codex", "test-1", {"CODEX_HOME": "profiles/test-1/codex", "CLAUDE_CONFIG_DIR": "outside"}),
    ]:
        fixture(assignment=dict(bot="demo", profile=profile, config=dict(runtime=runtime)))
        assert obj("profile", "select")["environment"] == expected
    for runtime, folder in [("claude", "claude/.claude"), ("codex", "codex")]:
        assert "Synthetic login ready" in run("profile", "login", "test-1", runtime, inherited=True)
        marker = root / "profiles/test-1" / folder / "fixture-login"
        assert marker.read_text() == "synthetic" and stat.S_IMODE(marker.stat().st_mode) == 0o600
        marker.unlink()
    run("profile", "login", "other", "claude", expected=2)
    replaced = root / "renamed-peer"
    peer.rename(replaced)
    peer.symlink_to(replaced)
    run("profile", "login", "test-1", "claude", expected=1, inherited=True)
    assert not (root / "profiles/test-1/claude/.claude/fixture-login").exists()
    peer.unlink()
    replaced.unlink()
    assert list(outside.iterdir()) == [outside / "sentinel"]
    assert (outside / "sentinel").read_text() == "unchanged"
    fixture(profile_peer=False, profile_environment={})


def main(binary):
    hub_commands(binary)
    with tempfile.TemporaryDirectory(prefix="blood-runner-", dir="/tmp") as work:
        root = Path(work)
        (root / ".synthetic").touch()
        config = root / "runner.json"
        sentinel = "hidden-synthetic-value"
        data = dict(runner_id="test", token="synthetic", url="http://127.0.0.1:41001",
                    projects_dir="projects", future=sentinel, capacity=4,
                    synthetic=dict(cpus=8, memory_mb=4096, logins={"codex": {"state": "ready"}}))

        def update(**changed):
            state = json.loads(config.read_text())
            state.update(changed)
            config.write_text(json.dumps(state))

        def fixture(**changed):
            setup = json.loads(config.read_text())["synthetic"]
            setup.update(changed)
            update(synthetic=setup)

        def run(*args, expected=0, stdin="", inherited=False):
            env = {"HOME": work, "PATH": "/usr/bin:/bin"}
            if inherited:
                env.update(CLAUDE_CONFIG_DIR="outside", FIXTURE_HIDDEN=sentinel)
            proc = subprocess.run([binary, *args], input=stdin, text=True, cwd=root, capture_output=True,
                                  timeout=15, env=env)
            assert sentinel not in proc.stdout + proc.stderr
            assert proc.returncode == expected, (args[0], proc.returncode, expected)
            return proc.stdout

        def obj(*args, expected=0):
            return json.loads(run(*args, expected=expected))

        assert run("--release") == "dev\n"
        build = run("--build-id").strip()
        check_build_id(build)
        assert run("--version").startswith("tico-runner 0.5.4")
        assert "--team TEAM" in run("adopt", "--help")
        assert "profile add NAME" in run("help", "profile", "add")
        assert "--since" in run("flight", "summary", "-h")
        assert run("git-credential", "store") == ""
        assert run("git-credential", "--socket", "unused", "erase", "--bot", "demo") == ""
        run("git-credential", "get", expected=2)
        run("git-credential", "store", "erase", expected=2)
        run("git-credential", "--bot", "a", "--bot", "b", "erase", expected=2)
        run("worktree", "add", "fixture/project", "--task", expected=2)
        run("worktree", "add", "fixture/project", "--task", "one", "extra", expected=2)
        archive = root / "archive"
        archive.mkdir()
        (archive / "flight.ndjson").write_text(json.dumps(dict(ts=time.time(), kind="runner.start")))
        assert "Runner starts: 1" in run("flight", "summary", "--since=1h", "--dir", "archive")
        assert "Runner starts: 1" in run("flight", "summary", "--dir=archive")
        (root / "alias").symlink_to(archive)
        nested = archive / "saved"
        nested.mkdir()
        (nested / "flight.ndjson.4").write_text(json.dumps(dict(ts=time.time(), kind="runner.start")))
        (archive / "shortcut").symlink_to(nested)
        assert "Runner starts: 1" in run("flight", "summary", "--dir=./archive/saved/", "--since=2d")
        assert "No flight file" in run("flight", "summary", "--dir", "archive/missing")
        for option in [("--dir", "alias"), ("--dir", ".."), ("--dir", "--since"),
                       ("--dir", "alias/saved"), ("--dir", "archive/shortcut"),
                       ("--dir", "archive/flight.ndjson"), ("--dir", "archive/../archive/saved"),
                       ("--dir", str(nested)),
                       ("--dir", "archive", "--dir", "archive"),
                       ("--since", "1m", "--dir", "archive", "--since", "2m")]:
            run("flight", "summary", *option, expected=2)
        run("flight", "summary", expected=2)
        assert not config.exists()
        config.write_text(json.dumps(data))
        config.chmod(0o600)

        assert obj("config", "status") == dict(machine_capacity=4, turn_limit=4, routine_limit=3)
        assert obj("config", "migrate")["machine_capacity"] == 12
        update(capacity=4, turn_limit=0)
        assert obj("config", "migrate") == dict(machine_capacity=4, turn_limit=0, routine_limit=0)
        update(capacity="400", turn_limit=400)
        assert obj("config", "status") == dict(machine_capacity=256, turn_limit=256, routine_limit=255)
        assert obj("profile", "list") == dict(profiles={}, default_profile="")
        for name in ["", "../path", "a--b", "A", "a-", "-a", "Bad Name", "a_", "a" * 81]:
            run("profile", "add", name, expected=2)
        added = obj("--config", "runner.json", "profile", "add", "test-1")
        assert added == dict(profile="test-1", default_profile="test-1", dir="profiles/test-1",
                             share_operator=False)
        folder = root / "profiles/test-1"
        assert (folder / "claude/.claude").is_dir() and (folder / "codex").is_dir()
        assert stat.S_IMODE((folder / "profile.json").stat().st_mode) == 0o600
        assert json.loads((folder / "profile.json").read_text()) == dict(name="test-1", share_operator=False)
        assert obj("profile", "list") == dict(default_profile="test-1",
            profiles={"test-1": dict(dir="profiles/test-1", share_operator=False)})
        assert json.loads(config.read_text())["future"] == sentinel
        assert obj("profile", "add", "other", "--share-operator")["default_profile"] == "test-1"
        assert set(obj("profile", "list")["profiles"]) == {"test-1", "other"}
        assert "Synthetic login ready" in run("profile", "login", "test-1", "codex")
        run("profile", "login", "other", "codex", expected=2)
        update(default_profile="other")
        run("profile", "login", "other", "codex", expected=2)
        update(default_profile="test-1")
        for unsupported in ("pi", "antigravity", "claude-code", "unknown"):
            run("profile", "login", "test-1", unsupported, expected=2)
        run("profile", "login", "missing", "codex", expected=2)
        fixture(installed={"claude-code": False}, logins={"claude": {"state": "ready"}})
        run("profile", "login", "test-1", "claude", expected=2)
        fixture(installed={"claude-code": True})
        assert "Signing in to claude for profile test-1 in profiles/test-1/claude" in run(
            "profile", "login", "test-1", "claude")
        fixture(logins={"claude": {"state": "ready"}, "codex": {"state": "ready"}})
        private_profile_peer(root, run, obj, fixture)
        run("profile", "assign", "test-1", expected=2)
        run("profile", "remove", "test-1", expected=2)
        obj("profile", "add", "server")
        obj("profile", "add", "--share-operator", "unused")
        update(bot_profiles={"ops": "other", "demo": "unused"})
        local = dict(bot="ops", config=dict(runtime="codex"))
        assigned = dict(local, profile="server")
        for current in (False, True, False):
            fixture(computer_logins=current, assignment=dict(assigned, computer_logins_v1=current))
            row = obj("profile", "select")
            name = "test-1" if current else "server"
            assert row["name"] == name and row["environment"] == {"CODEX_HOME": f"profiles/{name}/codex"}
            binding = json.dumps([f"profiles/{name}", False]).encode()
            assert row["binding"] == hashlib.sha256(binding).hexdigest()
        fixture(computer_logins=True, assignment=local)
        shared = obj("profile", "select")
        assert shared["name"] == "other" and shared["environment"] == {}
        assert shared["binding"] == hashlib.sha256(json.dumps(["profiles/other", True]).encode()).hexdigest()
        fixture(assignment=assigned)
        assert obj("profile", "select")["name"] == "server"
        fixture(assignment=dict(local, bot="unmapped", config=dict(runtime="claude")))
        default = obj("profile", "select")
        assert default["name"] == "test-1" and default["environment"] == {"HOME": "profiles/test-1/claude"}
        fixture(assignment=dict(assigned, config=dict(runtime="claude")))
        assert obj("profile", "select")["environment"] == {"HOME": "profiles/server/claude"}
        fixture(assignment=dict(assigned, profile="gone"))
        assert obj("profile", "select") is None
        assert obj("profile", "remove", "unused") == {"removed": True}
        assert obj("profile", "remove", "server") == {"removed": True}
        assert not (root / "profiles/server").exists() and not (root / "profiles/unused").exists()
        assert json.loads(config.read_text())["bot_profiles"] == {"ops": "other"}
        registered = json.loads(config.read_text())["profiles"]
        registered["foreign"] = {"dir": "profiles/test-1"}
        update(profiles=registered)
        assert obj("profile", "remove", "foreign") == {"removed": False}
        assert folder.is_dir() and "foreign" not in obj("profile", "list")["profiles"]
        obj("profile", "add", "recover")
        previous = json.loads(config.read_text())["profiles"]
        update(profiles={k: v for k, v in previous.items() if k != "recover"})
        previous["unsafe"] = dict(dir="profiles/unsafe")
        previous["foreign"] = dict(dir="../elsewhere")
        fixture(previous_registration=dict(profiles=previous, bot_profiles={"ops": "recover", "new": "recover"},
                                           default_profile="recover", runner_id="old", url="https://example.invalid"))
        assert obj("config", "restore") == dict(restored=1)
        assert obj("config", "restore") == dict(restored=0)
        restored = json.loads(config.read_text())
        assert restored["default_profile"] == "test-1" and restored["runner_id"] == "test"
        assert set(restored["profiles"]) == {"test-1", "other", "recover"}
        assert restored["bot_profiles"] == {"ops": "other", "new": "recover"}
        assert restored["url"] == data["url"] and restored["future"] == sentinel

        uid = "0123456789abcdef0123456789abcdef"
        expected_id = hashlib.sha256(b"tico:device-id:v1\0" + bytes.fromhex(uid)).hexdigest()
        for raw in [uid, uid.upper() + "\n", "01234567-89AB-CDEF-0123-456789ABCDEF"]:
            fixture(device=dict(uuid=raw))
            assert obj("config", "device")["device_id"] == expected_id
        fixture(device=dict(uuid="1" + uid[1:]))
        assert obj("config", "device")["device_id"] not in (None, expected_id)
        for raw in ["", "uninitialized", "0" * 32, "f" * 32, "x" * 32]:
            fixture(device=dict(uuid=raw))
            assert obj("config", "device")["device_id"] is None
        serial = f'"IOPlatformSerialNumber" = "{uid}"'
        fixture(device=dict(ioreg=serial))
        assert obj("config", "device")["device_id"] is None
        fixture(device=dict(ioreg=serial + f'\n"IOPlatformUUID" = "{uid}"'))
        assert obj("config", "device")["device_id"] == expected_id
        fixture(kind="docker")
        assert obj("config", "device")["device_id"] is None
        fixture(kind="fixture", migration=dict(pending=True, runtime="claude", own=["OWN", "HUB_TOKEN"],
                process=["SEARCH_KEY"], shared=["CERT", "SHARED", "OPENAI_API_KEY", "OWN"], files=["CERT"],
                declared=[{"env": "SEARCH_KEY"}], team=["ANTHROPIC_API_KEY"]))
        assert obj("config", "grants") == [
            dict(env="OWN", kind="api_key", source="own"),
            dict(env="SEARCH_KEY", kind="api_key", source="process"),
            dict(env="CERT", kind="file", source="shared"),
            dict(env="SHARED", kind="api_key", source="shared"),
            dict(env="ANTHROPIC_API_KEY", kind="api_key", source="team"),
        ]
        fixture(migration=dict(pending=False, own=["OWN"]))
        assert obj("config", "grants") == []
        (root / "profiles/unsafe").symlink_to(folder)
        run("profile", "add", "unsafe", expected=2)
        login_status(run, obj, fixture)

        assert obj("screen", "status") == dict(screen="off", set_by="runner config")
        fixture(cloud=True)
        assert obj("screen", "status")["set_by"] == "cloud machine"
        assert obj("screen", "off")["screen"] == "off"
        missing = obj("screen", "on")
        assert not missing["available"] and missing["reason"] == "Missing Xvfb, x11vnc, a window manager"
        fixture(screen_env="0")
        assert obj("screen", "status") == dict(screen="off", set_by="TICO_SCREEN")
        fixture(os="macos", screen_env=" ")
        assert obj("screen", "status") == dict(screen="on", set_by="runner config", available=False,
                                               reason="Linux only for now")
        fixture(os="linux", screen_tools={"Xvfb": True, "x11vnc": True, "matchbox-window-manager": True})
        assert obj("screen", "status")["available"]
        fixture(screen_env="yes", screen_tools={"Xvfb": True, "x11vnc": True, "openbox": True})
        override = obj("screen", "off")
        assert override["screen"] == "on" and override["set_by"] == "TICO_SCREEN"
        assert override["note"] == "TICO_SCREEN is set and wins over this setting"
        assert "note" not in obj("screen", "status")
        assert (override["width"], override["height"]) == (1440, 900)
        assert json.loads(config.read_text())["screen"] is False
        assert stat.S_IMODE(config.stat().st_mode) == 0o600
        assert json.loads(config.read_text())["future"] == sentinel

        request = "protocol=https\nhost=git.invalid\npath=example/project.git\n\n"
        fixture(git_host="git.invalid")
        assert run("git-credential", "get", stdin=request) == "quit=true\n"
        fixture(git_grant="example/project")
        assert run("git-credential", "--bot", "test", "get", stdin=request) == (
            "username=x-access-token\npassword=synthetic\n")
        assert run("git-credential", "store", stdin=request) == ""
        assert run("git-credential", "get", stdin=request.replace("https", "http")) == ""
        assert run("git-credential", "get", stdin=request.replace("git.invalid", "other.invalid")) == ""

        fixture(assignments=[dict(bot="demo", config=dict(runtime="codex", harness="hermes"))],
                repositories={"repositories": [{"full_name": "Org/Repo"}, {"full_name": "../bad"}]})
        doctor = obj("doctor", expected=1)
        assert list(doctor) == ["runner_id", "checks", "readiness", "repositories", "credentials_directory", "note"]
        assert doctor["checks"][0]["bot"] == "demo" and doctor["checks"][0]["ready"] is False
        assert isinstance(doctor["readiness"]["runtimes"], dict) and isinstance(doctor["readiness"]["bots"]["demo"], dict)
        assert "does not run the hermes harness" in doctor["checks"][0]["problems"][0]
        assert doctor["credentials_directory"] == "projects/secrets"
        assert doctor["repositories"] == [dict(full_name="Org/Repo", state="cloning", size_mb=0, last_fetch=None)]
        doctor_harnesses(obj, fixture)
        harness_versions(obj, fixture)
        harness_updates(obj, fixture)
        doctor_candidates(obj, fixture, build)
        fixture(assignments=[dict(bot="demo", config=dict(runtime="codex"))],
                installed={"codex": True}, logins={"codex": {"state": "ready"}})
        assert obj("doctor")["readiness"]["bots"]["demo"]["ready"] is True
        login = dict(op="login", reply={"account": {"type": "chatgpt", "email": "demo@example.invalid"}})
        fixture(accounts=dict(operations=[login, dict(op="reject"), dict(op="logout", profile="test-1")]))
        assert obj("login", "status", "codex")["state"] == "rejected"
        report = obj("doctor", expected=1)
        assert report["checks"][0]["sign_in"] == "failed" and "example.invalid" not in json.dumps(report)
        assert "signed_out" in run("profile", "login", "test-1", "codex", expected=1)
        fixture(accounts=dict(operations=[login, dict(op="reject"), dict(op="report", now=1800000300)]))
        assert obj("doctor")["readiness"]["bots"]["demo"]["ready"] is True

        run("flight", "summary", "--since", "-3m", expected=2)
        run("flight", "summary", "--dir", "..", expected=2)
        assert "No flight file" in run("flight", "summary")
        state = root / "state-test"
        state.mkdir()
        stamp = time.time()
        records = [
            dict(ts=stamp - 3600, kind="runner.turn"),
            dict(ts=datetime.now(timezone.utc).isoformat(), kind="runner.start"),
            dict(ts=stamp, kind="runner.turn", bot="demo", runtime="codex", outcome="completed",
                 total_ms=1700, phases={"claimed": 0, "acknowledged": 500, "done": 1700}),
            dict(ts=stamp, kind="runner.heartbeat", ok=False, status=503, ms=1900, tries=2),
            dict(ts=stamp, kind="runner.git", verb="fetch", ms=4300, argv=[sentinel]),
            dict(ts=stamp, kind="runner.process", rss_bytes=123 * 1048576, dropped=7),
        ]
        (state / "flight.ndjson.1").write_text("\n".join(map(json.dumps, records[:3])))
        (state / "flight.ndjson").write_text("invalid\n" + "\n".join(map(json.dumps, records[3:])))
        report = run("flight", "summary", "--since", "1.5m")
        for expected in ["Runner starts: 1", "Turns: 1", "demo codex completed 1.7s",
                         "acknowledged -> done: 1.2s max", "1 failed", "git fetch", "123 MB peak",
                         "Dropped records: 7"]:
            assert expected in report, expected

        state.chmod(0o700)
        current = state / "flight.ndjson"
        current.unlink()
        (state / "flight.ndjson.1").unlink()
        flight_phases(state, run)
        git = dict(kind="runner.git", argv=["git", "-C", "projects/demo", "-c", sentinel,
                                             "log", "-p", "--since=" + sentinel], ms=2000)
        fixture(flight=True, flight_bytes=128, flight_rows=[git] * 7 + [dict(git, ms=1999)])
        assert obj("flight", "record") == {"written": 7}
        files = sorted(state.glob("flight.ndjson*"))
        assert len(files) == 5 and files[-1].name == "flight.ndjson.4"
        for path in files:
            assert path.stat().st_mode & 0o077 == 0
            content = path.read_text()
            assert sentinel not in content and len(content.splitlines()) == 1
            row = json.loads(content)
            assert row["verb"] == "log" and row["repo"] == "demo" and "argv" not in row
        previous = current.read_bytes()
        files[-1].unlink()
        files[-1].mkdir()
        assert obj("flight", "record") == {"written": 0} and current.read_bytes() == previous


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve(strict=True))
