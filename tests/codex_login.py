"""Synthetic plan probes, distinct from any active Codex turn."""
from datetime import datetime, timezone
import json
import sys

sys.dont_write_bytecode = True
from integration import fixture, run  # noqa: E402


CLI = r'''#!/usr/bin/python3
import json
import os
from pathlib import Path
import sys

root = Path(__file__).resolve().parent
here = Path.cwd()
assert os.environ["TICO_SYNTHETIC"] == "1" and (root / ".synthetic").is_file()
assert here.parent == root and here.name.startswith(".page-") and not here.stat().st_mode & 0o077
assert os.environ["CODEX_HOME"] == os.environ["HOME"] == "."
assert "TICO_FIXTURE_HOME" not in os.environ and not list(here.iterdir())
assert os.environ["CODEX_INTERNAL_ORIGINATOR_OVERRIDE"] == "tico-keeper"
case = os.environ["TICO_SYNTHETIC_CASE"]
refresh = case in ("access", "refresh", "wrong", "spent", "partial", "unchanged")
store = "file" if refresh else "ephemeral"
assert sys.argv[1:] == [
    "codex", "app-server", "--listen", "stdio://", "-c", f'cli_auth_credentials_store="{store}"',
    "-c", "features.plugins=false", "-c", "features.remote_plugin=false", "-c", "features.apps=false",
    "-c", "analytics.enabled=false", "-c", "check_for_update_on_startup=false",
]


def receive(n, method, **params):
    packet = json.loads(sys.stdin.readline())
    if n:
        assert packet == dict(jsonrpc="2.0", id=n, method=method, params=params)
    else:
        assert packet == dict(method=method, params=params)


def answer(n, **result):
    print(json.dumps(dict(id=n, result=result)), flush=True)


def listed(slug):
    return dict(model=slug, displayName=slug.upper(), defaultReasoningEffort="low",
                supportedReasoningEfforts=[dict(reasoningEffort=k) for k in ("low", "", "high")],
                description="discard")


receive(1, "initialize", clientInfo=dict(name="tico-keeper", version="0.1"), capabilities=dict(experimentalApi=True))
print('{"id":8,"result":{}}')
print('{"id":1,"method":"discard"}')
answer(1)
receive(0, "initialized")
if refresh:
    receive(3, "account/read", refreshToken=True)
else:
    receive(2, "account/login/start", type="chatgptAuthTokens", fixture=True)
    answer(2, type="chatgptAuthTokens")
    receive(3, "account/rateLimits/read")
with (root / "probes").open("a") as record:
    print(case, file=record)
if refresh:
    answer(3, account=None if case == "spent" else {}, account_matches=case != "wrong",
           access_changed=case in ("access", "wrong", "partial"), refresh_changed=case == "refresh",
           access_present=True, refresh_present=case != "partial")
    sys.exit(0)

weekly = dict(usedPercent=42, windowDurationMins=10080, resetsAt=1795860600)
other = dict(usedPercent=18, windowDurationMins=300, resetsAt=1795860300)
if case == "invalid":
    answer(3, rateLimits=dict(primary=weekly, secondary=weekly))
elif case == "plain":
    answer(3, rateLimits=dict(primary=weekly))
else:
    answer(3, rateLimitsByLimitId=dict(codex=dict(primary=other, secondary=weekly), ignored={}),
           rateLimits=dict(primary=dict(weekly, usedPercent=3)))
if case == "plain":
    # A model request would appear in the fixture's call counter.
    if sys.stdin.readline():
        (root / "unexpected").touch()
    sys.exit(0)
if case != "cached":
    fetched = "2026-11-28T10:00:00.249Z" if case == "stale" else "2026-11-28T10:00:00.250Z"
    marker = here / "models_cache.json"
    marker.touch(mode=0o600, exist_ok=False)
    marker.write_text(json.dumps(dict(fetched_at=fetched, models=[])))
round_number, cursor = 1, None
for n in range(4, 25):
    receive(n, "model/list", **({"cursor": cursor} if cursor else {}))
    with (root / "pages").open("a") as record:
        print(case, file=record)
    if case == "endless":
        answer(n, data=[listed("first")], nextCursor="again")
        cursor = "again"
        continue
    if case == "broken" and round_number == 2:
        print(json.dumps(dict(id=n, error=dict(code=-32603, message="discard"))), flush=True)
        break
    if case in ("named", "asked") and not cursor:
        rows = [listed("old")] if round_number == 1 else [listed("one"), dict(listed("hidden"), hidden=True)]
        cursor = "second"
        answer(n, data=rows, nextCursor=cursor)
        continue
    if round_number == 1:
        rows = [] if cursor else [listed("old")]
    elif case in ("named", "asked"):
        rows = [dict(listed("one"), defaultReasoningEffort="high"), dict(listed("two"), model=None, id="two")]
    elif case == "overflow":
        rows = [listed(f"item-{i}") for i in range(101)]
    elif case == "empty":
        rows = [dict(listed("hidden"), hidden=True)]
    elif case in ("legacy", "display"):
        rows = [
            dict(model="gpt-6.2-sol", displayName="GPT-6.2-Sol", defaultReasoningEffort="low",
                 supportedReasoningEfforts=[dict(reasoningEffort=e) for e in ("low", "ultra")]),
            dict(model="hidden", hidden=True), dict(model="", id=""),
            dict(model="gpt-7-preview", supportedReasoningEfforts=[dict(reasoningEffort="persistent")]),
        ]
    else:
        rows = [listed("one")]
    answer(n, data=rows, nextCursor=None)
    if round_number == 2:
        break
    round_number, cursor = 2, None
'''


def weekly_report(case):
    def window(used, reset):
        return dict(used_percent=used, resets_at=datetime.fromtimestamp(reset, timezone.utc).isoformat())

    row = dict(id=case, state="succeeded", seven_day=window(42, 1795860600), five_hour=window(18, 1795860300))
    if case == "invalid":
        return dict(id=case, state="failed")
    if case == "plain":
        row["five_hour"] = None
    if case in ("named", "asked", "empty", "cached", "stale"):
        labels = {"empty": [], "cached": ["old"], "stale": ["old"]}.get(case, ["one", "two"])
        row["codex_models"] = [
            dict(slug=name, efforts=["low", "high"], default_effort="low",
                 **({"display_name": name.upper()} if case == "named" else {})) for name in labels]
    if case in ("legacy", "display"):
        row["codex_models"] = [
            dict(slug="gpt-6.2-sol", efforts=["low", "ultra"], default_effort="low"),
            dict(slug="gpt-7-preview", efforts=["persistent"], default_effort=None),
        ]
        if case == "display":
            row["codex_models"][0]["display_name"] = "GPT-6.2-Sol"
            row["codex_models"][1]["display_name"] = None
    return row


def batch(refreshes, usage):
    with fixture() as hub:
        (hub.root / "fake-provider").write_text(CLI)
        modes = dict(refreshes={k: dict(enabled=True, refreshable=k != "absent") for k in refreshes},
                     usage={k: dict(enabled=True, now=1795860000, spawned_ms=1795860000250) for k in usage})
        config = hub.root / "runner.json"
        opts = dict(turn_homes=True, claude_login=dict(codex=modes))
        config.write_text(json.dumps(dict(json.loads(config.read_text()), synthetic=dict(account_offers=opts))))
        jobs = dict(refreshes=[dict(subscription="plan", lease=k, revision=3, provider="codex") for k in refreshes],
                    usage=[dict(subscription="plan", id=k, provider="codex", models=k != "plain",
                                display_names=k in ("named", "display")) for k in usage])
        if len(refreshes) < 4:
            jobs["refreshes"].append(dict(subscription="plan", lease="disabled", revision=3, provider="codex"))
        normal = hub.handle
        updates, reads, polls = [], [], []

        def handle(path, data, key):
            if path == "runner-claude-logins":
                assert key and data == {"live": []}
                polls.append(data)
                return 200, jobs
            if path == "runner-claude-logins/plan/refreshed":
                name = data["lease"]
                state = refreshes[name]
                expected = dict(lease=name, revision=3, state=state)
                if state == "succeeded":
                    expected["value"] = "fixture"
                assert key and data == expected
                record = hub.root / ".claude-pending" / f"plan.{name}.3.{state}.codex"
                assert record.is_file() and not record.is_symlink() and record.stat().st_nlink == 1
                assert record.stat().st_mode & 0o777 == 0o600 and record.read_bytes() == b"1"
                updates.append(name)
                if updates == ["access"]:
                    return 503, {}
                return 200, dict(stored=True, revision=7)
            if path == "runner-claude-logins/plan/usage":
                assert key and data == weekly_report(data["id"])
                reads.append(data["id"])
                return 200, {}
            return normal(path, data, key)

        hub.handle = handle
        run(hub)
        assert len(polls) == (2 if refreshes else 1)
        assert updates == (["access"] if "access" in refreshes else []) + list(refreshes)
        assert reads == list(usage)
        expected = [k for k in refreshes if k != "absent"] + list(usage)
        assert (hub.root / "probes").read_text().splitlines() == expected
        assert (hub.root / "pages").read_text().splitlines() == [k for k, pages in usage.items() for _ in range(pages)]
        assert not (hub.root / "unexpected").exists()
        assert not list(hub.root.glob(".page-*")) and not list((hub.root / ".claude-pending").iterdir())


batch(dict(access="succeeded", refresh="succeeded", wrong="failed", spent="rejected"),
      dict(named=4, plain=0, asked=4, empty=2))
batch(dict(absent="rejected", partial="failed", unchanged="failed"),
      dict(overflow=2, broken=2, endless=20, invalid=2))
batch({}, dict(cached=1, stale=1, display=2, legacy=2))
print("PASS isolated Codex plan refresh, usage, catalog paging, replacement, omissions and cached fallback")
