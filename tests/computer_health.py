"""What Check health is told of a real computer: RUNNER [TICO_SOURCE].

Docker, ps, Chromium and GitHub are stand-ins in the test's own folder."""
import json
import re

from real_os import GIT_TOKEN, RUNNER_TOKEN, suite

DOCKER = """#!/bin/sh
echo "$*" >> @/docker.log
case "$1" in
  images) echo "sha256:abc custom/app:1"; echo "sha256:def busybox:1" ;;
  ps) echo 0123456789ab ;;
  rm) ;;
  run) if [ -f @/well ]; then exit 0; fi
       echo "docker: Error response from daemon: no room in @/docker" >&2; exit 125 ;;
  stats) printf 'db\\t75.5%%\\t3GiB / 8GiB\\n' ;;
esac
"""
CHROME = """#!/bin/sh
echo start >> @/chrome.log
if [ -f @/well ]; then echo "<html></html>"; exit 0; fi
echo "@/chrome: error while loading shared libraries: libnss3.so: cannot open" >&2
exit 127
"""
PS = """#!/bin/sh
echo " 91.0 2048 02:00:00 @/private name/worker"
echo " 99.0 2048 02:00:00 /usr/bin/claude"
echo "  0.1 2048 02:00:00 /usr/bin/calm"
"""


def program(bench, path, text):
    path = bench.root / path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text.replace("@", str(bench.root)))
    path.chmod(0o755)


def prepare(bench):
    program(bench, "bin/docker", DOCKER)
    program(bench, "bin/ps", PS)
    for inner in ("chrome-linux/chrome", "chrome-mac/Chromium.app/Contents/MacOS/Chromium"):
        program(bench, f"browsers/chromium-1200/{inner}", CHROME)
    bench.loads, usual = [], bench.answer

    def answer(path, body, token):
        if path.startswith("/installation/repositories"):
            assert token == f"token {GIT_TOKEN}", "GitHub got another token"
            return (200, {}) if (bench.root / "well").exists() else (401, dict(message="Bad credentials"))
        if path == "runners/idle-load":
            bench.loads.append(body)
            return 200, {}
        return usual(path, body, token)

    bench.answer = answer


def start(bench, **extra):
    bench.start(PLAYWRIGHT_BROWSERS_PATH=str(bench.root / "browsers"), TICO_FIXTURE_GITHUB=bench.url,
                TICO_FIXTURE_PROBE_MS="1000", TICO_FIXTURE_IDLE_LOAD_MS="500", **extra)


def ready(bench):
    return bench.beats[-1].get("readiness", {}) if bench.beats else {}


NAMES = ("container_exec", "github_auth", "browser_launch")


def checks(this):
    """a container, GitHub and Chromium are reported as failing after two tries, and as well again"""
    with this.bench() as bench:
        prepare(bench)
        start(bench)
        bench.wait(lambda: all(name in ready(bench) for name in NAMES), 90, "all three checks")
        found = ready(bench)
        assert found["engine"]["name"] == "rust" and 0 < len(found["engine"]["build"]) <= 64, found["engine"]
        assert 0 < found["disk"]["free_bytes"] <= found["disk"]["total_bytes"], found["disk"]
        for name in NAMES:
            row = found[name]
            assert row["ok"] is False and isinstance(row["seconds"], float), row
            assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\+00:00", row["checked_at"]), row
            assert str(bench.root) not in row["error"] and GIT_TOKEN not in row["error"], row
        assert found["container_exec"]["error"].startswith("exit 125: docker: Error response"), found["container_exec"]
        assert found["github_auth"]["error"] == "demo: GitHub answered 401 Bad credentials"
        assert "libnss3.so" in found["browser_launch"]["error"]
        words = (bench.root / "docker.log").read_text().splitlines()
        runs = [line for line in words if line.startswith("run ")]
        assert len(runs) >= 2 and all("--network none" in line and line.endswith("sha256:def") for line in runs), runs
        assert [line for line in words if line.startswith("rm ")][0] == "rm -fv 0123456789ab", words
        assert len((bench.root / "chrome.log").read_text().splitlines()) >= 2
        (bench.root / "well").touch()
        bench.wait(lambda: all(ready(bench).get(name, {}).get("ok") is True for name in NAMES), 90, "the recovery")
        bench.stop()
        assert not (bench.state / "browser-probe").exists()


def load(this):
    """an idle computer names what was busy in two samples in a row"""
    with this.bench() as bench:
        prepare(bench)
        start(bench)
        bench.wait(lambda: len(bench.loads) >= 2, 60, "two samples")
        first, second = bench.loads[:2]
        assert first["busy"] == [], first
        assert [row["name"] for row in second["busy"]] == ["process:worker", "container:db"], second
        assert second["busy"][1] == dict(name="container:db", cpu=75.5, mb=3072.0), second
        assert "private" not in json.dumps(bench.loads) and str(bench.root) not in json.dumps(bench.loads)
        bench.stop()


def off(this):
    """one setting turns the three checks off"""
    with this.bench() as bench:
        prepare(bench)
        start(bench, TICO_RUNNER_CONTAINER_PROBE="off")
        # The samples come later than the checks would.
        bench.wait(lambda: len(bench.loads) >= 6, 60, "six samples")
        bench.beat()
        assert not any(name in ready(bench) for name in NAMES), ready(bench)
        assert not (bench.root / "chrome.log").exists()
        bench.stop()


def errors(this):
    """the hub hears what went wrong here, without a token or a folder"""
    with this.bench() as bench:
        prepare(bench)
        usual, refused = bench.answer, []

        def answer(path, body, token):
            if path == "runners/heartbeat" and len(refused) < 2:
                refused.append(body)
                return 403, dict(detail="no")
            if path == "runners/idle-load":
                return 404, {}
            return usual(path, body, token)

        bench.answer = answer
        start(bench)
        wanted = ("status 403", "did not accept a heartbeat")
        bench.wait(lambda: all(any(word in line for line in ready(bench).get("recent_errors", [])) for word in wanted),
                   60, "the reasons")
        lines = ready(bench)["recent_errors"]
        assert all(re.match(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ Tico runner: ", line) and len(line) <= 300 for line in lines), lines
        said = json.dumps(lines)
        assert RUNNER_TOKEN not in said and str(bench.root) not in said, lines
        assert sum("status 403" in line for line in lines) == 1, lines
        bench.wait(lambda: "does not take idle load" in bench.said(), 60, "the refused sample")
        bench.beat()
        assert "idle load" not in json.dumps(ready(bench)["recent_errors"]), "only trouble is kept"
        bench.stop()


this = suite()
this.run(checks, load, off, errors)
