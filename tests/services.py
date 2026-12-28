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
    first, compatible, separate, covered = run(
        case, dict(case, runtime="pi", tools=[docs], grants=[dict(alternative, transport="sse"), alternative]),
        dict(case, runtime="claude", tools=[other], grants=[changed]),
        dict(case, runtime="claude", tools=[other], grants=[same]),
    )
    assert list(first["servers"]) == ["first"] and len(first["problems"]) == 2
    assert "B is not granted" in first["problems"][0] and "docs" in first["problems"][1]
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


if __name__ == "__main__":
    for case in (mcp, browser, relay, exits, cdp, screen, perbot):
        case()
        print("PASS", case.__name__)
