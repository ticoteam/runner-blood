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


if __name__ == "__main__":
    for case in (mcp, browser, relay, exits):
        case()
        print("PASS", case.__name__)
