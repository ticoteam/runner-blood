"""Metadata only. All commands receive synthetic provider replies on stdin."""
import json
from pathlib import Path
import stat
import subprocess
import sys
import tempfile

NOW = 1_800_000_000
EMAIL = "demo@example.invalid"
CHAT = dict(account=dict(type="chatgpt", email=EMAIL, planType="plus"))
LOGIN = dict(op="login", reply=CHAT)
WEEK = dict(op="usage", window_minutes=10080, used_percent=100, resets_at=NOW + 3600)
FLAGS = dict(sources=True, attempts=True, models=True)


def identity(run):
    rows = run([
        dict(op="login", loggedIn=True,
             reply=dict(loggedIn=True, email=EMAIL, authMethod="claude.ai",
                        subscriptionType="max", orgName="Acme Ltd", ignored="SENTINEL")),
        dict(op="login", reply=dict(loggedIn=False, email=EMAIL)),
        dict(op="login", reply=dict(loggedIn=True, email="sk-fixture@example.invalid",
                                    orgName="eyJfixture", subscriptionType="sk-plan")),
        dict(op="login", reply=dict(loggedIn=True, authMethod="api_key")),
    ], runtime="claude")
    assert [r["account"] for r in rows] == [
        dict(email=EMAIL, plan="max", org="Acme Ltd"), None, None, dict(kind="api_key")]
    rows = run([
        LOGIN, dict(op="plan", plan="pro"), dict(op="start_read"),
        dict(op="start_read"), dict(op="read", generation=1, failed=True),
        dict(op="start_read", now=NOW + 599), dict(op="start_read", now=NOW + 600),
        dict(op="read", generation=1, reply=dict(account=dict(type="apiKey"))),
        dict(op="logout"),
    ])
    assert rows[0]["account"] == dict(email=EMAIL, kind="subscription", plan="plus")
    assert rows[1]["account"] == dict(email=EMAIL, kind="subscription", plan="pro")
    assert rows[1]["checked_at"] is None
    assert [r["state"] for r in rows[2:7]] == ["started", "busy", "failed", "throttled", "started"]
    assert rows[7]["account"] == dict(kind="api_key")
    assert rows[-1]["account"] is None and not rows[-1]["signed_in"]
    rows = run([
        dict(op="start_read"), LOGIN, dict(op="read", reply=dict(account=None), generation=0),
        dict(WEEK, generation=0), dict(op="start_read"), dict(op="logout"),
        dict(op="read", reply=CHAT, generation=1), dict(op="login", generation=1, reply=CHAT),
    ])
    assert rows[2]["state"] == rows[3]["state"] == "stale"
    assert rows[2]["signed_in"] and "weekly" not in rows[3]
    assert all(r["state"] == "stale" and r["account"] is None for r in rows[-2:])
    rows = run([
        LOGIN, WEEK, dict(op="start_read"),
        dict(op="read", generation=1, reply=dict(account=dict(type="chatgpt", email="new@example.invalid"))),
    ])
    assert rows[2]["weekly"] and "weekly" not in rows[3]


def limits(run):
    rows = run([
        LOGIN, dict(WEEK, origin="subscription", subscription_id="team", attempt_id="job"),
        dict(op="usage", window_minutes=300, used_percent=23, origin="login"),
        dict(op="usage", scope="model", used_percent=30),
        dict(op="report", flags=dict(sources=True)), dict(op="report", flags=FLAGS),
        dict(op="report", now=NOW + 3600), dict(op="logout"),
    ])
    assert rows[3]["weekly"]["used_percent"] == 100 and "origin" not in rows[3]["weekly"]
    assert rows[3]["five_hour"]["used_percent"] == 23 and rows[3]["account"]["plan"] == "plus"
    assert "model_weekly" not in rows[3] and "attempt_id" not in rows[4]["weekly"]
    assert rows[5]["model_weekly"]["used_percent"] == 30
    assert rows[5]["weekly"]["subscription_id"] == "team" and rows[5]["weekly"]["attempt_id"] == "job"
    assert rows[5]["five_hour"]["origin"] == "login"
    assert rows[5]["limits_reset"] == "2027-01-15T09:00:00+00:00"
    assert rows[6]["limits_reset"] is None and "weekly" not in rows[7]
    week = dict(windowDurationMins=10080, usedPercent=100, resetsAt=NOW + 3600)
    rows = run([dict(op="refresh", reply=r) for r in (
        dict(rateLimits=dict(limitId="codex", secondary=week)),
        dict(rateLimits=dict(secondary=dict(week, resetsAt=NOW - 1))),
        dict(rateLimitsByLimitId=dict(other={})),
        dict(rateLimits=dict(primary=week, secondary=week)),
    )])
    assert [r["state"] for r in rows] == ["succeeded", "failed", "unavailable", "unavailable"]
    assert rows[0]["weekly"]["status"] == "rejected" and rows[0]["weekly"]["used_percent"] == 100
    assert rows[0]["weekly"]["resets_at"] == "2027-01-15T09:00:00+00:00"
    info = dict(unifiedWindows=dict(seven_day=dict(utilization=.42, resetsAt=NOW + 3600),
                                    five_hour=dict(utilization=.03, resetsAt=NOW + 600)))
    rows = run([dict(op="refresh", reply=r) for r in (
        [dict(type="rate_limit_event", rate_limit_info=info)], "bad",
        [dict(type="rate_limit_event", rate_limit_info=dict(rateLimitType="five_hour"))],
    )], runtime="claude")
    assert rows[0]["weekly"]["used_percent"] == 42 and rows[0]["five_hour"]["used_percent"] == 3
    assert [r["state"] for r in rows] == ["succeeded", "failed", "failed"]
    reading = dict(WEEK, profile="", used_percent=40, flags=FLAGS)
    rows = run([
        dict(reading, origin="subscription", subscription_id="sub-a", plan_type="pro"),
        dict(reading, origin="subscription", subscription_id=""),
        dict(reading, origin="login", subscription_id="sub-a"),
        reading,
        dict(reading, scope="model", window_minutes=None, used_percent=100, status="rejected"),
        dict(reading, window_minutes=300, status="rejected", used_percent=None),
        dict(reading, status="rejected", used_percent=None, resets_at=NOW + 90000),
        dict(op="report", profile="other"), dict(op="logout", profile=""),
    ], runtime="claude")
    assert [(r["weekly"]["origin"], r["weekly"]["subscription_id"]) for r in rows[:4]] == [
        ("subscription", "sub-a"), (None, None), ("login", None), (None, None)]
    assert rows[4]["limits_reset"] is None and rows[4]["model_weekly"]["used_percent"] == 100
    assert rows[5]["five_hour"]["used_percent"] is None and rows[5]["account"]["plan"] == "pro"
    assert rows[5]["limits_reset"] == rows[5]["five_hour"]["resets_at"]
    assert rows[6]["limits_reset"] == rows[6]["weekly"]["resets_at"]
    assert all("weekly" not in r and "five_hour" not in r for r in rows[-2:])


def gemini(run):
    def bucket(left, **extra):
        return dict(remaining_fraction=left, window="weekly", **extra)

    def reply(*buckets):
        return dict(status="SUCCESS", command=dict(name="usage", data=dict(groups=[
            dict(name="Other", buckets=[bucket(0)]), dict(name="Gemini", buckets=buckets)])))

    data = reply(bucket(.8), bucket(.35), bucket(0, disabled=True))
    consumed = reply(bucket(0, reset_time="2027-01-15T09:00:00Z"))
    rows = run([
        dict(op="refresh", reply=data), dict(op="refresh", reply=consumed, now=NOW + 599),
        dict(op="refresh", profile="other", reply=consumed),
        dict(op="refresh", reply=consumed, now=NOW + 600),
    ], runtime="agy")
    assert rows[0]["weekly"]["used_percent"] == 65 and rows[0]["weekly"]["resets_at"] is None
    assert rows[1]["state"] == "throttled"
    assert rows[2]["weekly"]["used_percent"] == rows[3]["weekly"]["used_percent"] == 100
    assert rows[3]["weekly"]["resets_at"] == "2027-01-15T09:00:00+00:00"
    for bad in [dict(data, status="ERROR"), dict(data, command=dict(name="other")), reply(bucket(2))]:
        assert "weekly" not in run([dict(op="refresh", reply=bad)], runtime="agy")[0]


def flows(run):
    start = dict(op="begin_login", action="connect")
    seen = dict(op="observe", login_id=1)
    verdict = dict(op="verdict", login_id=1, accepted=True)
    replacement = dict(account=dict(type="chatgpt", email="other@example.invalid"))
    rows = run([
        LOGIN, start, start, dict(seen, state="prompt"),
        dict(seen, state="oauth_error"), dict(seen, state="unrelated", retry_prompt=True),
        dict(seen, state="oauth_error", retry_prompt=True, reason="rejected"),
        dict(seen, state="oauth_error", retry_prompt=True, reason="network"),
        dict(verdict, reply=replacement), dict(start, action="switch"),
        dict(verdict, reply=replacement), dict(verdict, login_id=2, accepted=False),
        dict(start, action="switch"), dict(verdict, login_id=3, reply=replacement),
        dict(start, action="sign_out"), dict(verdict, login_id=4),
    ])
    assert rows[2]["state"] == "busy"
    assert all(row["login_state"] == "waiting" for row in rows[3:6])
    assert rows[6]["state"] == "oauth_code_rejected" and rows[7]["state"] == "oauth_network_error"
    assert rows[8]["login_state"] == "connected" and rows[8]["account"]["email"] == EMAIL
    assert rows[10]["state"] == "stale"
    assert rows[11]["account"]["email"] == EMAIL and rows[11]["probe_requests"] == 3
    assert rows[13]["account"]["email"] == "other@example.invalid"
    assert rows[15]["account"] is None and rows[15]["probe_requests"] == 5
    rows = run([start, dict(op="report", now=NOW + 30), verdict], runtime="antigravity")
    assert rows[1]["login_state"] == "unreachable" and rows[2]["state"] == "stale"
    rows = run([start, dict(op="report", now=NOW + 900), verdict])
    assert rows[1]["login_state"] == "expired" and rows[2]["state"] == "stale"
    remove = dict(op="remove", subscription_id="a", verified=True)
    held = dict(op="hold", subscription_id="a", host="worker", revision=1)
    rows = run([LOGIN, held, remove, dict(held, op="release"), dict(remove, verified=False), remove])
    assert rows[2]["state"] == "busy" and rows[4]["state"] == "unverified"
    assert rows[4]["signed_in"] and not rows[5]["signed_in"]


def subscription_homes(binary, root):
    def exercise(events):
        result = subprocess.run([binary, "accounts"], cwd=root, input=json.dumps(dict(homes=events)),
                                capture_output=True, text=True, check=True, timeout=15)
        return json.loads(result.stdout)

    hold = dict(op="hold", host="one", subscription_id="team", revision=8)
    other = dict(hold, host="two")
    rows = exercise([
        dict(hold, op="candidate"), dict(hold, removed=True), hold, other,
        dict(hold, op="release"), dict(other, op="publish", revision=9, refused=True),
        dict(other, op="inspect"), dict(other, op="publish", revision=10),
    ])
    assert rows[:2] == [dict(state="deferred"), dict(state="unavailable")]
    assert rows[2]["home"] == rows[3]["home"] and rows[3]["holders"] == 2
    assert rows[4]["active"] and rows[4]["holders"] == 1
    assert rows[5]["state"] == "refused" and rows[6]["revision"] == 8
    shared = root / rows[2]["home"]
    marker = shared / "revision.json"
    assert stat.S_IMODE(shared.stat().st_mode) == 0o700 and stat.S_IMODE(marker.stat().st_mode) == 0o600
    assert marker.read_text() == "10"
    saved = shared / "sessions/fixture"
    saved.write_text("synthetic")
    assert exercise([]) == [] and not marker.exists() and saved.read_text() == "synthetic"
    rows = exercise([hold, other, dict(hold, op="release"), dict(other, op="release")])
    assert rows[2]["active"] and not rows[3]["active"] and not marker.exists() and saved.exists()
    rows = exercise([dict(hold, style="external")])
    assert not rows[0]["active"] and not marker.exists() and saved.exists()
    rows = exercise([dict(hold, style="attempt"), dict(hold, op="retain"), dict(hold, op="release")])
    assert rows[0]["active"] and rows[1]["state"] == "unavailable"
    assert not (root / rows[0]["home"]).exists()
    claude = dict(hold, runtime="claude")
    peer = dict(claude, host="two")
    rows = exercise([hold, claude, peer, dict(claude, op="retain"), dict(peer, op="publish", revision=11)])
    assert rows[1]["command_login"] and not rows[2]["command_login"]
    assert rows[1]["home"] != rows[2]["home"] and rows[3]["retained"]
    for r in rows[1:3]:
        assert (root / r["home"] / "revision.json").read_text() == "11"
    assert marker.read_text() == "8"
    rows = exercise([dict(hold, style="key"), claude, dict(claude, op="retain"), dict(claude, op="release")])
    assert not rows[1]["command_login"] and not (root / rows[1]["home"]).exists()
    agy = dict(hold, runtime="antigravity")
    rows = exercise([agy, dict(agy, host="two"), dict(agy, op="release")])
    assert rows[0]["conversation"] == "one" and rows[0]["modes"] == ["unified", "legacy"]
    assert rows[0]["home"] != rows[1]["home"] and not (root / rows[0]["home"]).exists()
    target = root / "outside"
    target.mkdir()
    dummy = target / "revision.json"
    dummy.write_text("17")
    (root / "subscription-fixture/slot-codex--linked").symlink_to(target)
    assert exercise([dict(hold, subscription_id="linked")]) == [dict(state="unsafe")]
    assert dummy.read_text() == "17"


def owners(run):
    first = dict(host="first", subscription_id="a")
    second = dict(host="second", subscription_id="a")
    rows = run([
        dict(first, op="hold", revision=1), dict(first, op="wait", revision=1),
        dict(second, op="hold", revision=2), dict(first, op="wait", revision=1),
        dict(first, op="hold", subscription_id="b", revision=3),
        dict(second, op="publish", revision=3, refused=True),
        dict(second, op="publish", revision=4), dict(first, op="wait", revision=2),
        dict(first, op="release"), dict(first, op="publish", revision=5),
        dict(second, op="release"), dict(first, op="hold", subscription_id="b", revision=3),
    ])
    assert [r["state"] for r in rows] == [
        "ok", "waiting", "ok", "changed", "busy", "refused", "ok", "changed", "ok", "unowned", "ok", "ok"]
    assert rows[3]["revision"] == rows[5]["revision"] == 2 and rows[7]["revision"] == 4
    assert rows[8]["holders"] == 1 and rows[10]["revision"] == rows[10]["holders"] == 0
    rows = run([
        dict(op="reject", bot="a"), dict(op="report", bot="b"), dict(op="grants", bot="a", revision=1),
        dict(op="reject", bot="a"), dict(op="grants", bot="a", revision=1),
        dict(op="report", bot="a", now=NOW + 300), dict(op="reject"), dict(op="report", bot="b"),
    ], runtime="pi")
    assert [r["rejected"] for r in rows] == [True, False, False, True, True, False, True, True]
    rows = run([dict(LOGIN, profile="one"), dict(LOGIN, profile="two"),
                dict(op="logout", profile="one"), dict(op="report", profile="two")])
    assert not rows[-2]["signed_in"] and rows[-1]["signed_in"]


if __name__ == "__main__":
    binary = Path(sys.argv[1]).resolve()
    with tempfile.TemporaryDirectory(prefix="blood-runner-", dir="/tmp") as work:
        (Path(work) / ".synthetic").touch()

        def run(operations, runtime="codex"):
            payload = dict(operations=[dict(runtime=runtime, **op) for op in operations])
            result = subprocess.run([binary, "accounts"], cwd=work, input=json.dumps(payload),
                                    capture_output=True, text=True, check=True, timeout=10)
            assert "SENTINEL" not in result.stdout + result.stderr
            rows = json.loads(result.stdout)
            assert len(rows) == len(operations)
            return rows

        identity(run)
        limits(run)
        gemini(run)
        flows(run)
        owners(run)
        subscription_homes(binary, Path(work))
