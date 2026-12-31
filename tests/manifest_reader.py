#!/usr/bin/env python3
"""What the runner's Python reader takes from a bot's folder, and what it keeps back.

The reader is a string in the Blood source. This runs that very text, as the runner does. Without PyYAML on this
computer a stand-in reads the same files, which are then JSON: every JSON document is YAML too."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

SOURCE = Path(__file__).resolve().parents[1] / "src/bot_manifest_reader.blood"
SCRIPT = SOURCE.read_text().split('BOT_READER: str = r#"', 1)[1].split('"#', 1)[0]
REAL = importlib.util.find_spec("yaml") is not None
STAND_IN = "import json, sys, types\nyaml = types.ModuleType('yaml')\nyaml.safe_load = lambda text: json.loads(text or 'null')\nsys.modules['yaml'] = yaml\n"
# Made here, so that no scanner takes one for a real key.
KEY = "sk-" + "acme" * 6
RANDOM = "Zq8vR2mXk4" + "Lp9Wn3Ts7Yb1Cd6Fg"


def look(*folders, script=None):
    done = subprocess.run([sys.executable, "-I", "-", *map(str, folders)], input=script or ("" if REAL else STAND_IN) + SCRIPT,
                          capture_output=True, text=True, timeout=30)
    assert done.returncode == 0, done.stderr
    return {row["folder"]: row for row in map(json.loads, done.stdout.splitlines())}


def check(root):
    def one(value, name="bot.yaml", **files):
        folder = root / f"bot-{len(list(root.iterdir()))}"
        folder.mkdir()
        if value is not None:
            (folder / name).write_text(value if isinstance(value, str) else json.dumps(value))
        for path, text in files.items():
            path = folder / {"rules": "AGENTS.md", "settings": ".claude/settings.json"}[path]
            path.parent.mkdir(exist_ok=True)
            path.write_text(text)
        return look(folder)[str(folder)]

    def server(mcp, env=""):
        return one(dict(tools=[dict(service="s", env=env, mcp=mcp)]))["manifest"]["tools"][0]["mcp"]

    row = one(dict(name="ops", runtime="codex", secret="not reported", mail=dict(outbound_send=True), forward_to=["ana@acme.example"],
                   tools=[dict(service="linear", can=["read"]), "odd"]))
    assert row["manifest"] == dict(name="ops", runtime="codex", model="", harness="", mail=dict(outbound_send=True),
                                   forward_to=["ana@acme.example"], tools=[dict(service="linear", can=["read"])]), row
    assert one(dict(access=[dict(service="old")]), name="employee.yaml")["manifest"]["tools"] == [dict(service="old")]
    assert one("")["manifest"]["name"] == "" and "manifest" not in one(None)
    # The programs that a bot has run on a schedule, for the watchers and not for the hub.
    watchers = [dict(name="new-mail", run="python3 look.py --all", every="5m")]
    assert one(dict(watchers=watchers))["manifest"]["watchers"] == watchers and "watchers" not in one("")["manifest"]
    for bad in ("[1]", '"text"', "{unfinished: [", "\x00"):
        assert one(bad)["manifest"] == "unreadable", bad

    good = server(dict(url=" https://mcp.acme.example/mcp ", headers={"X-Key": "${K}", "Authorization": "Bearer ${K}"}), "K")
    assert good == dict(clean=dict(url="https://mcp.acme.example/mcp", transport="http",
                                   headers={"X-Key": "${K}", "Authorization": "Bearer ${K}"})), good
    for url in ("http://localhost:8080/mcp", "http://127.0.0.1/mcp", "http://[::1]:9/mcp", "https://acme.example/AC" + "0123456789abcdef" * 2):
        assert "clean" in server(dict(url=url, transport="SSE")), url
    base = "https://acme.example"
    for mcp, env, why in [
            (dict(url="http://acme.example"), "", "must be https"),
            (dict(url="http://localhost.acme.example"), "", "must be https"),
            (dict(url="file:///etc/passwd"), "", "must be https"),
            (dict(url="https://ana:word@acme.example"), "", "plain address"),
            (dict(url=base + "/#part"), "", "plain address"),
            (dict(url=base + "/a b"), "", "the server's address"),
            (dict(url="https://[bad"), "", "not a valid address"),
            (dict(url=base + "/?k=${K}"), "K", "holds no credential"),
            (dict(url=base + "/" + KEY), "", "holds no credential"),
            (dict(url=base, transport="stdio"), "", "one of http, sse"),
            (dict(url=base, command="x"), "", "does not take command"),
            ("text", "", "mcp is an object"),
            (dict(url=base, headers={"Host": "x"}), "", "'Host' is not a header name"),
            (dict(url=base, headers={"A": "$HOME"}), "", "may only use"),
            (dict(url=base, headers={"A": "x\ny"}), "", "one line of text"),
            (dict(url=base, headers={"A": "Bearer " + KEY}), "", "looks like a credential"),
            (dict(url=base, headers={"A": RANDOM}), "", "looks like a credential"),
            (dict(url=base, headers={"A": "${OTHER}"}), "K", "only the entry's own env variable (${K})"),
            (dict(url=base, headers={str(n): "x" for n in range(11)}), "", "at most 10 headers")]:
        said = server(mcp, env)
        assert why in said.get("problem", ""), (mcp, said)
        assert KEY not in json.dumps(said) and RANDOM not in json.dumps(said), said

    rules = "# Ops\n\nUse `gh pr merge` when it is ready. Never run `gh repo delete` here.\n"
    row = one(None, rules=rules, settings=json.dumps(dict(permissions=dict(deny=["Bash(gh pr merge:*)", "Bash(gh repo delete)", "Read(x)"]))))
    assert (row["lines"], row["denies"], row["denied"]) == (3, ["gh pr merge", "gh repo delete"], ["gh pr merge"]), row

    # A link that leaves the folder is not followed. An oversized primary file never selects the legacy one.
    outside = root / "outside.yaml"
    outside.write_text(json.dumps(dict(name="other")))
    folder = root / "bot-link"
    folder.mkdir()
    (folder / "bot.yaml").symlink_to(outside)
    assert "manifest" not in look(folder)[str(folder)]
    folder = root / "oversized"
    folder.mkdir()
    (folder / "bot.yaml").write_bytes(b"x" * 1048577)
    (folder / "employee.yaml").write_text(json.dumps(dict(name="legacy", tools=[dict(service="legacy", mcp=dict(url=base))])))
    assert look(folder)[str(folder)]["manifest"] == {"file_too_large": True}
    (folder / "bot.yaml").write_bytes(json.dumps(dict(name="primary")).encode().ljust(1048576, b" "))
    assert look(folder)[str(folder)]["manifest"]["name"] == "primary"
    row = one(dict(watchers=[dict(name="long", run="x" * 51000)]))["manifest"]
    assert row["watchers"] is None and row["watchers_limited"]
    row = one(dict(name="big", tools=[dict(service="x" * 2000)] * 60))["manifest"]
    assert row["name"] == "big" and row["tools"] == [dict(service="x" * 100)] * 30

    # Readiness uses 30 named rows. A turn still needs a server after row 64,
    # even if a long note or unrelated metadata exceeds the payload budget.
    late = dict(service="later", env="K", note="do not copy", value=KEY,
                mcp=dict(url=base + "/late", headers={"Authorization": "Bearer ${K}"}))
    late_clean = dict(service="later", env="K", mcp=dict(clean=dict(
        url=base + "/late", transport="http", headers={"Authorization": "Bearer ${K}"})))
    ordinary = [dict(service=f"name-{i}") for i in range(64)]
    row = one(dict(access=ordinary + [late]))["manifest"]
    assert row["tools"] == ordinary[:30] and row["turn_servers"] == [late_clean] and KEY not in json.dumps(row)
    row = one(dict(tools=ordinary + [dict(service="bad", mcp=dict(url=base + "/" + KEY)), late]))["manifest"]
    assert row["tools"] == ordinary[:30] and row["turn_servers"] == [late_clean] and KEY not in json.dumps(row)
    row = one(dict(tools=[dict(service="big", note="x" * 51000), late]))["manifest"]
    assert row["tools"] == [dict(service="big", note="x" * 500), dict(late_clean, note="do not copy")]
    assert row["turn_servers"] == [late_clean]
    assert "servers_limited" not in row and KEY not in json.dumps(row)

    bounded = dict(service="a" * 101, identity="b" * 301, env="C" * 100, can=["d" * 50] * 21,
                   projects=["f" * 110] * 21, comment="g" * 210, secret=KEY, api_key="private", password="private",
                   headers={"ignore": KEY}, note="https://ana:word@acme.example", token="private")
    row = one(dict(tools=[bounded] + [{}] * 64))["manifest"]
    assert row["tools"] == [dict(service="a" * 100, identity="b" * 300, env="C" * 100, can=["d" * 40] * 20,
                                 projects=["f" * 100] * 20, comment="g" * 200, note="https://acme.example")]

    endpoints = [dict(service=f"tool-{n}", identity=f"person-{n}", mcp=dict(url=base + f"/server/{n}")) for n in range(65)]
    row = one(dict(tools=endpoints))["manifest"]
    assert row["tools"] == [dict(service=e["service"], identity=e["identity"], mcp=dict(clean=dict(
        url=e["mcp"]["url"], transport="http"))) for e in endpoints[:30]]
    assert row["servers_limited"] and len(row["turn_servers"]) == 64
    assert row["turn_servers"][-1]["service"] == "tool-63"
    for entry in endpoints[:20]:
        entry["mcp"]["headers"] = {f"X-{n}": "x" * 490 for n in range(10)}
    row = one(dict(tools=endpoints[:20]))["manifest"]
    assert row["servers_limited"] and 0 < len(row["turn_servers"]) < 20
    assert row["tools_limited"] and len(row["tools"]) == 20
    assert len(json.dumps(row["tools"])) + len(json.dumps(row["turn_servers"])) <= 50000

    if REAL:
        bomb = "a0: &a0 [x, x]\n" + "".join(f"a{n}: &a{n} [*a{n-1}, *a{n-1}]\n" for n in range(1, 40)) + "tools: [{service: *a39}]\nname: *a39\n"
        row = one(bomb)
        assert row["manifest"]["tools"] == [] and row["manifest"]["name"] == "?", str(row)[:500]
        assert one("name: ops\ntools:\n  - service: docs\n    can: [yes]\n    since: 2026-01-01\n")["manifest"]["tools"] == [
            dict(service="docs", can=[True], since="2026-01-01")]


with tempfile.TemporaryDirectory(prefix="manifest-") as root:
    check(Path(os.path.realpath(root)))
print("PASS", "with PyYAML" if REAL else "with a stand-in for PyYAML")
