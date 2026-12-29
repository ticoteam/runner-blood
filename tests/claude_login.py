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


if sys.argv[2] == "-p":
    assert sys.argv[2:] == [
        "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
        "--setting-sources", "project,local", "--no-session-persistence", "--strict-mcp-config",
        "--settings", '{"disableAllHooks":true}',
    ]
    assert os.environ["HOME"] == os.environ["CLAUDE_CONFIG_DIR"] == "."
    assert all(k not in os.environ for k in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL",
                                             "CLAUDE_CODE_OAUTH_TOKEN", "TICO_FIXTURE_HOME"))
    here = Path.cwd()
    assert here.parent == root and here.name.startswith(".page-") and not (here.stat().st_mode & 0o077)
    assert not list(here.iterdir())
    assert json.loads(sys.stdin.readline()) == dict(type="control_request", request_id="tico-models",
                                                  request=dict(subtype="initialize"))
    assert not sys.stdin.read()
    name = os.environ["TICO_SYNTHETIC_CASE"]
    with (root / "model-probes").open("a") as record:
        print(name, file=record)

    def row(slug, name, *efforts, overflow=False, alias="model"):
        return dict(value=alias, resolvedModel=slug, displayName=name, overflow=overflow,
                    supportedEffortLevels=list(efforts))

    levels = ["low", "medium", "high", "xhigh", "max"]
    rows = [row("claude-opus-5-6", "Default (recommended)", "high", "max", alias="default"),
            row("claude-sonnet-5-6", "Sonnet 5.6", "high")]
    if name == "empty":
        rows = []
    elif name == "oversized":
        rows = [row(f"claude-{i}", "Model") for i in range(101)]
    elif name == "alias":
        rows = [row("claude-opus-5", "Opus 5", overflow=True), row("claude-opus-5", "Opus")]
    elif name == "detailed":
        rows = [
            row("claude-opus-5-5", "Default (recommended)", *levels, alias="default"),
            row("claude-opus-5-5", "Opus 5.5", *levels), row("claude-fable-5-2", "Fable 5.2", *levels),
            row("claude-fable-5-1", "Fable 5.1", "low", "high", "ultra", overflow=True),
            row("claude-haiku-4-5-20251001", "Haiku 4.5", overflow=True),
            row("claude-opus-4-6", "Opus 4.6", "low", "medium", "high", "max", overflow=True),
            row("claude-next-20260101", "Next"), row("invalid-model:0", "Invalid"), dict(value="sonnet"),
        ]
    elif name in ("single", "badexit"):
        rows = [row("claude-opus-5-5", "Opus 5.5", "high")]
    emit(type="system", subtype="hook")
    emit(type="control_response", response=dict(request_id="another", response=dict(models=[])))
    result = {"commands": []} if name == "missing" else {"models": rows}
    emit(type="control_response", response=dict(subtype="success", request_id="tico-models", response=result))
    sys.exit(3 if name == "badexit" else 0)


if sys.argv[2:] == ["auth", "status", "--json"]:
    assert os.environ["TICO_SYNTHETIC_CLAUDE_CHECK"] == "1" and os.environ["HOME"] == "."
    here = Path.cwd()
    assert here.parent == root and here.name.startswith(".page-") and not (here.stat().st_mode & 0o077)
    assert "TICO_FIXTURE_HOME" not in os.environ
    job = json.loads(sys.stdin.readline())
    assert set(job) == {"lease", "revision"} and job["revision"] == 3
    name = job["lease"]
    assert name in ("rotate", "partial", "spent", "stall", "proved", "unproved")
    working = root / ".claude-pending" / f"plan-1.{name}.3.working"
    assert not working.is_symlink() and working.stat().st_nlink == 1 and working.stat().st_mode & 0o777 == 0o600
    folder, _, inode = working.read_text().split(":")
    assert folder == here.name and int(inode) == here.stat().st_ino
    with (root / "probes").open("a") as record:
        print(name, file=record)
    if name in ("proved", "unproved"):
        if name == "proved":
            os.close(os.open("rotated", os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
        (root / "launched").touch()
        time.sleep(6)
    elif name == "stall":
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


def interrupted(name, state, *, alter=None, stop=signal.SIGKILL, keeps=False, bound=True):
    """Stop the runner before any result, then require one replay and no second launch."""
    with fixture() as hub:
        configure(hub, refreshes={name: True})
        normal = hub.handle
        calls = []
        offers = [refresh(name)]

        def handle(path, data, key):
            if path == "runner-claude-logins":
                calls.append("ask")
                return 200, {"refreshes": list(offers)}
            if path == "runner-claude-logins/plan-1/refreshed":
                expected = dict(lease=name, revision=3, state=state)
                if state == "succeeded":
                    expected["value"] = "fixture"
                assert key and data == expected
                private_result(hub.root, f"plan-1.{name}.3.{state}")
                calls.append("sent")
                return 200, {"stored": True, "revision": 4}
            return normal(path, data, key)

        hub.handle = handle
        with subprocess.Popen([RUNNER, "run"], **hub.options) as child:
            try:
                deadline = time.monotonic() + 6
                while not (hub.root / "launched").exists():
                    assert child.poll() is None and time.monotonic() < deadline
                    time.sleep(.01)
                child.send_signal(stop)
                child.wait(timeout=6)
            finally:
                if child.poll() is None:
                    child.kill()
                child.wait()
        assert calls == ["ask"] and probe_names(hub) == [name]
        folder = hub.root / ".claude-pending"
        working = folder / f"plan-1.{name}.3.working"
        assert list(folder.iterdir()) == [working]
        scratch, = hub.root.glob(".page-*")
        assert [item.name for item in scratch.iterdir()] == (["rotated"] if name == "proved" else [])
        if alter:
            alter(hub.root, working, scratch)
        before = sorted(item.name for item in scratch.iterdir())
        calls.clear()
        run(hub)
        # An unverified marker is never replayed. It only blocks a relaunch.
        assert calls == (["sent", "ask"] if bound else ["ask", "sent", "ask"])
        assert probe_names(hub) == [name]
        assert list(folder.iterdir()) == ([] if bound else [working])
        assert list(hub.root.glob(".page-*")) == ([scratch] if keeps else [])
        if keeps:
            assert sorted(item.name for item in scratch.iterdir()) == before
        offers.clear()
        calls.clear()
        run(hub)
        assert calls == ["ask"] and probe_names(hub) == [name]


def refusals():
    def linked_proof(root, working, scratch):
        target = root / "elsewhere"
        target.touch(mode=0o600)
        (scratch / "rotated").unlink()
        (scratch / "rotated").symlink_to(target)

    def login_file(root, working, scratch):
        (scratch / ".credentials.json").write_text("synthetic, never read")

    def replaced(root, working, scratch):
        scratch.rename(root / "original")
        scratch.mkdir(mode=0o700)
        (scratch / "rotated").touch(mode=0o600)

    def linked_marker(root, working, scratch):
        target = root / "marker"
        working.rename(target)
        working.symlink_to(target)

    def shared_marker(root, working, scratch):
        os.link(working, root / "marker")

    def result_first(root, working, scratch):
        kept = working.with_name("plan-1.proved.3.rejected")
        kept.write_text("1")
        kept.chmod(0o600)

    for alter in (linked_proof, login_file, replaced):
        interrupted("proved", "failed", alter=alter, keeps=True)
    for alter in (linked_marker, shared_marker):
        interrupted("proved", "failed", alter=alter, keeps=True, bound=False)
    interrupted("proved", "rejected", alter=result_first)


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


def managed_usage(observations, *, probes=(), plans=None, models=False):
    assert len(observations) <= 4
    plans = plans or {}
    with fixture() as hub:
        configure(hub, usage=observations)
        normal = hub.handle
        results = {}

        def handle(route, data, key):
            if route == "runner-claude-logins":
                assert key and data == dict(live=[])
                return 200, dict(usage=[dict(subscription=plans.get(name, "plan"), id=name, provider="claude",
                                             scoped_model=True, models=models) for name in observations])
            if route.startswith("runner-claude-logins/"):
                name = data["id"]
                assert key and route == "runner-claude-logins/" + plans.get(name, "plan") + "/usage"
                assert name not in results and name in observations
                results[name] = data
                return 200, {}
            return normal(route, data, key)

        hub.handle = handle
        run(hub)
        assert list(results) == list(observations)
        log = hub.root / "model-probes"
        assert (log.read_text().splitlines() if log.exists() else []) == list(probes)
        assert not list(hub.root.glob(".page-*"))
        return results


def listings():
    week = dict(utilization=42.5, resets_at="2026-11-20T10:00:00Z")
    base = dict(status=200, seven_day=week, list_cli=True, version="2.1.353")

    def model(slug, name, *efforts, **extra):
        return dict(slug=slug, display_name=name, default_effort=None, efforts=list(efforts), **extra)

    def check(observations, probes, plans, expected):
        results = managed_usage(observations, probes=probes, plans=plans, models=True)
        for name, result in results.items():
            target = dict(id=name, state="succeeded", seven_day=dict(used_percent=42.5, resets_at=week["resets_at"]),
                          five_hour=None, scoped_model=None, models=[], reset_credits=None)
            if name in expected:
                target.update(claude_models=expected[name])
            assert result == target

    catalog = [model("claude-opus-5-6", None, "high", "max"), model("claude-sonnet-5-6", "Sonnet 5.6", "high")]
    check(dict(first=base, again=base, empty=base, upgraded=dict(base, version="2.1.354")),
          ["first", "empty", "upgraded"], {"empty": "second-plan"},
          dict(first=catalog, again=catalog, upgraded=catalog))
    levels = ["low", "medium", "high", "xhigh", "max"]
    details = [
        model("claude-opus-5-5", "Opus 5.5", *levels), model("claude-fable-5-2", "Fable 5.2", *levels),
        model("claude-fable-5-1", "Fable 5.1", "low", "high", legacy=True),
        model("claude-haiku-4-5", "Haiku 4.5", legacy=True),
        model("claude-opus-4-6", "Opus 4.6", "low", "medium", "high", "max", legacy=True),
        model("claude-next-20260101", "Next"),
    ]
    names = ["detailed", "alias", "missing", "oversized"]
    check(dict.fromkeys(names, base), names, {k: k for k in names},
          dict(detailed=details, alias=[model("claude-opus-5", "Opus 5")]))
    check(dict(single=base, badexit=base, cached=base, managed=dict(base, managed=True)),
          ["single", "badexit"], dict(badexit="two", cached="two", managed="three"),
          dict(single=[model("claude-opus-5-5", "Opus 5.5", "high")]))


def week_and_credits():
    from datetime import datetime
    reset = "2026-11-20T10:00:00Z"
    now = int(datetime.fromisoformat("2026-11-28T12:00:00+00:00").timestamp())
    base = dict(status=200, seven_day=dict(utilization=42.5, resets_at=reset), now=now)
    active = dict(kind="weekly", percent=97, resets_at=reset, is_active=True, scope=dict(model=dict(display_name="Opus")))
    hidden = dict(kind="weekly", percent=10, is_active=False, scope=dict(model=dict(display_name="Haiku")))
    bare = dict(kind="weekly", percent=10, resets_at=reset)
    answers = managed_usage(dict(first=dict(base, five_hour=None, limits=[active, hidden, bare]),
                                 dropped=dict(base, limits=[bare, hidden, active]),
                                 missing=dict(status=200, five_hour={"utilization": 3})))
    for case, expected in [("first", "Opus"), ("dropped", "Haiku")]:
        assert answers[case] == dict(id=case, state="succeeded", seven_day=dict(used_percent=42.5, resets_at=reset),
                                     five_hour=None, scoped_model=expected, reset_credits=None,
                                     models=[dict(model="Opus", used_percent=97, resets_at=reset)])
    assert answers["missing"] == dict(id="missing", state="failed")

    def grant(name, left=1, end=None, **attrs):
        return dict(id=name, resets_left=left, usable_now=True, ends_at=end, **attrs)

    def with_grants(rows, next_id):
        return dict(base, cedar_ember=dict(eligible=True, next_grant_id=next_id, grants=rows))

    def weekly(day, count=1):
        stamp = f"2026-12-{day:02d}T00:00:00+00:00" if day else None
        return dict(kind="weekly", count=count, expires_at=stamp)

    grants = [
        grant("week", 2, "2026-12-03T10:00:00Z", type="weekly"), grant("session", clears=["five_hour"]),
        grant("fable", gives_back_weekly=True),
        grant("both", end="2026-12-01T00:00:00+02:00", clears=["five_hour", "seven_day"]),
        grant("paused", 5, paused=True), dict(grant("later", 5), usable_now=False),
        grant("expired", 5, "2026-11-28T11:59:59Z"), grant("bad", 5, "2027-02-30T10:00:00Z"),
        grant("used", 0), grant("INVALID ID", 5), grant("negative", -1),
    ]
    answers = managed_usage(dict(usable=with_grants(grants, "week"), stale=with_grants(grants, "paused"),
                                 none=base, disabled=dict(base, cedar_ember=dict(eligible=False, grants=grants))))
    at = "2026-12-03T10:00:00+00:00"
    assert answers["usable"]["reset_credits"] == dict(available=5, next_expires_at=at, options=[
        dict(kind="session", count=1, expires_at=None), dict(kind="weekly", count=2, expires_at=at),
        dict(kind="fable", count=1, expires_at=None),
        dict(kind="full", count=1, expires_at="2026-11-30T22:00:00+00:00")])
    assert all(answers[k]["reset_credits"] is None for k in ("stale", "none", "disabled"))
    groups = [grant(f"g_{day}", 1, f"2026-12-{day:02d}T00:00:00Z", type="weekly") for day in range(1, 22)]
    rows = [dict(groups[0], resets_left=600), dict(groups[8], resets_left=600),
            dict(groups[8], id="more", resets_left=5000), grant("forever", type="weekly")]
    answers = managed_usage(dict(forward=with_grants(rows, "g_1"), reverse=with_grants(rows[::-1], "g_1"),
                                 many=with_grants(groups, "g_1")))
    for k in ("forward", "reverse"):
        assert answers[k]["reset_credits"] == dict(available=2201, next_expires_at=weekly(1)["expires_at"],
                                                  options=[weekly(1, 600), weekly(9, 1600), weekly(None)])
    assert answers["many"]["reset_credits"] == dict(available=21, next_expires_at=weekly(1)["expires_at"],
                                                    options=[weekly(i) for i in range(1, 22)])
    digits = ["2026-11-2\u0661T10:00:00Z", "\u0662026-11-21T10:00:00Z", "2026-11-21T10:00:00Z"]
    answers = managed_usage({key: dict(with_grants([grant("date", end=day)], "date"), now=0)
                             for key, day in zip(("bad", "other", "ascii"), digits)})
    assert answers["bad"]["reset_credits"] is None and answers["other"]["reset_credits"] is None
    assert answers["ascii"]["reset_credits"]["next_expires_at"] == "2026-11-21T10:00:00+00:00"


listings()
week_and_credits()
disabled()
live(True)
live(False)
usage_and_limits()
restart()
interrupted("proved", "succeeded")
interrupted("unproved", "failed")
interrupted("proved", "succeeded", stop=signal.SIGINT)
refusals()
print("PASS Claude offer, live rotation, stale revision, bounded jobs, usage, private refresh replay and interrupted refresh recovery")
