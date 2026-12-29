#!/usr/bin/python3 -B
"""Synthetic Antigravity plan usage reads. The runner's fake CLI is a copy of this file."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import signal
import stat
import subprocess
import sys
import time

sys.dont_write_bytecode = True
PLAN_THREAD = "00000000-0000-4000-8000-000000000001"
OWN_THREAD = "00000000-0000-4000-8000-000000000002"
RESET = "2027-01-05T00:00:00"


def send(**fields):
    print(json.dumps(fields), flush=True)


def usage_peer(root):
    """Record what the read was given, then answer as the case asks."""
    home = Path.cwd()
    login = home / ".gemini"
    files = {str(p.relative_to(login)): [stat.S_IMODE(p.lstat().st_mode), p.read_text() if p.is_file() else None]
             for p in login.rglob("*")}
    env = {k: v for k, v in os.environ.items() if k not in ("HUB_TOKEN", "__CF_USER_TEXT_ENCODING")}
    action = (root / "usage-action").read_text()
    child = subprocess.Popen(["/bin/sleep", "600"]).pid if action == "hang" else 0
    row = dict(pid=os.getpid(), child=child, folder=home.name, mode=stat.S_IMODE(home.stat().st_mode),
               entries=sorted(p.name for p in home.iterdir()), files=files, env=env, argv=sys.argv[1:],
               stdin=sys.stdin.read())
    with (root / "usage-journal").open("a") as log:
        log.write(json.dumps(row) + "\n")
    # The CLI writes its own log and state into the folder it calls home.
    Path("usage.log").write_text("synthetic log")
    if action == "hang":
        time.sleep(600)
    if action == "error":
        send(status="ERROR", error="synthetic-private-output")
        return
    if action == "empty":
        return
    marker = next(json.loads(text) for _, text in files.values() if text)
    spent = marker["revision"] == 2

    def bucket(name, window, left, reset, disabled=False):
        return dict(id=name, window=window, remaining_fraction=left, reset_time=reset, disabled=disabled)

    groups = [
        dict(name="Gemini Models", buckets=[
            bucket("gemini-weekly", "weekly", 0 if spent else 0.25, RESET + "Z"),
            bucket("gemini-5h", "5h", 0.5, RESET + "Z", disabled=not spent)]),
        dict(name="Claude and GPT Models", buckets=[bucket("3p-5h", "5h", 0, RESET + "Z")]),
    ]
    print("synthetic-private-output before the answer", flush=True)
    send(status="SUCCESS", command=dict(name="usage", data=dict(groups=groups)))


def turn_peer():
    count = 0
    thread = PLAN_THREAD if os.getenv("GEMINI_HOME") else OWN_THREAD
    for raw in sys.stdin:
        row = json.loads(raw)
        method = row["method"]
        if method == "initialize":
            result = dict(agentInfo=dict(version="1.5.22"),
                          agentCapabilities=dict(sessionCapabilities=dict(resume={})))
        elif method == "authenticate":
            result = {}
        elif method in ("session/new", "session/resume"):
            result = dict(sessionId=thread, configOptions=[
                dict(id="model", currentValue="gemini-4-neon", options=[dict(value="gemini-4-neon")]),
                dict(id="thinking_level", category="thought_level", currentValue="high")])
        elif method == "session/prompt":
            count += 1
            update = dict(sessionUpdate="agent_message_chunk", messageId=f"m-{count}",
                          content=dict(type="text", text="synthetic reply"))
            send(jsonrpc="2.0", method="session/update", params=dict(sessionId=thread, update=update))
            result = dict(stopReason="end_turn", usage=dict(inputTokens=8, outputTokens=2))
        else:
            raise AssertionError("unexpected synthetic ACP method")
        send(jsonrpc="2.0", id=row["id"], result=result)


if Path(sys.argv[0]).name == "fake-provider":
    assert os.environ["TICO_SYNTHETIC"] == "1" and sys.argv[1] == "antigravity"
    if "usage" in sys.argv:
        assert (Path.cwd().parent / ".synthetic").is_file()
        usage_peer(Path.cwd().parent)
    else:
        assert (Path.cwd() / ".synthetic").is_file() and sys.argv[2] == "acp"
        turn_peer()
    raise SystemExit

import integration  # noqa: E402

integration.FAKE = Path(__file__)
CONFIG = dict(runtime="antigravity", harness="antigravity", model="gemini-4-neon")
ONE = dict(runtime="antigravity", id="one", revision=1, billing="subscription", kind="antigravity_login")
TWO = dict(ONE, id="two", revision=2)
NOTICE = "Antigravity plan usage: "
UNUSED = ("GEMINI_HOME", "GEMINI_API_KEY", "GOOGLE_APPLICATION_CREDENTIALS", "GOOGLE_CLOUD_PROJECT",
          "AGY_ADC_AUTH", "AGY_UNIFIED_LOGIN", "BROWSER")
ENV = dict(PATH="/usr/bin:/bin", HOME=".", USERPROFILE=".", LANG="C.UTF-8", TICO_SYNTHETIC="1", PYTHONUNBUFFERED="1",
           AGY_CLI_DISABLE_AUTO_UPDATE="true", AGY_CLI_FORCE_FILE_TOKEN_STORAGE="1", AGY_ACP_FORCE_FILE_STORAGE="1",
           SSH_CONNECTION="127.0.0.1 0 127.0.0.1 0")


def reads(root):
    path = root / "usage-journal"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


@contextmanager
def fixture(plans, *, usage=None, action="answer"):
    with integration.fixture(["synthetic"] * len(plans), mode="resume") as hub:
        root = hub.root
        (root / "usage-action").write_text(action)
        options = root / "runner.json"
        config = json.loads(options.read_text())
        offers = {"turn_homes": True, "logins": {"probe": dict(accepted=True, acp_check=True, acp_timeout_ms=5000)}}
        if usage is not None:
            offers["agy_usage"] = usage
        config.update(computer_logins_v1=True, idle_exit_ms=500, synthetic={
            "installed": {"antigravity": True}, "accounts": {"operations": []}, "account_offers": offers})
        options.write_text(json.dumps(config))
        original = hub.handle
        hub.rows = []

        def handle(path, data, key):
            wire = json.dumps(data)
            for private in ("antigravity-oauth", ".page-", "subscription-fixture", "synthetic-private-output"):
                assert private not in wire
            if path == "runners/assignments":
                return 200, [dict(bot="fixture", runner_id="test", config=CONFIG, computer_logins_v1=True)]
            if path == "runner-logins":
                return 200, {"logins": []}
            status, response = original(path, data, key)
            if path == "runners/heartbeat":
                hub.rows.append(data["readiness"]["runtimes"].get("antigravity", {}))
                response.update(subscription_accounts=True, subscription_usage_sources=True,
                                subscription_usage_attempts=True)
            if path == "jobs/claim" and response["attempt"]:
                row = response["attempt"]
                plan = plans[int(row["id"][1:]) - 1]
                row["config"] = CONFIG
                if plan:
                    row["subscriptions"] = [plan]
            return status, response

        hub.handle = handle
        hub.options["env"].update({name: "unused-fixture" for name in UNUSED})
        yield hub


def run(hub, *, kept=()):
    """Run to idle exit and return the usage notices the runner logged."""
    done = subprocess.run([integration.RUNNER, "run"], **hub.options, check=True, timeout=35,
                          stderr=subprocess.PIPE, text=True)
    assert not hub.errors and hub.heartbeat
    assert hub.completions and all(result["outcome"] == "completed" for result in hub.completions.values())
    assert "synthetic-private-output" not in done.stderr and "antigravity-oauth" not in done.stderr
    # The folder, its record and the turn homes are all gone.
    assert not list(hub.root.glob(".page-*"))
    records = hub.root / ".agy-scratch"
    assert not records.exists() or not list(records.iterdir())
    assert set((hub.root / "subscription-fixture").glob("turn-*")) == set(kept)
    return [line.removeprefix(NOTICE) for line in done.stderr.splitlines() if line.startswith(NOTICE)]


def gone(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    try:
        return ") Z " in Path(f"/proc/{pid}/stat").read_text()
    except OSError:
        return not Path(f"/proc/{pid}").exists() and Path("/proc/self").exists()


def wait_gone(pids):
    deadline = time.monotonic() + 5
    while not all(gone(pid) for pid in pids):
        assert time.monotonic() < deadline, "a process the read started is still running"
        time.sleep(.02)


def private_home(row, unified, revision):
    """The folder is private and holds one inert marker in the plan's own storage style."""
    assert row["mode"] == 0o700, oct(row["mode"])
    assert row["entries"] == [".gemini"], (len(row["entries"]), "Library" in row["entries"],
                                             ".cache" in row["entries"], ".gemini" in row["entries"])
    assert row["stdin"] == "", "unexpected input"
    assert row["argv"] == ["antigravity", "--log-file", "./usage.log", "usage", "--json"]
    base = "antigravity-cli/antigravity-oauth-token"
    names = {base + "-unified", base + "-unified-session"} if unified else {base}
    assert set(row["files"]) == {"antigravity-cli"} | names
    assert row["files"].pop("antigravity-cli") == [0o700, None]
    assert all(mode == 0o600 for mode, _ in row["files"].values())
    if unified:
        assert row["files"].pop(base + "-unified-session")[1] == ""
    (_, text), = row["files"].values()
    assert json.loads(text) == dict(fixture=True, unified=unified, revision=revision)
    assert not set(UNUSED) & row["env"].keys()
    # The system Python launcher on macOS adds variables after exec.
    # Measure its additions with the same binary and a clean fixed input,
    # never by copying the worker's environment or logging its contents.
    expected = ENV
    if sys.platform == "darwin":
        import tempfile
        with tempfile.TemporaryDirectory() as home:
            code = ("import os,json; print(json.dumps({k:v for k,v in os.environ.items() "
                    "if k != '__CF_USER_TEXT_ENCODING'}))")
            expected = json.loads(subprocess.check_output(
                ["/usr/bin/python3", "-B", "-c", code], cwd=home, env=ENV))
        assert not set(UNUSED) & expected.keys()
        print("Apple system Python extra field count", len(expected) - len(ENV))
    assert all(row["env"].get(k) == v for k, v in ENV.items())
    assert row["env"] == expected, (len(row["env"]), len(expected), row["env"].keys() == expected.keys())


def readings():
    with fixture([ONE, ONE, TWO, None], usage={"unified": ["two"]}) as hub:
        notices = run(hub)
        assert notices == [], notices
        assert len(hub.completions) == 4, len(hub.completions)
        # The second turn on a plan is inside its ten minutes. A turn without a plan reads nothing.
        first, second = reads(hub.root)
        assert first["folder"] != second["folder"]
        private_home(first, False, 1)
        private_home(second, True, 2)
        assert "weekly" not in hub.rows[0]
        for plan, aid, used in (("one", "a1", 75), ("two", "a3", 100)):
            found = [row for row in hub.rows if row.get("weekly", {}).get("subscription_id") == plan]
            assert found, plan
            week = found[0]["weekly"]
            assert week["used_percent"] == used and week["resets_at"].startswith(RESET)
            assert week["origin"] == "subscription" and week["attempt_id"] == aid
            # A disabled bucket and another model group are not this plan's window.
            assert ("five_hour" in found[0]) == (plan == "two")
        five = hub.rows[-1]["five_hour"]
        assert five["used_percent"] == 50 and five["subscription_id"] == "two" and five["attempt_id"] == "a3"


def refused():
    for action in ("error", "empty"):
        with fixture([ONE, ONE], usage={}, action=action) as hub:
            # A read that finds nothing still holds off the next one.
            assert run(hub) == ["agy gave no usage reading"], action
            assert len(reads(hub.root)) == 1
            assert not any("weekly" in row or "five_hour" in row for row in hub.rows)


def too_long():
    with fixture([ONE], usage={"timeout_ms": 1500}, action="hang") as hub:
        assert run(hub) == ["agy took too long"]
        row, = reads(hub.root)
        assert row["child"]
        wait_gone([row["pid"], row["child"]])
        assert not any("weekly" in row for row in hub.rows)


def left_behind(case="clean"):
    with fixture([ONE], usage={}, action="hang") as hub:
        root = hub.root
        with subprocess.Popen([integration.RUNNER, "run"], **hub.options) as child:
            try:
                deadline = time.monotonic() + 15
                while not reads(root):
                    assert child.poll() is None and time.monotonic() < deadline
                    time.sleep(.01)
            finally:
                child.kill()
                child.wait()
                # The killed runner cannot stop the group. Clear it here.
                for row in reads(root):
                    try:
                        os.killpg(row["pid"], signal.SIGKILL)
                    except (ProcessLookupError, PermissionError):
                        pass
        row, = reads(root)
        wait_gone([row["child"]])
        folder, = root.glob(".page-*")
        record, = (root / ".agy-scratch").iterdir()
        assert folder.name == row["folder"] and record.name == "check-" + folder.name[6:]
        assert (folder / ".gemini").is_dir()
        # A parked ACP peer can also leave its separate turn home.
        parent = root / "subscription-fixture"
        home, = parent.glob("turn-*")
        marker = home / "revision.json"
        record, = parent.glob(".owned-*")
        assert marker.read_text() == "1" and record.stat().st_mode & 0o077 == 0
        if case == "replaced":
            home.rename(parent / "different")
            home.mkdir(mode=0o700)
            marker.write_text("1")
            marker.chmod(0o600)
        if case == "changed":
            marker.write_text("2")
        if case == "unrecorded":
            record.unlink()
        if case == "foreign":
            (home / "draft").write_text("keep")
        if case == "linked":
            record.rename(parent / "saved")
            record.symlink_to(parent / "saved")
        # The next start clears the usage read. A changed or unowned turn
        # directory must stay untouched even when it has the expected name.
        (root / "usage-action").write_text("answer")
        notices = run(hub, kept=[] if case == "clean" else [home])
        assert notices == [], notices
        assert len(reads(root)) == 1, len(reads(root))
        if case == "clean":
            assert not record.exists()
        else:
            assert marker.read_text() == ("2" if case == "changed" else "1")
        if case == "foreign":
            assert (home / "draft").read_text() == "keep"
        if case == "linked":
            assert record.is_symlink() and (parent / "saved").is_file()


def preserved():
    for case in ("unrecorded", "changed", "replaced", "foreign", "linked"):
        left_behind(case)
        print("PASS preservation", case, flush=True)


def default_off():
    with fixture([ONE]) as hub:
        assert run(hub) == [] and len(hub.completions) == 1
        assert not reads(hub.root) and not any("weekly" in row for row in hub.rows)


failed = []
for case in (readings, refused, too_long, left_behind, preserved, default_off):
    try:
        case()
    except Exception:
        import traceback
        traceback.print_exc()
        failed.append(case.__name__)
    else:
        print("PASS", case.__name__, flush=True)
if failed:
    raise SystemExit("Failed scenarios " + ", ".join(failed))
print("PASS Antigravity usage reads in a private folder with both marker styles and a clean environment")
print("PASS usage heartbeat attribution, cooldown, timeout, folder removal, restart clearing and default off")
