"""Compare actual offers with the pinned source. Never execute reference code."""
import json
from pathlib import Path
import re
import subprocess
import sys
import threading

from integration import fixture, run
from wire_contract import Contract, PIN


def pinned(reference):
    sources = {}

    def source(module):
        if module not in sources:
            result = subprocess.run(["git", "--git-dir", reference, "show",
                                     PIN + ":runner-rs/src/" + module + ".rs"],
                                    capture_output=True, text=True, check=True, timeout=10)
            sources[module] = re.sub(r"//[^\n]*", "", result.stdout)
        return sources[module]

    def resolve(expr):
        if expr.startswith('"'):
            return json.loads(expr)
        module, name = expr.split("::")[1:] if expr.startswith("crate::") else ("lanes", expr)
        return re.search(r"\bconst\s+" + name + r'\s*:\s*&str\s*=\s*"([^"]+)"', source(module))[1]

    lanes = source("lanes")
    body = re.search(r"pub const CAPABILITIES:.*?=\s*&\[(.*?)\];", lanes, re.S)[1]
    base = [resolve(part.strip()) for part in body.split(",") if part.strip()]
    assert len(base) == 35 and len(set(base)) == len(base)
    # These six are appended in lanes::capabilities and runner::heartbeat.
    conditional = [resolve(name) for name in ("crate::screen::CAPABILITY", "crate::browser/mod::CAPABILITY",
                                              "PLAN_USAGE", "COMPUTER_LOGINS", "crate::job_probes::PLAIN",
                                              "BURST_LEASE")]
    return base, conditional


def exercise(reference, contract, case):
    base, (screen, browser, usage, logins, plain, burst) = pinned(reference)
    capable = case == "all"
    login = case in ("mixed", "all")
    with fixture([], "stream-events") as hub:
        path = hub.root / "runner.json"
        cfg = json.loads(path.read_text())
        cfg.update(idle_exit_ms=5000, computer_logins_v1=login, synthetic={
            "plain_probe": capable, "browser": {"chrome": capable}})
        path.write_text(json.dumps(cfg))
        posted = []
        first = threading.Event()
        normal = hub.handle

        def stream(path, out):
            if first.wait(5):
                out.write(b'event: runner\nid: 1\ndata: {"kind":"capacity"}\n\n')
                out.flush()
            hub.release.wait(8)

        def handle(path, data, key):
            if path == "config":
                return 200, {}
            if path.startswith("runner-browser-commands?"):
                return 404, {"code": "not_found"}
            status, response = normal(path, data, key)
            if path == "runners/assignments":
                response[0]["computer_logins_v1"] = login
                if case == "mixed":
                    response.append(dict(bot="legacy", runner_id="test", config={"harness": "pi"}))
            if path == "runners/heartbeat":
                contract.check("heartbeat", "request", data)
                posted.append(data["capabilities"])
                if len(posted) == 1:
                    if capable:
                        response.update(fixture_screen=dict(op="screen", verb="configure", enabled=True,
                                                            available=True, displays_supported=True),
                                        burst_lease=dict(confirmed_at_ms=1, run_seconds=60, draining=False))
                    first.set()
                else:
                    response.update(restart=True)
            return status, response

        hub.stream, hub.handle = stream, handle
        run(hub)
        assert len(posted) == 2
        for index, observed in enumerate(posted):
            expected = base.copy()
            if capable and index:
                expected.append(screen)
            if capable:
                expected.append(browser)
            expected.append(usage)
            if capable:
                expected.extend([logins, plain])
                if index:
                    expected.append(burst)
            missing, extra = set(expected) - set(observed), set(observed) - set(expected)
            print(case, index + 1, "offers", len(observed), "missing", sorted(missing), "extra", sorted(extra),
                  "order", observed == expected, flush=True)
            assert observed == expected
        return posted


if __name__ == "__main__":
    reference = sys.argv[2]
    contract = Contract(reference)
    result = {case: exercise(reference, contract, case) for case in ("default", "mixed", "all")}
    print("PASS observed capability arrays", json.dumps(result, separators=(",", ":")), flush=True)
