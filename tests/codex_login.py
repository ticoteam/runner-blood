"""Synthetic plan probes, distinct from any active Codex turn."""
from datetime import datetime, timezone
import json
import os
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
here = Path.cwd()
assert os.environ["TICO_SYNTHETIC"] == "1" and (root / ".synthetic").is_file()
assert here.parent == root and here.name.startswith(".page-") and not here.stat().st_mode & 0o077
assert os.environ["CODEX_HOME"] == os.environ["HOME"] == "."
assert "TICO_FIXTURE_HOME" not in os.environ and not list(here.iterdir())
assert os.environ["CODEX_INTERNAL_ORIGINATOR_OVERRIDE"] == "tico-keeper"
case = os.environ["TICO_SYNTHETIC_CASE"]
refresh = case in ("access", "refresh", "wrong", "spent", "partial", "unchanged", "proved", "unproved",
                   "eof", "rpc", "wrong_proof", "no_proof", "early", "early_bare", "init_error", "cut",
                   "no_account", "signed_out", "quiet", "malformed", "denied", "cut_denial", "filled",
                   "open_mode", "swap_home", "swap_line")
store = "file" if refresh else "ephemeral"
assert sys.argv[1:] == [
    "codex", "app-server", "--listen", "stdio://", "-c", f'cli_auth_credentials_store="{store}"',
    "-c", "features.plugins=false", "-c", "features.remote_plugin=false", "-c", "features.apps=false",
    "-c", "analytics.enabled=false", "-c", "check_for_update_on_startup=false",
]
working = root / ".claude-pending" / f"plan.{case}.3.working.codex"
if refresh:
    assert not working.is_symlink() and working.stat().st_nlink == 1 and working.stat().st_mode & 0o777 == 0o600
    folder, _, inode = working.read_text().split(":")
    assert folder == here.name and int(inode) == here.stat().st_ino


def rotate(home=here):
    os.close(os.open(home / "rotated", os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))


def started():
    with (root / "probes").open("a") as record:
        print(case, file=record)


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
if case in ("early", "early_bare", "init_error"):
    # The exchange ends before account/read, so the next frame has no reader.
    started()
    if case != "early_bare":
        rotate()
    os.close(0)
    if case == "init_error":
        print('{"id":1,"error":{"message":"fixture transport stopped"}}', flush=True)
    else:
        answer(1)
    os._exit(1)
answer(1)
receive(0, "initialized")
if refresh:
    receive(3, "account/read", refreshToken=True)
else:
    receive(2, "account/login/start", type="chatgptAuthTokens", fixture=True)
    answer(2, type="chatgptAuthTokens")
    receive(3, "account/rateLimits/read")
started()
if case in ("cut", "no_account", "signed_out", "quiet", "malformed", "denied", "cut_denial", "filled", "open_mode"):
    if case != "signed_out":
        rotate()
    if case == "filled":
        (here / "rotated").write_text("1")
    if case == "open_mode":
        (here / "rotated").chmod(0o644)
    if case == "cut":
        print('{"id":3,"result":{"acc', end="", flush=True)
    elif case == "malformed":
        print('{"id":3,"result":[]}', flush=True)
    elif case == "denied":
        answer(3, account=None, account_matches=True, access_changed=False, refresh_changed=False,
               access_present=True, refresh_present=True)
    elif case == "cut_denial":
        print(json.dumps(dict(id=3, result=dict(account={}, account_matches=False))), end="", flush=True)
    else:
        answer(3, account=None if case in ("no_account", "signed_out") else {})
    sys.exit(1)
if case == "swap_home":
    # The original folder rotated, then another took its name.
    rotate()
    here.rename(root / "original")
    here.mkdir(mode=0o700)
    rotate(here)
    sys.exit(1)
if case == "swap_line":
    rotate()
    working.rename(root / "line")
    working.symlink_to(root / "line")
    answer(3, account={})
    sys.exit(1)
if case in ("eof", "rpc", "wrong_proof", "no_proof"):
    if case != "no_proof":
        rotate()
    if case == "rpc":
        print('{"id":3,"error":{"message":"fixture transport stopped"}}', flush=True)
    if case == "wrong_proof":
        answer(3, account={}, account_matches=False, access_changed=True, access_present=True, refresh_present=True)
    sys.exit(1)
if case in ("proved", "unproved"):
    # Rotated or not, the answer never arrives.
    if case == "proved":
        rotate()
    (root / "launched").touch()
    time.sleep(6)
    sys.exit(0)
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


def configure(hub, modes, timeout_ms=60000):
    (hub.root / "fake-provider").write_text(CLI)
    config = hub.root / "runner.json"
    opts = dict(turn_homes=True, claude_login=dict(codex=modes, timeout_ms=timeout_ms))
    config.write_text(json.dumps(dict(json.loads(config.read_text()), synthetic=dict(account_offers=opts))))


def batch(refreshes, usage, timeout_ms=60000):
    with fixture() as hub:
        modes = dict(refreshes={k: dict(enabled=True, refreshable=k != "absent") for k in refreshes},
                     usage={k: dict(enabled=True, now=1795860000, spawned_ms=1795860000250) for k in usage})
        configure(hub, modes, timeout_ms)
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


def leased(name):
    return dict(subscription="plan", lease=name, revision=3, provider="codex")


def private_result(root, name):
    record = root / ".claude-pending" / name
    assert record.is_file() and not record.is_symlink() and record.stat().st_nlink == 1
    assert record.stat().st_mode & 0o777 == 0o600 and record.read_bytes() == b"1"
    return record


def probe_names(hub):
    return (hub.root / "probes").read_text().splitlines()


def restart():
    """Kill the runner with a durable result unacknowledged, then replay it once."""
    with fixture() as hub:
        configure(hub, dict(refreshes=dict(access=dict(enabled=True, refreshable=True))))
        normal = hub.handle
        delivered, stopped = threading.Event(), threading.Event()
        calls = []

        def handle(path, data, key):
            if path == "runner-claude-logins":
                calls.append("ask")
                return 200, dict(refreshes=[leased("access")])
            if path == "runner-claude-logins/plan/refreshed":
                assert key and data == dict(lease="access", revision=3, state="succeeded", value="fixture")
                calls.append("sent")
                private_result(hub.root, "plan.access.3.succeeded.codex")
                if not stopped.is_set():
                    delivered.set()
                    return 503, {}
                return 200, dict(stored=True, revision=4)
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
        marker = private_result(hub.root, "plan.access.3.succeeded.codex")
        sibling = hub.root / "unmanaged"
        sibling.write_text("1")
        sibling.chmod(0o600)
        soft = marker.with_name("plan.fake.3.succeeded.codex")
        soft.symlink_to(sibling)
        hard = marker.with_name("plan.linked.3.failed.codex")
        os.link(sibling, hard)
        stopped.set()
        calls.clear()
        run(hub)
        assert calls == ["sent", "ask"] and probe_names(hub) == ["access"]
        assert set(marker.parent.iterdir()) == {soft, hard}
        assert sibling.read_text() == "1" and sibling.stat().st_nlink == 2


def interrupted(name, state, *, alter=None, stop=signal.SIGKILL, keeps=False, bound=True):
    """Stop the runner before any result, then require one replay and no second app-server."""
    with fixture() as hub:
        configure(hub, dict(refreshes={name: dict(enabled=True, refreshable=True)}))
        normal = hub.handle
        calls = []
        offers = [leased(name)]

        def handle(path, data, key):
            if path == "runner-claude-logins":
                calls.append("ask")
                return 200, dict(refreshes=list(offers))
            if path == "runner-claude-logins/plan/refreshed":
                expected = dict(lease=name, revision=3, state=state)
                if state == "succeeded":
                    expected["value"] = "fixture"
                assert key and data == expected
                private_result(hub.root, f"plan.{name}.3.{state}.codex")
                calls.append("sent")
                return 200, dict(stored=True, revision=4)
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
        working = folder / f"plan.{name}.3.working.codex"
        assert list(folder.iterdir()) == [working]
        scratch, = hub.root.glob(".page-*")
        assert [item.name for item in scratch.iterdir()] == (["rotated"] if name == "proved" else [])
        line = working.read_text()
        if alter:
            alter(hub.root, working, scratch)
        before = sorted(item.name for item in scratch.iterdir())
        calls.clear()
        run(hub)
        # An unverified marker is never replayed. It only blocks a relaunch.
        assert calls == (["sent", "ask"] if bound else ["ask", "sent", "ask"])
        assert probe_names(hub) == [name]
        assert list(folder.iterdir()) == ([] if bound else [working])
        assert bound or working.read_text() == line
        assert list(hub.root.glob(".page-*")) == ([scratch] if keeps else [])
        if keeps:
            assert sorted(item.name for item in scratch.iterdir()) == before
        offers.clear()
        calls.clear()
        run(hub)
        assert calls == ["ask"] and probe_names(hub) == [name]


def substituted(name):
    """Swap the folder or its line while the runner is live. Neither copy may count as proof."""
    with fixture() as hub:
        configure(hub, dict(refreshes={name: dict(enabled=True, refreshable=True)}))
        normal = hub.handle
        calls, offers = [], [leased(name)]

        def handle(path, data, key):
            if path == "runner-claude-logins":
                calls.append("ask")
                return 200, dict(refreshes=list(offers))
            if path == "runner-claude-logins/plan/refreshed":
                assert key and data == dict(lease=name, revision=3, state="failed")
                private_result(hub.root, f"plan.{name}.3.failed.codex")
                calls.append("sent")
                return 200, dict(stored=True, revision=4)
            return normal(path, data, key)

        def kept():
            folder = hub.root / ".claude-pending"
            if name == "swap_home":
                scratch, = hub.root.glob(".page-*")
                assert not list(folder.iterdir())
                for home in (scratch, hub.root / "original"):
                    assert [item.name for item in home.iterdir()] == ["rotated"]
            else:
                line, = folder.iterdir()
                assert line.name == f"plan.{name}.3.working.codex" and line.is_symlink()
                assert (hub.root / "line").read_text().startswith(".page-")
                assert not list(hub.root.glob(".page-*"))

        hub.handle = handle
        run(hub)
        assert calls == ["ask", "sent", "ask"] and probe_names(hub) == [name]
        kept()
        offers.clear()
        calls.clear()
        run(hub)
        assert calls == ["ask"] and probe_names(hub) == [name]
        kept()


def refusals():
    def linked_proof(root, working, scratch):
        target = root / "elsewhere"
        target.touch(mode=0o600)
        (scratch / "rotated").unlink()
        (scratch / "rotated").symlink_to(target)

    def shared_proof(root, working, scratch):
        os.link(scratch / "rotated", root / "elsewhere")

    def login_file(root, working, scratch):
        (scratch / "auth.json").write_text("synthetic, never read")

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
        kept = working.with_name("plan.proved.3.rejected.codex")
        kept.write_text("1")
        kept.chmod(0o600)

    for alter in (linked_proof, shared_proof, login_file, replaced):
        interrupted("proved", "failed", alter=alter, keeps=True)
    for alter in (linked_marker, shared_marker):
        interrupted("proved", "failed", alter=alter, keeps=True, bound=False)
    interrupted("proved", "rejected", alter=result_first)


batch(dict(access="succeeded", refresh="succeeded", wrong="failed", spent="rejected"),
      dict(named=4, plain=0, asked=4, empty=2))
batch(dict(absent="rejected", partial="failed", unchanged="failed"),
      dict(overflow=2, broken=2, endless=20, invalid=2))
batch({}, dict(cached=1, stale=1, display=2, legacy=2))
batch(dict(eof="succeeded", rpc="succeeded", wrong_proof="failed", no_proof="failed"), dict(empty=2))
batch(dict(early="succeeded", early_bare="failed", init_error="succeeded", cut="succeeded"), dict(empty=2))
batch(dict(no_account="succeeded", signed_out="rejected", quiet="succeeded", malformed="succeeded"), dict(empty=2))
batch(dict(denied="rejected", cut_denial="failed", filled="failed", open_mode="failed"), dict(empty=2))
batch(dict(proved="succeeded", unproved="failed"), dict(empty=2), timeout_ms=1000)
restart()
interrupted("proved", "succeeded")
interrupted("unproved", "failed")
interrupted("proved", "succeeded", stop=signal.SIGINT)
refusals()
substituted("swap_home")
substituted("swap_line")
print("PASS isolated Codex plan refresh, usage, catalog paging, replacement, omissions, cached fallback, private result replay and interrupted refresh recovery")
