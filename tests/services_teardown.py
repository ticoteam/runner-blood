"""Exercise browser/relay/proxy/watcher teardown, token binding and site contracts."""
import base64
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

BINARY = Path(sys.argv[1]).resolve(strict=True)
ENV = {
    "PATH": os.defpath,
    "HOME": "/dev/null",
    "GIT_CONFIG_GLOBAL": "/dev/null",
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_TERMINAL_PROMPT": "0",
    "GIT_ALLOW_PROTOCOL": "",
}


def b64url(payload):
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def run_services(*events):
    with tempfile.TemporaryDirectory(prefix="blood-runner-teardown-", dir="/tmp") as tmp:
        (Path(tmp) / ".synthetic").touch()
        proc = subprocess.run(
            [str(BINARY), "services"],
            cwd=tmp,
            env={"HOME": tmp, "PATH": os.defpath},
            input="".join(json.dumps(e) + "\n" for e in events),
            text=True,
            timeout=15,
            check=True,
            capture_output=True,
        )
    rows = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
    assert len(rows) == len(events), (len(rows), len(events))
    return rows


def test_relay_tokens_and_teardown():
    bound = f"tpx1.{b64url({'a': 'att-1', 't': 'close-crm'})}.synthetic-mac"
    standin = f"tpx1.{b64url({'t': 'close-crm'})}.synthetic-mac"
    watcher = f"tpx1.{b64url({'e': 1, 'r': 'r1', 's': 'bot:ops', 't': 'x'})}.synthetic-mac"

    rows = run_services(
        dict(op="relay", verb="verify_token", meta=dict(token=bound)),
        dict(op="relay", verb="verify_token", meta=dict(token=standin)),
        dict(op="relay", verb="verify_token", meta=dict(token=watcher)),
        dict(op="relay", verb="verify_token", meta=dict(token="plain-api-key")),
        dict(op="relay", verb="lend", scope="s1", service="tool", attempt="att-1",
             meta=dict(token=standin)),
        dict(op="relay", verb="lend", scope="s1", service="tool", attempt="att-1",
             meta=dict(token=bound)),
        dict(op="relay", verb="lend", scope="s2", service="tool", attempt="att-1",
             meta=dict(token=bound)),
        dict(op="relay", verb="lend", scope="s3", service="tool", attempt="att-2"),
        dict(op="relay", verb="begin_inflight", scope="s1", service="tool", attempt="att-1"),
        dict(op="relay", verb="begin_inflight", scope="s1", service="tool", attempt="att-1"),
        dict(op="relay", verb="end_inflight", scope="s1", service="tool", attempt="att-1"),
        dict(op="relay", verb="pause", scope="s1", service="tool", attempt="att-1"),
        dict(op="relay", verb="window_check", meta=dict(connection_window=131070, stream_window=65535)),
        dict(op="relay", verb="window_check", meta=dict(connection_window=196605, stream_window=65535)),
        dict(op="relay", verb="cancel", scope="s2", service="tool", attempt="att-1"),
        dict(op="relay", verb="teardown", attempt="att-1"),
        dict(op="relay", verb="call", scope="s1", service="tool", attempt="att-1",
             method="GET", path="/api/v2/tool-proxy/fixture"),
        dict(op="relay", verb="call", scope="s3", service="tool", attempt="att-2",
             method="GET", path="/api/v2/tool-proxy/fixture", status=200, length=4, chunks=[4]),
    )
    assert rows[0]["valid"] is True
    assert all(rows[i]["valid"] is False for i in (1, 2, 3))
    assert rows[4]["status"] == 403 and rows[4]["error"] == "token_not_attempt_bound"
    assert rows[5]["active"] is True and rows[6]["active"] is True and rows[7]["active"] is True
    assert rows[8]["inflight"] == 1 and rows[9]["inflight"] == 2 and rows[10]["inflight"] == 1
    assert rows[11]["status"] == 200
    assert rows[12]["room_ok"] is False and rows[12]["paused"] == 1 and rows[12]["active"] == 2
    assert rows[13]["room_ok"] is True and rows[13]["required"] == 196605
    assert rows[14]["cancelled"] is True and rows[14]["aborted_inflight"] == 0
    assert rows[15] == dict(status=200, released=1, aborted_inflight=1)
    assert rows[16]["status"] == 403 and rows[16]["error"] == "no_lease"
    assert rows[17] == dict(status=200, received=4)


def test_browser_contracts_and_teardown():
    contract = dict(scheme="http", host="app.fixture.invalid", allow_http=False,
                    allowed_hosts=["app.fixture.invalid"], is_password=True, field_kind="password")
    rows = run_services(
        dict(op="browser", profile="p1", verb="open", url="fixture://form", meta=dict(lock_live=True)),
        dict(op="browser", profile="p1", verb="open", url="fixture://form", meta=dict(stale_lock=True, helpers=3)),
        dict(op="browser", profile="p1", verb="read"),
        dict(op="browser", profile="p1", verb="fill", element="1-1", secret=True,
             meta=dict(site_contract=contract)),
        dict(op="browser", profile="p1", verb="fill", element="1-1", secret=True,
             meta=dict(site_contract=dict(contract, scheme="https", field_kind="text"))),
        dict(op="browser", profile="p1", verb="fill", element="1-1", secret=True,
             meta=dict(site_contract=dict(contract, scheme="https", host="other.invalid"))),
        dict(op="browser", profile="p1", verb="fill", element="1-1", secret=True,
             meta=dict(site_contract=dict(contract, allow_http=True))),
        dict(op="browser", profile="p2", verb="open", url="fixture://form", meta=dict(helpers=2)),
        dict(op="browser", profile="*", verb="teardown"),
        dict(op="browser", profile="p1", verb="read"),
    )
    assert rows[0]["status"] == 423 and rows[0]["error"] == "profile_locked"
    assert rows[1]["status"] == 200 and rows[2]["field"] == "1-1"
    assert rows[3]["status"] == 403 and rows[3]["error"] == "http_not_allowed"
    assert rows[4]["status"] == 403 and rows[4]["error"] == "password_field_required"
    assert rows[5]["status"] == 403 and rows[5]["error"] == "site_not_allowed"
    assert rows[6]["status"] == 200 and rows[6]["filled"] is True
    assert rows[7]["status"] == 200
    assert rows[8] == dict(status=200, closed=2, helpers_stopped=5)
    assert rows[9]["status"] == 409 and rows[9]["error"] == "profile_closed"


def test_proxy_attempt_teardown():
    exit_cfg = dict(browser_exit=dict(name="fixture"))
    rows = run_services(
        dict(op="proxy", verb="turn", bot="alpha", meta=exit_cfg),
        dict(op="proxy", verb="turn", bot="beta", meta=exit_cfg),
        dict(op="proxy", verb="allow", bot="alpha", attempt="att-1", meta=dict(uid=1001)),
        dict(op="proxy", verb="allow", bot="beta", attempt="att-1", meta=dict(uid=1001)),
        dict(op="proxy", verb="allow", bot="beta", attempt="att-2", meta=dict(uid=1002)),
        dict(op="proxy", verb="always", bot="alpha", attempt="att-1", meta=dict(uid=1002)),
        dict(op="proxy", verb="teardown_attempt", attempt="att-1"),
        dict(op="proxy", verb="admits", bot="alpha", isolated=True, meta=dict(uid=1001)),
        dict(op="proxy", verb="admits", bot="beta", isolated=True, meta=dict(uid=1001)),
        dict(op="proxy", verb="admits", bot="alpha", isolated=True, meta=dict(uid=1002)),
        dict(op="proxy", verb="admits", bot="beta", isolated=True, meta=dict(uid=1002)),
    )
    assert rows[6] == dict(status=200, revoked=2)
    assert rows[7]["allowed"] is False and rows[8]["allowed"] is False
    assert rows[9]["allowed"] is True and rows[10]["allowed"] is True


def test_watcher_teardown_and_scrubbing():
    with tempfile.TemporaryDirectory(prefix="blood-runner-watch-td-", dir="/tmp") as tmp:
        root = Path(tmp)
        (root / ".synthetic").touch()
        def wt(action, task="task-1", refused=False):
            proc = subprocess.run(
                [str(BINARY), "worktree", action, "fixture/project", task],
                cwd=root, env=ENV, capture_output=True, text=True, timeout=15,
            )
            row = json.loads(proc.stdout)
            assert proc.returncode == int(refused), (action, proc.returncode, row)
            return row

        wt("sync")
        program = root / "repos/fixture__project/watcher-task-1.txt"
        program.write_text("seen tpx1.abc.def and sk-ant-secret99 and sk-proj-key42\n")
        (root / ".repository-request.json").write_text(json.dumps(dict(now_ms=1000, every=60, timeout=2)))
        finished = wt("watch")
        assert finished["state"] == "finished"
        assert all(tok not in finished["log"] for tok in ("tpx1.", "sk-ant-", "sk-proj-"))
        assert finished["log"] == "seen [redacted] and [redacted] and [redacted]"
        running = root / "watchers/fixture__project/task-1.running"
        assert not running.exists()

        # Timeout must also tear down the active .running marker via defer.
        (root / ".repository-request.json").write_text(
            json.dumps(dict(now_ms=70000, every=60, timeout=1, fixture_timeout=True))
        )
        wt("watch", refused=True)
        assert not running.exists()

        # Disabling a watcher with a leftover .running marker cleans it up.
        running.write_text("stale")
        (root / ".repository-request.json").write_text(json.dumps(dict(enabled=False, now_ms=130000)))
        disabled = wt("watch")
        assert disabled == dict(state="disabled", cleaned=True)
        assert not running.exists()
        assert wt("watch") == dict(state="disabled")


if __name__ == "__main__":
    test_relay_tokens_and_teardown()
    test_browser_contracts_and_teardown()
    test_proxy_attempt_teardown()
    test_watcher_teardown_and_scrubbing()
    print("PASS services teardown, token binding, site contracts and watcher cleanup")
