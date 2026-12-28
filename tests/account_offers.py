"""Managed account offers against the same private hub as ordinary synthetic turns."""
from collections import defaultdict
from datetime import datetime
import json
from threading import Event

from integration import fixture, run


def configure(hub, operations, **offers):
    path = hub.root / "runner.json"
    config = json.loads(path.read_text())
    config.update(computer_logins_v1=True, idle_exit_ms=480, synthetic={
        "installed": {"codex": True, "claude": True},
        "accounts": {"operations": operations}, "account_offers": offers})
    path.write_text(json.dumps(config))


def assignment(profile="", current=True):
    return dict(bot="fixture", runner_id="test", profile=profile, computer_logins_v1=current,
                config=dict(runtime="codex", harness="codex"))


def login_round(work, outcomes, seed, selected, respond, **opts):
    with fixture(opts.get("turns", [])) as hub:
        configure(hub, seed, logins=outcomes)
        beats, reports, saves, polls = [], defaultdict(list), [], []
        normal = hub.handle

        def handle(path, data, key):
            if path == "runners/assignments":
                return 200, selected
            if path == "runners/heartbeat":
                beats.append(data)
            if path == "runner-logins":
                assert not data and not key
                polls.append(True)
                return 200, {"logins": work if len(polls) == 1 else []}
            if path.startswith("runner-logins/"):
                _, name, action = path.split("/")
                assert name in outcomes and key
                if action == "subscription":
                    assert data == {"value": "fixture"} and key == "connect:" + name
                    saves.append((name, key, data))
                    return (503, {}) if len(saves) == 1 else (200, {"state": "done"})
                assert action == "report"
                assert data["message"] == data["code"] == data["url"] == "" and data["lines"] == []
                assert set(data) in ({"state", "message", "code", "url", "lines"},
                                     {"state", "message", "code", "url", "lines", "trace"})
                reports[name].append(data)
                return respond(name, data, len(reports[name]))
            return normal(path, data, key)

        hub.handle = handle
        run(hub)
        assert beats and polls and len(hub.completions) == len(opts.get("turns", []))
        return beats, reports, saves


def accepted(name, data, count):
    return 200, {"state": data["state"]}


def states(rows):
    return [row["state"] for row in rows]


def ready(beats):
    return [b["readiness"]["bots"]["fixture"]["ready"] for b in beats]


def sign_out():
    def respond(name, data, count):
        if count == 2:
            return 503, {}
        return accepted(name, data, count)

    work = [{"id": "a", "kind": "sign_in", "runtime": "codex"},
            {"id": "../skip", "kind": "sign_in", "runtime": "codex"},
            {"id": "a", "kind": "sign_out", "runtime": "codex"}]
    beats, reports, saves = login_round(work, {"a": {"accepted": True}}, [{"op": "login"}],
                                        [assignment()], respond)
    assert not saves and list(reports) == ["a"]
    assert states(reports["a"]) == ["starting", "signed_out", "signed_out"]
    assert reports["a"][1] == reports["a"][2]
    assert ready(beats)[0] and not ready(beats)[-1]
    assert beats[-1]["readiness"]["runtimes"]["codex"]["authenticated"] == "missing"


def confirmation():
    for kind in ("switch", "remove"):
        for confirm in (False, True):
            def respond(name, data, count):
                if data["state"] == "finishing" and not confirm:
                    return 200, {"state": "cancelled"}
                return accepted(name, data, count)

            named = kind == "remove"
            profile = "work" if named else ""
            work = [dict(id="change", runtime="codex", profile=profile, kind=kind)]
            seed = [dict(op="login" if named else "logout", profile=profile)]
            outcomes = {"change": dict(accepted=True, verified=True, other_signed_out=True)}
            beats, reports, saves = login_round(work, outcomes, seed, [assignment(profile, False)], respond)
            expected = ["finishing"] if named else ["starting", "finishing"]
            if confirm:
                expected.append("done" if named else "signed_in")
            assert states(reports["change"]) == expected and not saves
            assert ready(beats)[0] == named and ready(beats)[-1] == (named != confirm)
            if confirm:
                assert len(beats) >= 2


def shared_login_selection():
    for mixed in (False, True):
        selected = [assignment("work")]
        if mixed:
            selected.append(dict(assignment(current=False), bot="legacy", config=dict(runtime="claude")))
        seed = [dict(op="logout", profile="work"), dict(op="login")]
        beats, reports, saves = login_round([], {}, seed, selected, accepted)
        assert not reports and not saves
        assert ready(beats)[0] == (not mixed)
        assert ("computer_logins_v1" in beats[0]["capabilities"]) == (not mixed)


def connect():
    def respond(name, data, count):
        if name == "rejected" and "trace" in data:
            return 422, {"detail": "body.trace"}
        return accepted(name, data, count)

    work = [dict(id="full", runtime="claude", kind="connect", subscription_kind="claude_login"),
            dict(id="rejected", runtime="antigravity", kind="connect")]
    outcomes = {"full": dict(accepted=True, full=True), "rejected": dict(accepted=False)}
    beats, reports, saves = login_round(work, outcomes, [dict(op="login")], [assignment()], respond,
                                        turns=["concurrent"])
    assert states(reports["full"]) == ["starting", "done"]
    assert len(saves) == 2 and saves[0] == saves[1] and saves[0][0] == "full"
    failed = reports["rejected"]
    assert states(failed) == ["starting", "failed", "failed"]
    assert failed[1].pop("trace") == dict(category="", phases=[], screen="")
    assert failed[1] == failed[2] and all(ready(beats))


def refresh(work, fixtures, expect, refusal):
    with fixture() as hub:
        configure(hub, [dict(op="login", profile="work")], refreshes=fixtures)
        normal = hub.handle
        requests, posts = [], []

        def handle(path, data, key):
            if path == "runner-subscription-refreshes":
                assert not key and not data
                requests.append(True)
                return 200, {"refreshes": [dict(work, id="read"), dict(work, id="extra")]}
            if path.startswith("runner-subscription-refreshes/"):
                assert key and path == "runner-subscription-refreshes/read/report"
                posts.append(data)
                if len(posts) == 1:
                    return refusal, {}
                return 200, {}
            return normal(path, data, key)

        hub.handle = handle
        run(hub)
        assert len(requests) == 1 and len(posts) == (2 if refusal == 503 else 1)
        assert all(post == posts[0] for post in posts)
        row = posts[0]
        for kind in ("plan", "weekly"):
            for field in ("resets_at", "reported_at"):
                if field in row.get(kind, {}):
                    row[kind][field] = datetime.fromisoformat(row[kind][field]).timestamp()
        assert row == {**work, **expect}


def plan_usage():
    def observed(frac):
        return dict(type="rate_limit_event", rate_limit_info=dict(
            rateLimitType="seven_day", utilization=frac, resetsAt=1800001111))

    fixtures = dict(plans=dict(first=[observed(.25), observed(.75)]), profiles={
        "work": dict(rateLimits=dict(primary=dict(usedPercent=100, resetsAt=1800004444,
                                                  windowDurationMins=10080)))})
    refresh(dict(runtime="claude", profile="", subscription="first"), fixtures,
            dict(state="succeeded", plan=dict(used_percent=75, resets_at=1800001111)), 503)
    refresh(dict(runtime="claude", profile="", subscription="absent"), fixtures,
            dict(state="unavailable"), 422)
    refresh(dict(runtime="codex", profile="work"), fixtures, dict(
        state="succeeded", weekly=dict(used_percent=100, resets_at=1800004444,
                                      reported_at=1800000000, status="rejected")), 409)
    refresh(dict(runtime="codex", profile=""), fixtures, dict(state="unavailable"), 404)


def idle_logins():
    with fixture() as hub:
        configure(hub, [], logins={})
        config = hub.root / "runner.json"
        config.write_text(json.dumps(dict(json.loads(config.read_text()), idle_exit_ms=2700)))
        normal = hub.handle
        reads = []

        def handle(path, data, key):
            if path == "runner-logins":
                reads.append(path)
                return 200, {"logins": []}
            return normal(path, data, key)

        hub.handle = handle
        run(hub)
        assert len(reads) == 2


def in_flight_hints():
    with fixture([], "stream-events") as hub:
        configure(hub, [], logins={}, refreshes={})
        normal = hub.handle
        posting, listed, another, finished = (Event() for _ in range(4))
        seen = []
        reports = []

        def stream(_, out):
            assert posting.wait(3) and listed.wait(3)
            out.write(b'event: runner\nid: 1\ndata: {"kind":"subscription_refresh"}\n\n'
                      b'event: runner\nid: 2\ndata: {"kind":"logins"}\n\n')
            out.flush()
            hub.release.wait(5)

        def handle(path, data, key):
            if path == "runner-logins":
                if listed.is_set():
                    another.set()
                listed.set()
                return 200, {"logins": []}
            if path == "runner-subscription-refreshes":
                seen.append("get")
                if len(seen) > 1:
                    assert len(reports) == 2
                    finished.set()
                    return 200, {"refreshes": []}
                return 200, {"refreshes": [dict(id="hint", runtime="codex", profile="")]}
            if path == "runner-subscription-refreshes/hint/report":
                reports.append(data)
                seen.append("post")
                if len(reports) == 1:
                    posting.set()
                    assert another.wait(1.5), "blocked usage report delayed the sign-in hint"
                    return 503, {}
                return 200, {}
            return normal(path, data, key)

        hub.stream, hub.handle = stream, handle
        run(hub)
        assert finished.is_set() and seen == ["get", "post", "post", "get"]
        assert reports[0] == reports[1] == dict(profile="", runtime="codex", state="unavailable")


if __name__ == "__main__":
    sign_out()
    confirmation()
    shared_login_selection()
    connect()
    plan_usage()
    in_flight_hints()
    idle_logins()
    print("managed synthetic login, selection, report, cancellation and plan usage checks passed")
