"""Relay managed harness requests against a private loopback hub.

Usage: harness_live.py RUNNER

Every version, download and failure is synthetic. No installer, registry,
PATH change, link or provider login is involved.
"""
from contextlib import contextmanager
import json
import os
import signal
import subprocess
import sys
import threading
import time

sys.dont_write_bytecode = True
import integration  # noqa: E402
import fallback_selection as peers  # noqa: E402
from integration import RUNNER, fixture, run  # noqa: E402

ACTIONS = "runner-harness-actions"
STATE, COPIES = "harnesses.json", "harness-copies.json"
PI = "pi (multi-provider)"


class Relay:
    """Record what the runner asks and says. Answer from plain attributes."""

    def __init__(self, hub):
        self.hub = hub
        self.lock = threading.Lock()
        self.original = hub.handle
        self.actions = []
        self.choices = None
        self.config = {}
        self.config_reply = lambda: (200, self.config)
        self.attempt = None
        self.assignments = [{"bot": "fixture", "runner_id": "test", "config": {"harness": "pi"}}]
        self.reports = []
        self.beats = []
        self.polls = []
        self.paths = []
        self.before_actions = lambda: None
        self.before_attempt = lambda path: None
        self.refuse = lambda action, state, tries: None
        hub.handle = self.handle

    def handle(self, path, data, key):
        with self.lock:
            self.paths.append(path)
        if path == "config":
            return self.config_reply()
        if path == "runner-credential-migration":
            return 200, dict(bots=[])
        if path == "runners/assignments":
            return 200, self.assignments
        if path == ACTIONS:
            with self.lock:
                self.polls.append(time.monotonic())
            self.before_actions()
            answer = {"actions": self.actions}
            if self.choices is not None:
                answer["choices"] = self.choices
            return 200, answer
        if path.startswith(ACTIONS + "/"):
            _, action, verb = path.split("/")
            assert verb == "report" and key and set(data) == {"state", "message"}
            assert data["state"] in ("running", "done", "failed") and len(data["message"]) <= 300
            with self.lock:
                tries = sum(a == action and s == data["state"] for a, s, *_ in self.reports)
                self.reports.append((action, data["state"], data["message"], key, time.monotonic()))
            return self.refuse(action, data["state"], tries) or (200, {})
        if path == "runners/heartbeat":
            with self.lock:
                self.beats.append(data["readiness"])
        if path.startswith("attempts/"):
            refused = self.before_attempt(path)
            if refused:
                return refused
        status, answer = self.original(path, data, key)
        if path == "jobs/claim" and self.attempt and answer["attempt"]:
            answer["attempt"]["config"] = self.attempt
        return status, answer

    def said(self, action):
        with self.lock:
            return [(state, message) for a, state, message, *_ in self.reports if a == action]

    def row(self, name, beat=-1):
        return self.beats[beat]["harnesses"][name]

    def file(self, name):
        return json.loads((self.hub.root / name).read_text())

    def configure(self, harnesses, **synthetic):
        path = self.hub.root / "runner.json"
        config = json.loads(path.read_text())
        config["synthetic"] = {"harnesses": harnesses, **synthetic}
        path.write_text(json.dumps(config))

    def clear(self):
        with self.lock:
            self.reports, self.beats, self.polls, self.paths = [], [], [], []


@contextmanager
def relay(harnesses, prompts=(), mode="normal", **synthetic):
    with fixture(prompts, mode) as hub:
        case = Relay(hub)
        case.configure(harnesses, **synthetic)
        yield case


def tools(version="9.0.0", **options):
    """An installed managed copy whose daily check is not due."""
    return dict(source="tools", version=version, checked=int(time.time()), **options)


def ask(ident, action, harness):
    return {"id": ident, "action": action, "harness": harness}


def wait_until(ready, what, timeout=10):
    deadline = time.monotonic() + timeout
    while not ready():
        assert time.monotonic() < deadline, what
        time.sleep(0.02)


def disabled():
    with fixture(["plain"]) as hub:
        case = Relay(hub)
        run(hub)
        assert len(hub.completions) == 1
        assert not any(path.startswith(ACTIONS) for path in case.paths), case.paths
        assert case.beats and all("harnesses" not in beat for beat in case.beats)
        assert not (hub.root / STATE).exists() and not (hub.root / COPIES).exists()


def update_waits_for_the_turn():
    # The hub holds the poll until a turn runs, so the claim itself proves that
    # the poll blocks nothing. The turn then holds the switch.
    with relay({"pi": tools(published="9.1.0", delay_ms=200)}, ["held"]) as case:
        running, release, polled = threading.Event(), threading.Event(), threading.Event()
        released = []

        def before_actions():
            polled.set()
            assert running.wait(8), "a pending poll held back the turn"

        def before_attempt(path):
            if path.endswith("/events") and not release.is_set():
                assert polled.wait(8)
                running.set()
                assert release.wait(12)

        def let_go():
            if not running.wait(10):
                return
            time.sleep(1.2)
            released.append(time.monotonic())
            release.set()

        case.before_actions, case.before_attempt = before_actions, before_attempt
        case.refuse = lambda action, state, tries: (503, {}) if state == "done" and tries < 2 else None
        case.actions = [ask("u1", "update", "pi")]
        timer = threading.Thread(target=let_go)
        timer.start()
        try:
            run(case.hub)
        finally:
            timer.join()
        assert len(case.hub.completions) == 1
        waiting = ("running", f"{PI} updates when no turn is using it")
        done = ("done", f"{PI} is at 9.1.0")
        assert case.said("u1") == [waiting, done, done, done], case.reports
        assert case.reports[0][4] < released[0] < case.reports[1][4]
        # One idempotency key per answer, not per attempt.
        keys = [report[3] for report in case.reports]
        assert keys[1] == keys[2] == keys[3] != keys[0], keys
        row = case.row("pi")
        assert (row["version"], row["source"], row["managed"], row["wanted"], row["state"]) == (
            "9.1.0", "tools", True, True, "idle"), row


def answers_and_pins():
    sources = {"claude-code": tools(published="9.1.0", delay_ms=50), "codex": dict(version="9.0.0"), "pi": tools()}
    unknown = ("failed", "This computer does not know that harness")
    with relay(sources) as case:
        case.actions = [
            ask("b1", "update", "nope"), ask("b2", "update", "codex"), ask("b3", "pin", "pi"),
            ask("b4", "update", "antigravity"), ask("b5", "update", "claude-code"),
            ask("b6", "update", "claude-code"), ask("b7", "bounce", "pi"), ask(8, "unpin", "codex"),
            ask("../x", "pin", "codex"), ask("", "pin", "codex"), "noise", ask("b1", "pin", "pi"),
        ]
        run(case.hub)
        assert case.said("b1") == [unknown] and case.said("b7") == [unknown]
        assert case.said("b2") == [("failed", "Codex was installed outside Tico; update it where it was installed")]
        assert case.said("b3") == [("done", f"{PI} is pinned to 9.0.0")]
        assert case.said("b4") == [("failed", "Antigravity is not installed on this computer")]
        assert case.said("b5") == [("running", "Claude Code updates when no turn is using it"),
                                   ("done", "Claude Code is at 9.1.0")]
        assert case.said("b6") == [("running", "An update is already waiting")]
        assert case.said("8") == [("done", "Codex follows the newest release again")]
        assert {report[0] for report in case.reports} == {"b1", "b2", "b3", "b4", "b5", "b6", "b7", "8"}
        assert case.file(STATE)["overrides"]["pi"] == {"policy": "pinned", "pin": "9.0.0"}

        # Pins and installed versions outlive the process.
        case.clear()
        case.actions = []
        run(case.hub)
        assert not case.reports
        row = case.row("pi", 0)
        assert (row["pinned"], row["pin"], row["version"]) == (True, "9.0.0", "9.0.0"), row
        assert case.row("claude-code", 0)["version"] == "9.1.0"

        case.actions = [ask("b9", "unpin", "pi")]
        run(case.hub)
        assert case.said("b9") == [("done", f"{PI} follows the newest release again")]
        assert case.file(STATE)["overrides"]["pi"] == {"policy": "latest", "pin": ""}


def one_worker():
    slow = dict(published="9.1.0", delay_ms=400)
    for delayed in (False, True):
        with relay({"claude-code": tools(**slow), "pi": tools(**slow)}) as case:
            case.actions = [ask("second-id", "update", "pi"), ask("first-id", "update", "claude-code")]
            copies = case.hub.root / COPIES
            # The relay may be behind while the single worker is still progressing.
            # Read each published version and timestamp from the same open inode.
            changed = []
            versions = set()

            def installed():
                try:
                    with copies.open("rb") as handle:
                        stamp = os.fstat(handle.fileno()).st_mtime_ns
                        state = json.load(handle)
                except FileNotFoundError:
                    return False
                for name in ("pi", "claude-code"):
                    if name not in versions and state[name]["version"] == "9.1.0":
                        changed.append((name, stamp))
                        versions.add(name)
                return len(changed) == 2

            release = threading.Event()

            def pause(action, state, tries):
                if delayed and action == "second-id" and state == "running" and not tries:
                    assert release.wait(1.8), "the worker stopped while the relay was waiting"

            case.refuse = pause
            with subprocess.Popen([RUNNER, "run"], **case.hub.options) as child:
                try:
                    wait_until(installed, "both harness updates")
                    if delayed:
                        assert len(case.reports) == 1
                finally:
                    release.set()
                assert child.wait(timeout=35) == 0
            order = [(action, state) for action, state, *_ in case.reports]
            assert order == [("second-id", "running"), ("first-id", "running"),
                             ("second-id", "done"), ("first-id", "done")], order
            assert [name for name, _ in changed] == ["pi", "claude-code"]
            switch_gap = (changed[1][1] - changed[0][1]) / 1e9
            arrival_gap = case.reports[3][4] - case.reports[2][4]
            print(f"update queue delayed={delayed} switch_s={switch_gap:.4f} arrival_s={arrival_gap:.4f}",
                  flush=True)
            assert switch_gap > 0.25


def daily_update():
    now = time.time()
    # Only the copy left by an earlier process can be ready this quickly.
    source = {"pi": tools(published="9.1.0", delay_ms=60000)}
    left = {"pi": {"version": "9.0.0", "copies": [{"version": "", "whole": False}, {"version": "9.1.0", "whole": True}]}}
    state = {"overrides": {}, "checked": {"pi": now}, "latest": {"pi": "9.1.0"}, "failed": [], "unknown": 1}
    with relay(source) as case:
        (case.hub.root / STATE).write_text(json.dumps({**state, "cold_wait": {"pi": now - 49 * 3600}}))
        (case.hub.root / COPIES).write_text(json.dumps(left))
        run(case.hub)
        assert case.row("pi")["version"] == "9.1.0"
        saved = case.file(STATE)
        assert "cold_wait" not in saved and "unknown" not in saved and saved["failed"] == {}
        assert case.file(COPIES)["pi"] == {"version": "9.1.0", "copies": []}
    with relay(source) as case:
        (case.hub.root / STATE).write_text(json.dumps(state))
        (case.hub.root / COPIES).write_text(json.dumps(left))
        run(case.hub)
        row = case.row("pi")
        assert (row["version"], row["state"], row["update_available"]) == ("9.0.0", "updating", True), row
        wait = case.file(STATE)["cold_wait"]["pi"]
        assert now - 2 <= wait <= time.time()
        # A restart keeps the first wait. A pin then drops the waiting copy.
        run(case.hub)
        assert case.file(STATE)["cold_wait"]["pi"] == wait
        case.actions = [ask("p1", "pin", "pi")]
        run(case.hub)
        assert case.said("p1") == [("done", f"{PI} is pinned to 9.0.0")]
        assert "cold_wait" not in case.file(STATE)
        assert case.file(COPIES)["pi"] == {"version": "9.0.0", "copies": []}


def failed_install():
    absent = dict(published="9.0.0", delay_ms=20)
    with relay({"codex": dict(absent, errors=["npm exited 1:\n no network"])}) as case:
        case.assignments = [{"bot": "fixture", "config": {"runtime": "codex"}, "probe": {"installed": False}}]
        run(case.hub)
        failure = case.file(STATE)["failed"]["codex"]
        assert (failure["error"], failure["kind"], failure["tries"], failure["retry_after"]) == (
            "npm exited 1: no network", "install", 1, 60), failure
        case.configure({"codex": absent})
        case.clear()
        run(case.hub)
        row = case.row("codex")
        assert (row["installed"], row["state"], row["detail"]) == (False, "failed", "npm exited 1: no network"), row
        assert case.beats[-1]["bots"]["fixture"]["problems"] == ["Runtime executable is not on PATH"]
        saved = case.file(STATE)
        saved["failed"]["codex"]["at"] -= 61
        (case.hub.root / STATE).write_text(json.dumps(saved))
        run(case.hub)
        row = case.row("codex")
        assert (row["installed"], row["version"], row["source"]) == (True, "9.0.0", "tools"), row
        assert case.file(STATE)["failed"] == {}
        # The bot's own row follows the copy a turn would now find.
        assert case.beats[-1]["runtimes"]["codex"]["installed"] is True
        assert case.beats[-1]["bots"]["fixture"]["problems"] == []


def owner_choices():
    sources = {"claude-code": dict(published="9.0.0", delay_ms=20), "codex": tools(), "pi": tools()}
    with relay(sources) as case:
        case.choices = {"claude-code": True, "codex": False, "pi": False, "other": True}
        run(case.hub)
        claude, codex, pi = (case.row(name) for name in ("claude-code", "codex", "pi"))
        assert claude["wanted"] and claude["source"] == "tools" and claude["version"] == "9.0.0", claude
        assert not codex["wanted"] and not codex["installed"] and codex["authenticated"] == "missing", codex
        # A bot runs on it, so "off" does not remove it.
        assert pi["wanted"] and pi["installed"], pi
        assert not case.row("antigravity")["installed"]
        assert case.file(COPIES)["codex"] == {"version": "", "copies": []}


def company_defaults():
    fresh = dict(published="9.0.0", delay_ms=20)
    sources = {name: fresh for name in ("antigravity", "claude-code", "codex", "pi")}
    for gateway, expected in ((True, {"codex", "pi"}), (False, {"codex"})):
        with relay(sources, runs_gateway=gateway) as case:
            case.assignments = []
            case.config = {"default_runtime": "codex", "gateway_runtime": "pi"}
            run(case.hub)
            installed = {name for name, row in case.beats[-1]["harnesses"].items() if row["installed"]}
            assert installed == expected, installed
    # relays.rs harness_runtimes counts an archived row, so no default is due.
    with relay(sources) as case:
        case.assignments = [{"bot": "old", "state": "archived", "config": {"runtime": "codex"}}]
        case.config = {"default_runtime": "pi"}
        run(case.hub)
        installed = {name for name, row in case.beats[-1]["harnesses"].items() if row["installed"]}
        assert installed == {"codex"}, installed


def late_off():
    # The owner's "off" arrives well after the config that names the default.
    with relay({"codex": dict(published="9.0.0", delay_ms=1)}) as case:
        case.assignments, case.config = [], {"default_runtime": "codex"}
        case.choices = {"codex": False}
        case.before_actions = lambda: time.sleep(0.6)
        run(case.hub)
        states = [(row["installed"], row["state"]) for row in (beat["harnesses"]["codex"] for beat in case.beats)]
        assert states and set(states) == {(False, "idle")}, states
        assert case.file(COPIES)["codex"] == {"version": "", "copies": []}


def failed_config():
    # A refusal still installs what a bot runs on and applies "off". A hub that
    # is down settles nothing: no install, and no removal of a managed copy.
    for status, codex, pi in ((500, "9.0.0", ""), (503, "", "9.0.0")):
        with relay({"codex": dict(published="9.0.0", delay_ms=20), "pi": tools()}) as case:
            case.assignments = [{"bot": "other", "config": {"runtime": "codex"}, "probe": {"installed": False}}]
            case.config_reply = lambda: (status, {})
            case.choices = {"pi": False}
            run(case.hub)
            held = case.file(COPIES)
            assert (held["codex"]["version"], held["pi"]["version"]) == (codex, pi), (status, held)


def kept_config():
    # The hint's read fails. The last good answer still names the default.
    with relay({"codex": dict(published="9.0.0", delay_ms=20)}, mode="stream-events") as case:
        hub, reads = case.hub, []
        case.assignments = []

        def config_reply():
            reads.append(1)
            return (200, {"default_runtime": "codex"}) if len(reads) == 1 else (500, {})

        def stream(path, out):
            hub.connections.append(path)
            if len(hub.connections) == 1:
                out.write(b'event: ready\ndata: {"seq":5}\n\n')
                out.flush()
                # Startup reads config once. A fresh ready event wakes
                # every channel, including config. Separate that catch-up
                # from the later targeted hint.
                wait_until(lambda: len(reads) == 2 and case.beats and case.row("codex")["installed"], "default install and ready catch-up")
                out.write(b'event: runner\nid: 6\ndata: {"kind":"config"}\n\n')
                out.flush()
                wait_until(lambda: len(reads) == 3, "hinted config read")
                time.sleep(0.2)
                case.clear()
                out.write(b'event: runner\nid: 7\ndata: {"kind":"assignments"}\n\n')
                out.flush()
            hub.release.wait(20)

        case.config_reply, hub.stream = config_reply, stream
        run(hub)
        assert len(reads) == 3, reads
        row = case.row("codex")
        assert row["wanted"] and row["installed"], row


def restart_during_update():
    waiting = ("running", f"{PI} updates when no turn is using it")
    slow, quick = (dict(published="9.1.0", delay_ms=ms) for ms in (30000, 400))
    with relay({"pi": tools(**slow)}) as case:
        root = case.hub.root
        cut = {"version": "9.0.0", "copies": [{"version": "", "whole": False}]}
        case.actions = [ask("w1", "update", "pi")]
        with subprocess.Popen([RUNNER, "run"], **case.hub.options) as child:
            try:
                wait_until(lambda: case.said("w1") and (root / COPIES).exists() and
                           case.file(COPIES)["pi"] == cut, "download under way")
                child.send_signal(signal.SIGTERM)
                assert child.wait(timeout=6) == 0
            finally:
                if child.poll() is None:
                    child.kill()
                    child.wait()
        assert case.said("w1") == [waiting] and case.file(COPIES)["pi"] == cut
        first = case.reports[0][3]

        # The request lived in the process. Unless offered again it is gone.
        # An empty state file reads as nothing saved and is written again.
        case.configure({"pi": tools(**quick)})
        case.clear()
        case.actions = []
        (root / STATE).write_text("")
        run(case.hub)
        assert not case.reports and case.file(COPIES)["pi"]["version"] == "9.0.0"
        assert case.file(STATE)["overrides"] == {}

        # Offered again it starts over. An owner's update takes no left copy.
        whole = {"version": "9.1.0", "whole": True}
        (root / COPIES).write_text(json.dumps({"pi": dict(cut, copies=cut["copies"] + [whole])}))
        case.clear()
        case.actions = [ask("w1", "update", "pi")]
        run(case.hub)
        assert case.said("w1") == [waiting, ("done", f"{PI} is at 9.1.0")]
        assert case.reports[1][4] - case.reports[0][4] > 0.25 and case.reports[0][3] != first
        assert case.file(COPIES)["pi"] == {"version": "9.1.0", "copies": []}


def company_fallbacks():
    CODEX, AGY = peers.CODEX, peers.AGY
    path = dict(version="9.0.0")
    here = {"pi": tools(), "codex": path, "antigravity": path}
    off = {"codex": False}
    other = {"bot": "other", "config": {"runtime": "codex"}}
    signed_out = dict(other, probe={"authenticated": "missing"})
    both = dict(fallback_models=[CODEX, AGY])
    cases = [
        ("control", here, both, {}, "codex"),
        ("off but on PATH", here, both, dict(choices=off), "antigravity"),
        ("off but needed", here, both, dict(choices=off, bots=[other]), "antigravity"),
        ("not installed", dict(here, codex={}), both, {}, "antigravity"),
        ("signed out", here, both, dict(bots=[signed_out]), "antigravity"),
        ("none ready", here, both, dict(choices=dict(off, antigravity=False)), None),
        ("plan delivered", here, dict(fallback_models=[dict(CODEX, subscribed=True), AGY]), dict(choices=off), "codex"),
        ("named by the bot", here, dict(both, fallback=CODEX), dict(choices=off), "codex"),
        ("company order", here, both, dict(config=dict(fallback_models=[AGY, CODEX])), "antigravity"),
        ("company turned off", here, both, dict(config=dict(fallback_models=[])), None),
    ]
    for name, sources, extra, setup, target in cases:
        with relay(sources, ["synthetic work"], "resume") as case:
            hub = case.hub
            provider = hub.root / "fake-provider"
            provider.write_text(peers.PEER)
            provider.chmod(0o700)
            ready = []
            (hub.root / "selection-limits").write_text(json.dumps([peers.PI["model"]]))
            case.attempt = dict(peers.PI, **extra)
            case.choices = setup.get("choices")
            case.config = setup.get("config", {})
            case.assignments += setup.get("bots", [])

            def before_attempt(path):
                # The runner waits on this answer, so holding it would hold the
                # reads too. Refuse the start until both were taken in. It is
                # tried again after a second.
                if path.endswith("/started") and not (ready and time.monotonic() - ready[0] > 0.3):
                    if not ready and case.polls and "config" in case.paths and case.beats:
                        ready.append(time.monotonic())
                    return 503, {}
                return None

            case.before_attempt = before_attempt
            run(hub)
            result = hub.completions["a1"]
            journal = [json.loads(line) for line in (hub.root / "selection-events").read_text().splitlines()]
            hosts = [row[1] for row in journal if row[0] == "prompt"]
            assert hosts == ["pi"] + ([target] if target else []), (name, journal)
            assert result.get("fallback") == target, (name, result)
            assert result["outcome"] == ("completed" if target else "failed"), (name, result)


def stamp(seconds):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + seconds))


def peer(case, *limited):
    """Install the selection peer, which journals every prompt it receives."""
    provider = case.hub.root / "fake-provider"
    provider.write_text(peers.PEER)
    provider.chmod(0o700)
    (case.hub.root / "selection-limits").write_text(json.dumps(limited))


def prompted(case):
    journal = (case.hub.root / "selection-events").read_text().splitlines()
    return [row[1] for row in map(json.loads, journal) if row[0] == "prompt"]


def after_reads(case, more=lambda path: True):
    """Refuse a start until the startup reads were taken in and `more` holds."""
    ready = []

    def before_attempt(path):
        if path.endswith("/started"):
            if not ready and case.polls and "config" in case.paths and case.beats:
                ready.append(time.monotonic())
            if not ready or time.monotonic() - ready[0] <= 0.3 or not more(path):
                return 503, {}
        return None

    case.before_attempt = before_attempt


HERE = {"pi": tools(), "codex": dict(version="9.0.0"), "antigravity": dict(version="9.0.0")}


def held_logins():
    # The attempt carries no holds. Only GET config names them.
    PI, CODEX, AGY, KEYED = peers.PI, peers.CODEX, peers.AGY, peers.KEYED
    both = dict(PI, fallback_models=[CODEX, AGY])
    later = dict(runtime="codex", until=stamp(3600))
    cases = [
        ("held", both, [later], "antigravity"),
        ("every login held", both, [later, dict(runtime="antigravity", until=stamp(3600))], None),
        ("reset passed", both, [dict(later, until=stamp(-60))], "codex"),
        ("no reset", both, [dict(runtime="codex", at=int(time.time()))], "codex"),
        ("unreadable reset", both, [dict(later, until="soon"), "noise"], "codex"),
        ("another profile's login", both, [dict(later, profile="work")], "codex"),
        ("a bot's own key", dict(CODEX, fallback_models=[KEYED, AGY]), [dict(later, runtime="pi")], "pi"),
        ("named by the bot", dict(both, fallback=CODEX), [later], "codex"),
        ("plan delivered", dict(PI, fallback_models=[dict(CODEX, subscribed=True), AGY]), [later], "codex"),
    ]
    for name, attempt, holds, target in cases:
        with relay(HERE, ["synthetic work"], "resume") as case:
            peer(case, attempt["model"])
            case.attempt, case.config = attempt, dict(login_holds=holds)
            after_reads(case)
            run(case.hub)
            result = case.hub.completions["a1"]
            assert prompted(case) == [attempt["runtime"]] + ([target] if target else []), (name, prompted(case))
            assert result.get("fallback") == target, (name, result)
            assert result["outcome"] == ("completed" if target else "failed"), (name, result)


def local_limits():
    # No relay or saved holds. Two different bots use the same local login.
    # A successful primary on it restores the company's first choice.
    limited = dict(peers.PI, fallback_models=[peers.CODEX, peers.AGY])
    jobs = [dict(peers.CODEX, fallback_models=[peers.AGY]), limited, peers.OTHER, limited]
    with fixture(["work"] * len(jobs), mode="resume") as hub:
        case = Relay(hub)
        peer(case, peers.PI["model"], peers.CODEX["model"])
        original = case.original

        def handle(path, data, key):
            status, answer = original(path, data, key)
            if path == "jobs/claim" and answer["attempt"]:
                answer["attempt"].update(config=jobs[hub.claims - 1], bot=f"person-{hub.claims}")
            return status, answer

        case.original = handle
        run(hub)
        results = [hub.completions[f"a{i}"] for i in range(1, 5)]
        assert [r.get("fallback") for r in results] == ["antigravity", "antigravity", None, "antigravity"]
        assert [r["outcome"] for r in results] == ["completed"] * 4
        assert prompted(case) == ["codex", "antigravity", "pi", "antigravity",
                                  "codex", "pi", "codex", "antigravity"], prompted(case)


def shared_readiness():
    for negotiated in (False, True):
        with relay(HERE) as case:
            path = case.hub.root / "runner.json"
            config = json.loads(path.read_text())
            config["profiles"] = {name: dict(dir="profiles/" + name, share_operator=name == "shared")
                                  for name in ("shared", "work")}
            path.write_text(json.dumps(config))
            case.assignments = [dict(bot=name, profile=name, config=peers.CODEX,
                                     probe=dict(authenticated="ready", installed=True)) for name in config["profiles"]]
            if negotiated:
                case.config = dict(login_holds=[])
            run(case.hub)
            rows = [b["runtimes"]["codex"]["profiles"] for b in case.beats]
            assert rows and all("shared_login" not in r["work"] for r in rows)
            if negotiated:
                assert rows[-1]["shared"].get("shared_login") is True
            else:
                assert all("shared_login" not in r["shared"] for r in rows)


def held_until_reset():
    # One config read, two turns. The second starts once the reset has passed.
    with relay(HERE, ["before", "after"]) as case:
        peer(case, peers.PI["model"])
        case.attempt = dict(peers.PI, fallback_models=[peers.CODEX, peers.AGY])
        reset = int(time.time()) + 8
        case.config = dict(login_holds=[dict(runtime="codex", until=stamp(reset - time.time() + 0.01))])
        finished = []
        original = case.original

        def handle(path, data, key):
            if path == "attempts/a1/complete":
                finished.append(time.time())
            return original(path, data, key)

        case.original = handle
        after_reads(case, lambda path: path != "attempts/a2/started" or time.time() > reset + 0.2)
        run(case.hub)
        assert finished and finished[0] < reset, "the first turn outlasted the hold"
        assert case.paths.count("config") == 1, case.paths
        chosen = [case.hub.completions[aid].get("fallback") for aid in ("a1", "a2")]
        assert chosen == ["antigravity", "codex"], chosen


def held_through_errors():
    # A failed read keeps the hold, and so does an answer that no longer lists
    # it. A turn that completes on the login ends it.
    with relay(HERE, mode="stream-events") as case:
        hub, reads, seq = case.hub, [], [5]
        peer(case, peers.PI["model"])
        limited = dict(peers.PI, fallback_models=[peers.CODEX, peers.AGY])
        answer = [(200, dict(login_holds=[dict(runtime="codex", until=stamp(3600))]))]

        def config_reply():
            reads.append(1)
            return answer[0]

        def stream(path, out):
            hub.connections.append(path)
            if len(hub.connections) > 1:
                hub.release.wait(20)
                return

            def hint(**data):
                seq[0] += 1
                out.write(f"event: runner\nid: {seq[0]}\ndata: {json.dumps(data)}\n\n".encode())
                out.flush()

            def reread(reply):
                answer[0], before = reply, len(reads)
                hint(kind="config")
                wait_until(lambda: len(reads) > before, "hinted config read")
                time.sleep(0.2)

            def work(config):
                aid = f"a{hub.claims + 1}"
                case.attempt = config
                hub.pending.append("synthetic work")
                hint(kind="work", bots=[f"bot{hub.claims + 1}"])
                wait_until(lambda: aid in hub.completions, f"{aid} did not finish")

            out.write(b'event: ready\ndata: {"seq":5}\n\n')
            out.flush()
            wait_until(lambda: case.polls and reads and case.beats, "startup reads")
            time.sleep(0.5)
            # The held primary is replaced during binding, before /started.
            # Neither that primary nor the held first fallback may launch.
            work(dict(peers.CLAUDE, primary_held=peers.HELD, fallback_models=[peers.CODEX, peers.AGY]))
            reread((500, {}))
            work(limited)
            reread((200, dict(login_holds=[])))
            work(limited)
            reread((200, dict(login_holds="malformed")))
            work(limited)
            count = len(reads)
            work(dict(peers.CODEX))
            work(limited)
            assert len(reads) == count, "a config read came between the last two turns"
            hub.release.wait(20)

        case.config_reply, hub.stream = config_reply, stream
        run(hub)
        results = [hub.completions[f"a{i}"] for i in range(1, 7)]
        assert results[0]["primary_held"]
        assert [row["outcome"] for row in results] == ["completed"] * 6, results
        assert [row.get("fallback") for row in results] == ["antigravity"] * 4 + [None, "codex"], results
        assert prompted(case) == ["antigravity"] + ["pi", "antigravity"] * 3 + ["codex", "pi", "codex"], prompted(case)


def refused_login():
    with relay({"claude-code": tools()}) as case:
        case.assignments = [{"bot": "fixture", "config": {"runtime": "claude"}, "probe": {"rejected": True}}]
        run(case.hub)
        assert case.row("claude-code")["authenticated"] == "failed"
        assert case.beats[-1]["runtimes"]["claude"]["authenticated"] == "rejected"


def pushed_actions():
    # With the stream live the next backup poll is five minutes away.
    sources = {"codex": dict(published="9.0.0", delay_ms=3000), "pi": tools(published="9.1.0")}
    with relay(sources, mode="stream-events") as case:
        hub = case.hub
        case.assignments.append({"bot": "other", "config": {"runtime": "codex"}, "probe": {"installed": False}})
        pushed = []

        def hint(out, seq, kind):
            out.write(f'event: runner\nid: {seq}\ndata: {{"kind":"{kind}"}}\n\n'.encode())
            out.flush()

        def installing():
            with case.lock:
                return any(beat["bots"].get("other", {}).get("problems") == ["Codex is installing"]
                           for beat in case.beats)

        def stream(path, out):
            hub.connections.append(path)
            if len(hub.connections) > 1:
                hub.release.wait(20)
                return
            out.write(b'event: ready\ndata: {"seq":5}\n\n')
            out.flush()
            wait_until(lambda: case.polls and "config" in case.paths and case.beats, "startup reads")
            time.sleep(0.2)
            hint(out, 6, "assignments")
            wait_until(installing, "no installing problem")
            case.actions = [ask("s1", "update", "pi")]
            pushed.append((len(case.polls), time.monotonic()))
            hint(out, 7, "harness_actions")
            wait_until(lambda: ("done", f"{PI} is at 9.1.0") in case.said("s1"), "pushed update")
            pushed.append((len(case.polls), time.monotonic()))
            hint(out, 8, "harness_actions")
            wait_until(lambda: len(case.polls) > pushed[1][0], "second hint")
            hub.release.wait(20)

        hub.stream = stream
        run(hub)
        for count, at in pushed:
            assert case.polls[count] - at < 1.5
        # The same action offered again is not applied again.
        assert [state for state, _ in case.said("s1")] == ["running", "done"], case.reports
        assert case.row("codex")["version"] == "9.0.0" and case.row("pi")["version"] == "9.1.0"


def main():
    assert len(sys.argv) == 2, __doc__
    failed = []
    for case in (disabled, update_waits_for_the_turn, answers_and_pins, one_worker, daily_update,
                 failed_install, owner_choices, company_defaults, late_off, failed_config, kept_config,
                 restart_during_update, company_fallbacks, held_logins,
                 local_limits, shared_readiness, held_until_reset, held_through_errors, refused_login, pushed_actions):
        try:
            case()
        except Exception:
            import traceback
            traceback.print_exc()
            failed.append(case.__name__)
        else:
            print("PASS harness_live", case.__name__, flush=True)
    if failed:
        raise SystemExit("Failed scenarios " + ", ".join(failed))


if __name__ == "__main__":
    main()
