"""Pinned browser command shape and synthetic peer behavior on hosted workers."""
from collections import defaultdict
import json
from pathlib import Path
import subprocess
import sys
import threading
import time

from integration import RUNNER, fixture
from wire_contract import Contract, rejected
from wire_parts.schema import require


POLL = "runner-browser-commands?wait=25"
CANARY = "fixture-never-echo-87364"
FORM = "https://form.invalid"


def command(name, verb, profile="primary", *, expires=30, sites=("form.invalid",), **args):
    return dict(id=name, account="fixture", tool="browser", verb=verb, args=args,
                sites=list(sites), profile=profile, where="central", expires_in=expires)


def run_peer(hub, chrome, idle_ms, refresh=False):
    path = hub.root / "runner.json"
    config = json.loads(path.read_text())
    config.update(synthetic={"browser": {"chrome": chrome}}, idle_exit_ms=idle_ms)
    if refresh:
        config["synthetic"]["account_offers"] = {"refreshes": {}}
    path.write_text(json.dumps(config))
    hub.handle_error = lambda *args: hub.errors.append("browser hub request failed")
    result = subprocess.run([RUNNER, "run"], **hub.options, capture_output=True, timeout=35)
    require(result.returncode == 0 and not hub.errors, "browser peer failed")
    require(CANARY.encode() not in result.stdout + result.stderr, "command value reached output")


def relay(contract):
    batch = [
        command("open", "open", url=FORM),
        command("expired", "close", expires=0.35),
        command("outline", "read"),
        command("wrong_site", "fill", field="password", ref="e1", sites=["other.invalid"]) | {"value": CANARY},
        command("absent", "fill", field="password", ref="e1"),
        command("fill", "fill", field="password", ref="e1") | {"value": CANARY},
        command("submit", "click", ref="e2"),
        command("stale", "type", ref="e1", text=CANARY),
        command("result", "read"),
        command("back", "back"),
        command("form", "read"),
        command("typed", "type", ref="e1", text=CANARY, submit=True),
        command("unexpected", "future_action"),
        command("close", "close"),
        command("closed", "read"),
        command("parallel", "open", "peer", url=FORM),
        command("late", "open", "late", expires=0, url=FORM),
        command("bad", "open", "../outside", url=FORM),
        command("external", "open", "outside", url="https://outside.invalid"),
        command("copy", "copy", "copy") | {"value": CANARY},
    ]
    contract.check("browser_commands", "answer", {"commands": batch})
    for invalid in ({"where": "unknown"}, {"expires_in": 31}, {"expires_in": None}, {"unknown": True}):
        rejected(contract.check, "browser_commands", "answer", {"commands": [batch[0] | invalid]})

    with fixture(["ordinary"]) as hub:
        original = hub.handle
        beats, polls, order = [], [], []
        reports = defaultdict(list)
        peer = threading.Event()
        completed = threading.Event()

        def handle(path, data, key):
            require(CANARY not in json.dumps([path, data, key]), "browser canary reached request")
            if path == "config":
                return 200, {"readiness_browser": True}
            if path == "runners/heartbeat":
                contract.check("heartbeat", "request", data)
                beats.append(data)
            if path == POLL:
                require(not data and not key, "poll carried a request body or key")
                polls.append(time.monotonic())
                if len(polls) == 1:
                    require(completed.wait(8), "poll blocked ordinary work")
                    return 200, {"commands": batch}
                return 200, {"commands": []}
            if path.startswith("runner-browser-commands/"):
                _, name, action = path.split("/")
                require(action == "report" and key == "browser-report-" + name, "report address or key")
                require("signed_in" in data and data["signed_in"] is None, "missing signed_in")
                require(type(data["ok"]) is bool, "result type")
                if data["ok"]:
                    require(set(data) <= {"ok", "url", "title", "text", "signed_in"}, "success fields")
                else:
                    require(set(data) == {"ok", "error", "text", "signed_in"}, "failure fields")
                reports[name].append(data)
                order.append(name)
                if name == "parallel":
                    peer.set()
                if name == "open" and len(reports[name]) == 1:
                    require(peer.wait(2), "other profile blocked on retry")
                    return 503, {"code": "busy"}
                if name == "unexpected":
                    return 422, {"code": "validation"}
                return 200, {}
            reply = original(path, data, key)
            if path.endswith("/complete"):
                completed.set()
            return reply

        hub.handle = handle
        run_peer(hub, True, 4000)
        require(hub.completions and len(polls) >= 2, "ordinary work or polling stopped")
        require(all(b - a >= 4.9 for a, b in zip(polls[1:], polls[2:])), "fast empty poll cooldown")
        require(beats and all("browser_v1" in b["capabilities"] for b in beats), "browser capability")
        require(any(b["readiness"].get("browser") == {"chrome": True, "open": 2, "version": "fixture"}
                    for b in beats), "two active synthetic profiles")
        primary = [row["id"] for row in batch if row["profile"] == "primary"]
        require([name for name in order if name in primary] == ["open", *primary], "profile order")
        require(set(reports) == {row["id"] for row in batch}, "missing report")
        require(reports["open"][0] == reports["open"][1], "unstable report retry")
        errors = {"expired": "browser_timeout", "late": "browser_timeout", "bad": "bad_request",
                  "wrong_site": "not_on_site", "absent": "no_value", "stale": "stale_ref",
                  "closed": "session_lost", "unexpected": "bad_request", "external": "bad_request",
                  "copy": "no_clipboard"}
        for name, attempts in reports.items():
            result = attempts[-1]
            require(len(attempts) == (2 if name == "open" else 1), "report attempt count")
            require(result["ok"] == (name not in errors) and result.get("error") == errors.get(name),
                    "browser outcome " + name)
        require("[e1]" in reports["outline"][0]["text"] and "[e2]" in reports["form"][0]["text"],
                "form outline")
        require("Result" in reports["result"][0]["text"], "result outline")
        for name in ("submit", "typed"):
            require(reports[name][0]["url"] == "https://result.invalid", "missing navigation")


def gates(contract, chrome, readiness, refuse=False):
    with fixture() as hub:
        original = hub.handle
        beats, polls, config = [], [], []
        initial_caps = []
        refused = []

        def handle(path, data, key):
            if path == "runner-subscription-refreshes":
                return 200, {"refreshes": []}
            if path == "runners/assignments":
                return 200, [{"bot": "fixture", "runner_id": "test", "config": {"harness": "codex"},
                              "profile": "work", "current_account": {"email": "fixture@example.invalid"}}]
            if path == "config":
                config.append(path)
                return 200, {"readiness_browser": readiness}
            if path == POLL:
                polls.append(path)
                return 404, {"code": "not_found"}
            if path == "runners/heartbeat":
                contract.check("heartbeat", "request", data)
                beats.append(data)
                caps = data["capabilities"]
                row = data["readiness"]["runtimes"]["codex"]
                require("account" not in row["profiles"]["work"], "profile wire type")
                profile = data["profiles"][0]["runtimes"]["codex"]
                if len(beats) == 1:
                    require("account" not in row and "account" not in profile, "account before opt-in")
                    return 200, {"subscription_accounts": True}
                if refuse and "browser" in data["readiness"] and not refused:
                    require("account" in profile and "plan_usage_v1" in caps, "negotiated report missing")
                    initial_caps.extend(caps)
                    refused.append("plan_usage_v1")
                    return 422, {"detail": f"body.capabilities[{caps.index('plan_usage_v1')}]: extra"}
                if refuse and refused == ["plan_usage_v1"]:
                    require("browser" in data["readiness"] and "plan_usage_v1" not in caps, "plan hold")
                    refused.append("browser")
                    return 422, {"detail": "body.readiness.StructuredReadiness.browser: extra"}
                if refuse and refused == ["plan_usage_v1", "browser"] and "browser_v1" in caps:
                    require(caps == [c for c in initial_caps if c != "plan_usage_v1"], "other capabilities lost")
                    require("browser" not in data["readiness"], "readiness hold")
                    refused.append("browser_v1")
                    return 422, {"detail": f"body.capabilities[{caps.index('browser_v1')}]: extra"}
                if refuse and len(refused) == 3:
                    require("account" in profile and "browser_v1" not in caps, "premature removal")
                    refused.append("account")
                    return 422, {"detail": "body.profiles[0].runtimes.codex.account: extra"}
                if refuse and len(refused) == 4:
                    previous = beats[-2]["readiness"]["runtimes"]["codex"]
                    require(row == previous and "account" not in profile and profile["signed_in"],
                            "profile refusal damaged runtime or sign-in")
            return original(path, data, key)

        hub.handle = handle
        run_peer(hub, chrome, 900, refresh=True)
        require(len(config) == 1 and len(polls) == int(chrome), "availability or 404 cooldown")
        require(beats and ("browser_v1" in beats[0]["capabilities"]) == chrome, "availability gating")
        last = beats[-1]
        if refuse:
            require(len(refused) == 4 and "browser_v1" not in last["capabilities"], "capability hold")
        if readiness and not refuse:
            require(last["readiness"].get("browser") == {"chrome": False, "open": 0, "version": None},
                    "unavailable browser readiness")
        else:
            require("browser" not in last["readiness"], "readiness opt-in")


if __name__ == "__main__":
    reference = Contract(Path(sys.argv[2]).resolve())
    relay(reference)
    gates(reference, False, True)
    gates(reference, True, False)
    gates(reference, True, True, refuse=True)
    print("Synthetic browser peer, profile order, deadlines, report retry and readiness gates passed.")
