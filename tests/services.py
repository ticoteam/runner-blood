"""In-memory services only, no accounts, browser, proxy or network."""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path


def run(*events):
    with tempfile.TemporaryDirectory() as tmp:
        p = subprocess.run(
            [Path(sys.argv[1]).resolve(), "services"], cwd=tmp,
            env={"HOME": tmp, "PATH": os.defpath},
            input="".join(json.dumps(e) + "\n" for e in events),
            text=True, timeout=15, check=True, capture_output=True,
        )
    rows = [json.loads(line) for line in p.stdout.splitlines() if line.strip()]
    assert len(rows) == len(events)
    return rows


def mcp():
    url = "https://fixture.invalid/mcp"
    headers = {"Authorization": "Bearer ${FIXTURE_VAR}", "X-Other": "${FIXTURE_VAR}"}
    tool = dict(service="Tico", env="FIXTURE_VAR", mcp=dict(url=url, headers=headers))
    other = dict(service="tico", mcp=dict(url=url + "/other"))
    cases = [dict(op="mcp", runtime=runtime, tools=[tool], variables=["FIXTURE_VAR"],
                  granted=[tool, other]) for runtime in ("claude", "codex", "pi", "antigravity")]
    claude, codex, pi, acp = run(*cases)
    assert list(claude["servers"]) == ["tico_2", "tico_3"]
    assert claude["servers"]["tico_2"]["headers"] == headers
    assert codex["servers"]["tico_2"]["bearer_token_env_var"] == "FIXTURE_VAR"
    assert codex["servers"]["tico_2"]["env_http_headers"] == {"X-Other": "FIXTURE_VAR"}
    assert pi["servers"]["tico_2"]["exposure"] == "deferred"
    assert {v["value"] for v in acp["servers"][0]["headers"]} == {"Bearer synthetic", "synthetic"}
    refused = [
        tool,
        dict(tool, env="DIFFERENT"),
        dict(tool, mcp=dict(url=url, headers={"Host": "synthetic"})),
        dict(tool, mcp=dict(url=url, headers={"X-Test": "first\nsecond"})),
        dict(tool, mcp=dict(url=url + "#fragment")),
        dict(tool, mcp=dict(url=url, transport="sse")),
    ]
    row = run(dict(op="mcp", runtime="pi", tools=refused))[0]
    assert row == dict(servers={}, refused=len(refused))


def perbot():
    base = "https://fixture.invalid/"
    first = dict(service="first", env="A", mcp=dict(url=base+"first", headers={"Authorization": "Bearer ${A}"}))
    other = dict(service="second", env="B", mcp=dict(url=base+"second", headers={"Authorization": "Bearer ${B}"}))
    docs = dict(service="docs", mcp=dict(url=base+"docs", transport="sse"))
    case = dict(op="perbot", runtime="codex", tools=[first, other, docs], variables=["A", "B"], held=["A"])
    alternative = dict(service="docs", url=base+"docs")
    changed = dict(service="second", url=base+"second", env="C", headers={"Authorization": "Bearer ${C}"})
    same = dict(changed, env="B", headers={"Authorization": "Bearer ${B}"})
    first, compatible, separate, covered, claude = run(
        case, dict(case, runtime="pi", tools=[docs], grants=[dict(alternative, transport="sse"), alternative]),
        dict(case, runtime="claude", tools=[other], grants=[changed]),
        dict(case, runtime="claude", tools=[other], grants=[same]),
        dict(case, runtime="claude"),
    )
    assert list(first["servers"]) == ["first"] and len(first["problems"]) == 2
    assert first["problems"][0].startswith("second: MCP server not passed, B is not granted")
    assert first["problems"][1].startswith("docs: MCP server not passed. Codex cannot use it")
    assert set(claude["servers"]) == {"first", "docs"} and claude["servers"]["docs"]["type"] == "sse"
    assert list(compatible["servers"]) == ["docs"] and not compatible["problems"]
    assert separate["servers"]["second"]["headers"] == changed["headers"] and len(separate["problems"]) == 1
    assert covered["servers"]["second"]["headers"] == same["headers"] and not covered["problems"]


def browser():
    def command(verb, **args):
        return dict(op="browser", profile="fixture_1", verb=verb, **args)

    result = run(
        command("open", url="fixture://form"), command("read"),
        command("fill", element="1-1", secret=True), command("read"),
        command("click", element="1-2"), command("click", element="2-2"),
        command("read"), command("back"), command("copy", secret=True),
        command("scroll"), dict(op="status", now_ms=899999), dict(op="status", now_ms=900000),
    )
    assert result[1]["masked"] and result[2]["filled"]
    assert result[4]["error"] == "stale_element"
    assert result[5]["page"] == result[6]["page"] == "result"
    assert result[7]["page"] == "form" and result[8]["copied"] and result[9]["scroll"] == 600
    assert result[-2]["profiles"] == 1 and result[-1]["profiles"] == 0
    slots = [dict(op="browser", profile=f"account-{i}", verb="open", url="fixture://form") for i in range(9)]
    result = run(*slots, dict(slots[0], profile="../bad"))
    assert result[7]["status"] == 200 and result[8]["status"] == 429 and result[9]["status"] == 400


def relay():
    def command(verb, **args):
        event = dict(op="relay", scope="chat", service="gateway", attempt="turn-a", verb=verb,
                     path="/chat/completions")
        return dict(event, **args)

    responses = run(
        command("lend"), command("lend", isolated=True),
        command("call", method="GET"), command("call", status=302), command("pause"),
        command("call"), command("resume"), command("call", length=9, chunks=[4, 5]),
        command("call", length=10, chunks=[4, 5]), command("call", status=429, reset_ms=500),
        command("call", now_ms=499), command("call", now_ms=500),
        command("release"), command("lend", attempt="turn-b", cloud=True),
        command("release"), command("call", attempt="turn-b"),
    )
    assert [r["status"] for r in responses] == [
        403, 200, 403, 502, 200, 503, 200, 200, 502, 429, 429, 200, 200, 200, 403, 200,
    ]
    route = dict(service="tool", path="/api/v2/tool-proxy/fixture")
    responses = run(command("lend", **route), command("call", **route),
                    command("call", service="tool"), command("release", **route), command("call", **route))
    assert [r["status"] for r in responses] == [200, 200, 403, 200, 403]


def exits():
    event = dict(op="exit", service="browser", ticket="one", shared=True, address_class="public")
    results = run(
        event, event, dict(event, ticket="two", address_class="private"),
        dict(event, ticket="three", port=8443), dict(event, ticket="four", online=False),
        dict(event, ticket="five", shared=False),
        dict(event, ticket="six", service="model", runtime="claude", path="/v1/messages"),
        dict(event, ticket="seven", service="model", runtime="codex", path="/backend-api/codex/responses"),
        dict(event, ticket="eight", service="model", runtime="codex", path="/v1/messages"),
        dict(event, ticket="nine", chunks=[65537], length=65537),
    )
    assert [r["status"] for r in results] == [200, 409, 502, 502, 502, 502, 200, 200, 403, 413]


def tunnels():
    frame = dict(op="open", id="t1", host="fixture.invalid", port=443, ticket="a" * 64)
    bad = [dict(frame, **diff) for diff in (dict(id="../x"), dict(id=""), dict(id="x" * 129),
           dict(ticket="short"), dict(ticket="z" * 64), dict(kind="other"), dict(kind=None), dict(op="other"))]
    model = dict(op="open", id="_t2", kind="model", ticket="B" * 64)
    rows = run(*(dict(op="tunnel", meta=value) for value in [*bad, frame, frame, model]))
    assert rows[:-3] == [dict(status=400, error="bad_open")] * len(bad)
    assert rows[-3] == dict(status=200, kind="browser", id="t1", host="fixture.invalid", port=443)
    assert rows[-2] == dict(status=409, error="ticket_used")
    assert rows[-1] == dict(status=200, kind="model", id="_t2", host="", port=0)


def proxy_leases():
    turn = dict(op="proxy", verb="turn", bot="b", meta=dict(browser_exit={"name": "fixture"}))
    admit = dict(op="proxy", verb="admits", bot="b", isolated=True, meta={"uid": 10100})
    allow = dict(admit, verb="allow", attempt="one")
    other = dict(allow, attempt="two")
    base = dict(admit, meta={"uid": 1001})
    rows = run(turn, dict(admit, meta={}, isolated=False), admit, dict(admit, meta={}),
               allow, other, dict(base, verb="always", attempt="two"), admit, base,
               dict(admit, meta={"uid": 10101}), dict(allow, verb="release"), admit,
               dict(other, verb="release"), admit, base)
    assert rows[0]["active"] and all(r["status"] == 200 for r in rows)
    assert [r["allowed"] for r in rows if "allowed" in r] == [
        True, False, False, True, True, False, True, False, True]
    watch = dict(turn, meta={"kind": "watch"})
    clear = dict(turn, meta={"browser_exit": None})
    drop = dict(turn, verb="drop", wire_id=1)
    rows = run(turn, watch, clear, watch, turn, drop, watch, clear, admit)
    assert rows[0] == rows[1] == dict(status=200, active=True, generation=1)
    assert rows[2] == rows[3] == rows[7] == dict(status=200, active=False)
    assert rows[4] == rows[6] == dict(status=200, active=True, generation=2)
    assert not rows[5]["removed"] and rows[8]["error"] == "missing_proxy"
    recent, kept = dict(turn, bot="recent", now_ms=10), dict(turn, bot="kept")
    rows = run(turn, kept, recent, dict(op="proxy", verb="keep", held=["kept"], meta={"asked_ms": 10}),
               watch, dict(watch, bot="recent"), dict(watch, bot="kept"))
    assert [r["active"] for r in rows[-3:]] == [False, True, True]


def model_requests():
    names = ["Host", "Content-Length", "Content-Type", "Accept", "Authorization", "Cookie",
             "Originator", "Session_Id", "Anthropic-Version", "Anthropic-Beta"]
    head = dict(names=names, authority="127.0.0.1:123", body_bytes=2, length_text="2")
    request = dict(op="model", verb="open", runtime="claude", attempt="a", wire_id=1, path="/v1/messages", meta=head)
    counter = 1
    cases = []
    for path in ("/v1/messages", "/v1/messages/count_tokens"):
        for query in ("", "?beta=true", "?beta=false", "?beta=true&extra=1", "?beta=%74rue", "?"):
            cases.append(dict(request, path=path+query, wire_id=counter))
            counter += 1
    for case, result in zip(cases, run(*cases)):
        if "?" not in case["path"] or case["path"].endswith("?beta=true"):
            assert result == dict(status=200, upstream="https://api.anthropic.com" + case["path"],
                                  forward=["content-type", "accept", "anthropic-version", "anthropic-beta"])
        else:
            assert result == dict(status=400, error="model_exit_bad_request")
    codex = dict(request, runtime="codex", path="/backend-api/codex/responses")
    invalid = [dict(codex, meta=dict(head, names=names+[key])) for key in (
        "host", "content-length", "Transfer-Encoding", "CoNtEnT-EnCoDiNg", "Expect", "Trailer", "Upgrade", "Connection")]
    invalid += [dict(codex, meta=dict(head, **changes)) for changes in (
        dict(version="HTTP/1.0"), dict(authority="other"), dict(names=names[1:]), dict(head_bytes=16385),
        dict(length_text="+2"), dict(length_text=""), dict(length_text="1"), dict(length_text="3"),
        dict(length_text=str(2**25+1), body_bytes=2**25+1))]
    invalid += [dict(codex, method="GET"), dict(codex, path="/v1/messages"),
                dict(codex, path=codex["path"]+"?beta=true"), dict(codex, path="/backend-api/codex/models")]
    compact = dict(codex, wire_id=2, path=codex["path"]+"/compact",
                   meta=dict(head, names=names+["Connection"], connection="Keep-Alive"))
    rows = run(*invalid, codex, compact)
    assert rows[:-2] == [dict(status=400, error="model_exit_bad_request")] * len(invalid)
    for row, case in zip(rows[-2:], (codex, compact)):
        assert row == dict(status=200, upstream="https://chatgpt.com" + case["path"],
                           forward=["content-type", "accept", "originator", "session_id"])


def model_transport():
    head = dict(names=["Host", "Content-Length"], authority="127.0.0.1:123", body_bytes=0, length_text="0")
    start = dict(op="model", verb="open", runtime="claude", attempt="a", wire_id=1, path="/v1/messages", meta=head)
    count = dict(start, path="/v1/messages/count_tokens?beta=true", wire_id=2)
    finish = dict(op="model", verb="finish", attempt="a", wire_id=1)
    truncated = dict(finish, wire_id=2)
    done = dict(finish, meta={"end_chunks": True})
    rows = run(start, count, dict(done, status=401), truncated, start, count, finish, dict(done, wire_id=2))
    assert rows[2]["complete"] and rows[2]["status"] == 401 and not rows[2]["transport_failed"]
    assert not rows[3]["complete"] and not rows[3]["transport_failed"]
    assert not rows[6]["complete"] and rows[6]["transport_failed"]
    assert rows[7]["complete"] and rows[7]["transport_failed"]
    codex = dict(start, runtime="codex", path="/backend-api/codex/responses")
    compact = dict(codex, wire_id=2, path=codex["path"]+"/compact")
    offline = dict(finish, meta={"refusal": "model_exit_offline"})
    rows = run(codex, offline, codex, compact, dict(finish, wire_id=2, status=204), offline,
               compact, dict(offline, wire_id=2), codex, dict(finish, meta={"refusal": "model_exit_redirect"}))
    assert rows[1]["transport_failed"] and rows[4]["complete"] and not rows[4]["transport_failed"]
    assert not rows[5]["transport_failed"] and rows[7]["transport_failed"] and not rows[9]["transport_failed"]
    allowed = {"retry-after": "60", "x-should-retry": "true", "request-id": "req-claude",
               "anthropic-ratelimit-unified-status": "rejected", "x-codex-primary-used-percent": "100",
               "x-codex-turn-state": "turn-state", "x-request-id": "req-codex",
               "openai-request-id": "req-openai", "x-openai-request-id": "req-x-openai"}
    blocked = {"anthropic-ratelimit-requests-limit": "100", "openai-organization": "demo",
               "set-cookie": "demo", "content-length": "17"}
    result = run(start, dict(done, status=429, meta=dict(end_chunks=True, reply=allowed | blocked)))[1]
    assert result["headers"] == allowed and result["status"] == 429 and result["complete"]
    huge = dict(start, meta=dict(head, body_bytes=2**25, length_text=str(2**25)))
    state = dict(op="model", verb="state", attempt="a")
    retry = dict(huge, attempt="b")
    rows = run(*(dict(huge, wire_id=n) for n in range(1, 9)), retry, state,
               dict(finish, verb="uploaded"), state, retry, dict(done, attempt="b"), state)
    assert all(r["status"] == 200 for r in rows[:8]) and rows[8] == dict(status=502, error="model_exit_busy")
    assert rows[9]["budget_kib"] == 262144 and rows[9]["pending"] == rows[11]["pending"] == 8
    assert rows[11]["budget_kib"] == rows[14]["budget_kib"] == 229376
    assert rows[12]["status"] == 200 and not rows[13]["transport_failed"]


def cdp():
    call = dict(op="cdp", verb="call", wire_id=7, method="Page.navigate", url="fixture://form", session="S1")
    read = dict(op="cdp", verb="bytes")
    rows = run(
        call, dict(call, wire_id=8), dict(read, fragment='{"method":"event"}\0{"id":999}\0{"i'),
        dict(read, fragment='d":8}\0{"id":7}\0{"id":8}\0'),
        dict(call, send_error=True), dict(read, fragment='{"id":7}\0'), call,
        dict(read, now_ms=120000, fragment='{"id":7}\0'), dict(call, verb="close"), call,
    )
    assert rows[0]["request"] == dict(id=7, method="Page.navigate", params={"url": "fixture://form"}, sessionId="S1")
    assert rows[2]["pending"] == 2 and rows[2]["delivered"] == []
    assert rows[3]["delivered"] == [8, 7] and rows[3]["pending"] == 0
    assert rows[4]["error"] == "send_failed" and rows[5]["pending"] == 0
    assert rows[7]["expired"] == [7] and not rows[7]["delivered"]
    assert rows[8]["pending"] == 0 and rows[9]["error"] == "reader_closed"


def screen():
    configure = dict(op="screen", verb="configure", enabled=True, available=True, displays_supported=True)
    busy = dict(number=99, owner=1, live=True)
    stale = dict(number=100, owner=2, live=False)
    turn = dict(op="screen", verb="reserve", attempt="a", bot="b")
    session = dict(op="screen", verb="session")
    report = dict(op="screen", verb="report")
    rows = run(dict(configure, holders=[busy, stale]), turn, dict(turn, attempt="b"), report,
               dict(session, display=":121", bot="b", control=True, pushed=True),
               dict(session, display=":122", bot="other", control=True),
               dict(turn, verb="release"), dict(turn, attempt="c"), dict(configure, displays_supported=False),
               report, dict(configure, turn_displays=" OFF "), turn)
    assert rows[0]["display"] == ":100"
    assert rows[1]["display"] == rows[7]["display"] == ":121" and rows[2]["display"] == ":122"
    assert len(rows[3]["displays"]) == 2 and "displays" not in rows[9]
    assert rows[4]["endpoint"] == "control" and rows[4]["poll_seconds"] == 20
    assert rows[5]["status"] == 404 and rows[11]["status"] == 409
    rows = run(configure, session, dict(session, control="true"), dict(session, control=False),
               dict(session, control=True), dict(configure, display=" :0142 "), dict(configure, display=":0"),
               dict(configure, display=":99", holders=[busy]), dict(configure, display=":001234"),
               dict(configure, display="9"), dict(configure, display=":3.0"),
               dict(configure, holders=[dict(number=n, listening=True) for n in range(99, 121)]))
    assert [r["endpoint"] for r in rows[1:5]] == ["view", "view", "view", "control"]
    assert rows[1]["poll_seconds"] == 10 and rows[5]["display"] == ":142" and rows[6]["display"] == ":0"
    assert rows[7]["error"] == "display_in_use"
    assert all(r["error"] == "invalid_display" for r in rows[8:11])
    assert rows[11]["error"] == "displays_exhausted"


def screen_policy():
    lock = dict(op="screen", verb="lock")
    yes = dict(lock, settings={"screen": True})
    cloud = dict(lock, cloud=True)
    rows = run(lock, yes, dict(lock, settings={"screen": "off"}), dict(yes, screen_env="0"),
               dict(lock, screen_env="1"), dict(yes, screen_env=" "), cloud,
               dict(cloud, settings={"screen": False}), dict(cloud, screen_env="0"),
               dict(cloud, screen_env="1"), dict(cloud, settings={"screen": None}),
               dict(lock, settings={"screen": 1}), dict(lock, settings={"screen": " YeS "}))
    assert [r["on"] for r in rows] == [False, True, False, False, True, True, True, False, False, True, False, True, True]
    assert [r["source"] for r in rows] == ["runner config"] * 3 + ["TICO_SCREEN"] * 2 + [
        "runner config", "cloud machine", "runner config", "TICO_SCREEN", "TICO_SCREEN"] + ["runner config"] * 3
    base = dict(op="screen", verb="configure", enabled=True, available=True)
    report = dict(op="screen", verb="report")
    cases = [dict(enabled=False), dict(hub_screen=False), {}, dict(platform="macos", missing=["x11vnc"]),
             dict(missing=["x11vnc"]), dict(failure="Xvfb :99 did not start"), dict(view_up=False), dict(control_up=False)]
    rows = run(*(event for changes in cases for event in (dict(base, **changes), report)))[1::2]
    assert rows[:3] == [None, None, dict(available=True, width=1440, height=900)]
    assert rows[3:] == [dict(available=False, reason=reason) for reason in (
        "Linux only for now", "Missing x11vnc", "Xvfb :99 did not start", "VNC is not running", "VNC is not running")]
    holder = dict(owner=1234, live=True, number=99)
    holders = [dict(holder, name="Xvfb"), holder, dict(number=99, listening=True),
               dict(holder, owner=4194304, name="x" * 15, number=99999)]
    rows = run(*(event for h in holders for event in (dict(base, display=f":{h['number']}", holders=[h]), report)))
    assert all(r == dict(status=409, error="display_in_use") for r in rows[::2])
    reasons = [r["reason"] for r in rows[1::2]]
    assert reasons[:3] == [f"Display :99 is in use by another X server{who}. Stop it or set TICO_SCREEN_DISPLAY to a free display."
                           for who in (" (Xvfb, pid 1234)", " (pid 1234)", "")]
    assert len(reasons[3]) <= 200
    junk = ["junk", "101", ":", ":1a", ":-1", ": 1", ":101.0", "localhost:101", ":123456"]
    rows = run(*(event for v in junk for event in (dict(base, display=v), report)))
    assert all(r == dict(status=400, error="invalid_display") for r in rows[::2])
    assert all(r["reason"].startswith("TICO_SCREEN_DISPLAY is not a display") for r in rows[1::2])
    assert [r["display"] for r in run(*(dict(base, display=v) for v in ("", "  ", ":101", " :0 ")))] == [
        ":99", ":99", ":101", ":0"]


def screen_sessions():
    config = dict(op="screen", verb="configure", enabled=True, available=True)
    report = dict(op="screen", verb="report")
    turn = dict(op="screen", verb="reserve", bot="builder", attempt="a")
    session = dict(op="screen", verb="session")
    rows = run(config, turn, report, dict(config, displays_supported=True), report,
               session, dict(session, display=":121", bot="builder"), dict(session, display="bad"),
               dict(turn, verb="release"), report)
    assert "displays" not in rows[2] and "displays" not in rows[9]
    assert rows[4]["displays"] == [dict(display=":121", bot="builder")]
    assert [r["display"] for r in rows[5:8]] == [":99", ":121", ":99"]
    flags = ["", "1", "0", "false", "FALSE", "off", "no"]
    rows = run(*(event for flag in flags for event in (dict(config, turn_displays=flag), turn)))
    assert [r["status"] for r in rows[1::2]] == [200, 200, 409, 409, 409, 409, 409]
    rows = run(config, session, dict(session, pushed=True), dict(session, now_ms=54999),
               dict(session, now_ms=55000), dict(session, pushed=True), dict(session, pushed=False))
    assert [r["poll_seconds"] for r in rows[1:]] == [10, 20, 20, 10, 20, 10]
    remote = dict(session, url="https://fixture.invalid", session="s1")
    rows = run(config, remote, dict(remote, url="http://127.0.0.1:8000/", control=True),
               dict(remote, url="file:///"), dict(remote, session="../other"))
    assert rows[1]["endpoint"] == "view" and rows[1]["ws_url"] == "wss://fixture.invalid/api/v2/runners/me/screen/s1/ws"
    assert rows[2]["endpoint"] == "control" and rows[2]["ws_url"] == "ws://127.0.0.1:8000/api/v2/runners/me/screen/s1/ws"
    assert rows[3]["status"] == rows[4]["status"] == 400
    rows = run(config, *(dict(turn, attempt=f"r{n}") for n in range(80)))
    assert [r["display"] for r in rows[1:-1]] == [f":{n}" for n in range(121, 200)]
    assert rows[-1] == dict(status=409, error="turn_unavailable")


if __name__ == "__main__":
    for case in (mcp, browser, relay, exits, cdp, screen, perbot, tunnels, proxy_leases,
                 model_requests, model_transport, screen_policy, screen_sessions):
        case()
        print("PASS", case.__name__)
