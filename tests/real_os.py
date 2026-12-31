"""A hub, a fake provider and stray processes for the tests of the real system.

Every test here runs a runner binary, Blood or Rust, against the operating
system of a hosted machine that is thrown away afterwards: real users, cgroups,
services and filesystems. They change that machine, so they refuse to start
anywhere else. The hub is on loopback, the provider is tests/real_os_pi.py, and
every token and key is made up."""
from collections import defaultdict
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import traceback

RUNNER_TOKEN = "synthetic-runner-token"
MODEL_KEY = "sk-or-synthetic-model-key"
GIT_TOKEN = "synthetic-git-token"
LEASE = 30
LINUX = sys.platform.startswith("linux")
HERE = Path(__file__).resolve().parent

# Leaves its parent, its session and its group, as a careless daemon does. It
# can also refuse a polite stop, and drop the environment that names its turn.
STRAY = r"""
#include <fcntl.h>
#include <signal.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>
int main(int argc, char **argv) {
    if (argc != 4) return 2;
    if (!strcmp(argv[2], "hard")) signal(SIGTERM, SIG_IGN);
    if (strcmp(argv[3], "ready")) {
        remove(argv[1]);
        if (fork()) {
            while (access(argv[1], F_OK)) usleep(10000);
            return 0;
        }
        setsid();
        if (fork()) return 0;
        char *again[] = {argv[0], argv[1], argv[2], "ready", NULL}, *none[] = {NULL};
        if (!strcmp(argv[3], "clear")) { execve(argv[0], again, none); return 1; }
    }
    int null = open("/dev/null", O_RDWR);
    for (int i = 0; i < 3; ++i) dup2(null, i);
    for (int i = 3; i < 256; ++i) close(i);
    FILE *file = fopen(argv[1], "w");
    if (!file) return 1;
    fprintf(file, "%d\n", (int)getpid());
    fclose(file);
    for (;;) sleep(60);
}
"""


# Tico's CI pool runs one job per VM. The boot code in ci-runner/boot.go
# installs these root-owned files and powers the machine off after that job.
CLOUD_KEYS = ("GITHUB_WORKFLOW_REF", "GITHUB_EVENT_NAME", "RUNNER_OS", "GITHUB_REPOSITORY")


def hosted():
    env = os.environ
    github = env.get("RUNNER_ENVIRONMENT") == "github-hosted"
    cloud = (env.get("RUNNER_ENVIRONMENT") == "self-hosted"
             and env.get("GITHUB_WORKFLOW_REF") == "ticoteam/tico/.github/workflows/remote-run.yml@refs/heads/main"
             and env.get("GITHUB_EVENT_NAME") == "workflow_dispatch"
             and env.get("RUNNER_OS") == "Linux" and sys.platform.startswith("linux")
             and env.get("GITHUB_REPOSITORY") == "ticoteam/tico"
             and all(path.is_file() and not path.is_symlink() and path.stat().st_uid == 0
                     for path in map(Path, ("/opt/end-runner.sh", "/opt/no-forks.sh", "/opt/on-reclaim.sh"))))
    if not __debug__ or env.get("GITHUB_ACTIONS") != "true" or not (github or cloud):
        raise RuntimeError("these tests change users, services and filesystems and need a disposable CI machine")


def call(*words, check=True, limit=60, **options):
    done = subprocess.run([str(word) for word in words], capture_output=True, text=True, timeout=limit, **options)
    assert not check or done.returncode == 0, (words, done.returncode, done.stdout[-1500:], done.stderr[-1500:])
    return done


def root_call(*words, **options):
    return call("/usr/bin/sudo", "-n", *words, **options)


def eventually(check, limit=20, what="this"):
    end = time.monotonic() + limit
    while True:
        found = check()
        if found:
            return found
        assert time.monotonic() < end, f"waited {limit} s for {what}"
        time.sleep(.1)


def alive(pid):
    state = subprocess.run(["/bin/ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
    return bool(state) and not state.startswith("Z")


class Quiet(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, address):
        error = sys.exc_info()[1]
        if not isinstance(error, (ConnectionError, TimeoutError)):
            self.bench.errors.append(traceback.format_exc())


class Hub(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = 120

    def log_message(self, *args):
        pass

    def do_GET(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        token = self.headers.get("Authorization", "").removeprefix("Bearer ")
        path = self.path.removeprefix("/api/v2/")
        self.server.bench.hold(path)
        with self.server.bench.guard:
            status, answer = self.server.bench.answer(path, body, token)
        data = json.dumps(answer).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    do_POST = do_PUT = do_DELETE = do_GET


def built_stray():
    """Compiled, because macOS hides the environment of its own programs."""
    path = Path(tempfile.gettempdir()) / f"real-os-stray-{os.getuid()}"
    if not path.exists():
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "stray.c"
            source.write_text(STRAY)
            call("cc", "-o", Path(folder) / "stray", source)
            shutil.copy(Path(folder) / "stray", path)
    return path


class Bench:
    """One runner with its own home and hub."""

    def __init__(self, runner, root, tico=None, registration=None, work=None):
        self.runner, self.root, self.tico = Path(runner).resolve(), root, tico
        self.guard = threading.Lock()
        self.errors, self.turns, self.unknown, self.beats = [], [], set(), []
        self.events, self.completions, self.started = defaultdict(list), {}, []
        self.serial, self.process, self.repositories = 0, None, ["acme/one"]
        self.leases, self.given, self.complaints = {}, defaultdict(int), {}
        # What the hub says of the release that it runs.
        self.desired = None
        for name in ("bin", "do", "pids"):
            (root / name).mkdir()
        (root / "journal").mkdir()
        self.work = work or root / "work"
        # The folder of the bot is made by whoever adds the bot to a computer.
        (self.work / "bot-demo").mkdir(parents=True)
        pi = root / "bin/pi"
        pi.write_text(f"#!{os.path.realpath(sys.executable)} -I\n" + (HERE / "real_os_pi.py").read_text())
        pi.chmod(0o755)
        shutil.copy(built_stray(), root / "bin/stray")
        self.server = Quiet(("127.0.0.1", 0), Hub)
        self.server.bench = self
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": .05}, daemon=True).start()
        folder = registration or root / "registration"
        folder.mkdir(mode=0o700, exist_ok=True)
        self.config, self.state = folder / "runner.json", folder / "state-live-1"
        self.config.write_text(json.dumps(dict(runner_id="live-1", token=RUNNER_TOKEN, url=self.url,
                                               projects_dir=str(self.work), claim_work=True)))
        self.config.chmod(0o600)

    # The hub.

    def setup(self):
        return dict(runtime="pi", harness="pi", model="kimi-k3")

    def hold(self, path):
        """A test may keep one question waiting here while others are answered."""

    def answer(self, path, body, token):
        if token.endswith("-attempt-token"):
            if path.startswith("credential-runtime"):
                return 200, dict(credentials=[dict(id="router", name="Router", env="OPENROUTER_API_KEY", value=MODEL_KEY)])
            return (200, dict(kind="bot", tool_packs=["core"])) if path == "me" else (404, {})
        assert token == RUNNER_TOKEN, path
        if path == "runner-credential-migration":
            return 200, dict(bots=[])
        if path == "runners/assignments":
            return 200, [dict(bot="demo", runner_id="live-1", config=self.setup())]
        if path.startswith("runners/desired?") and self.desired:
            return 200, self.desired
        if path == "runners/eligible":
            return 200, []
        if path == "runners/heartbeat":
            self.beats.append(body)
            return 200, dict(turns_at_once=2)
        if path == "jobs/claim":
            self.lapse()
            if not self.turns:
                return 200, dict(attempt=None)
            turn = self.turns.pop(0)
            self.leases[turn["id"]] = [turn, time.monotonic() + LEASE]
            return 200, dict(attempt=turn)
        if path == "github/token":
            ends = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + 3600))
            return 200, dict(configured=True, token=GIT_TOKEN, expires_at=ends,
                             tokens=[dict(token=GIT_TOKEN, repositories=self.repositories, expires_at=ends)])
        parts = path.split("?")[0].split("/")
        if parts[0] == "attempts" and len(parts) == 3:
            attempt, action = parts[1:]
            if attempt in self.leases:
                self.leases[attempt][1] = time.monotonic() + LEASE
                if action == "complete" and body["outcome"] == "interrupted" and attempt not in self.started:
                    self.again(attempt, f"gave it back ({body.get('text', '')[:300]})")
                    return 200, {}
                if action in ("started", "complete"):
                    del self.leases[attempt]
            if action == "events":
                self.events[attempt] += body["events"]
                return 200, dict(ack_seq=body["events"][-1]["seq"])
            if action == "complete":
                self.completions[self.named(attempt)] = body
                return 200, {}
            if action == "diagnostics":
                # What a command wrote to its error output.
                self.complaints[self.named(attempt)] = body
                return 200, {}
            if action == "renew":
                return 200, dict(lease_seconds=LEASE)
            if action == "started":
                self.started.append(attempt)
            if action in ("started", "inputs"):
                return 200, {}
        self.unknown.add(path)
        return 404, {}

    @staticmethod
    def named(attempt):
        """The turn a test sent, whichever attempt at it this is."""
        return attempt.split(".again")[0]

    def lapse(self):
        """As Tico does, a turn whose computer took it and never started it goes back in the queue."""
        for attempt, (_, ends) in list(self.leases.items()):
            if time.monotonic() > ends:
                self.again(attempt, "never started it")

    def again(self, attempt, why):
        """A new attempt at the turn, or its end once three went the same way."""
        turn, _ = self.leases.pop(attempt)
        name = self.named(attempt)
        self.given[name] += 1
        print(f"       the computer took {attempt} and {why}", flush=True)
        if self.given[name] == 3:
            self.completions[name] = dict(outcome="failed", text=f"The computer {why}, three times.")
            return
        attempt = f"{name}.again{self.given[name]}"
        self.turns.append({**turn, "id": attempt, "token": f"{attempt}-attempt-token"})

    # The runner.

    def environment(self, **extra):
        env = dict(HOME=str(self.root), PATH=f"{self.root}/bin:/usr/bin:/bin", USER="tester", LOGNAME="tester",
                   SHELL="/bin/bash", LANG="C.UTF-8" if LINUX else "en_US.UTF-8",
                   # No test token leaves this computer, not even to be refused.
                   TICO_FIXTURE_GITHUB="http://127.0.0.1:9")
        if self.tico:
            env.update(TICO_ROOT=str(self.tico), TICO_RUNNER_PYTHON="/usr/bin/python3")
        return {**env, **extra}

    def command(self):
        return [str(self.runner), "--config", str(self.config), "run"]

    def start(self, prefix=(), **extra):
        """With a prefix, that command starts the runner and passes this environment on itself."""
        env = self.environment(**extra)
        with self.log.open("a") as log:
            words = [*prefix, "/usr/bin/env", "-i", *(f"{key}={value}" for key, value in env.items())] if prefix else []
            self.process = subprocess.Popen([*map(str, words), *self.command()], cwd=self.root, stdout=log, stderr=log,
                                            env=dict(os.environ) if prefix else env)

    @property
    def log(self):
        return self.root / "run.log"

    def said(self):
        return self.log.read_text() if self.log.exists() else ""

    def stop(self, limit=60):
        self.process.send_signal(signal.SIGTERM)
        code = self.process.wait(limit)
        self.process = None
        assert code == 0, f"the runner stopped with {code}"

    def script(self, name, text):
        path = self.root / "do" / name
        path.write_text(text.replace("@", str(self.root)))
        path.chmod(0o755)

    def send(self, name, leave=False):
        self.serial += 1
        attempt = f"t{self.serial}-{name}"
        with self.guard:
            self.turns.append(dict(id=attempt, bot="demo", token=f"{attempt}-attempt-token", lease_seconds=LEASE,
                                   credential_vault=True, config=self.setup(),
                                   message=dict(body=f"Please do this. [[do:{name}{';exit' if leave else ''}]]",
                                                conversation_id="room-1")))
        return attempt

    def ended(self, attempt, limit=120):
        self.wait(lambda: attempt in self.completions, limit, f"the end of {attempt}")
        return self.completions[attempt]

    def ran(self, name, leave=False, limit=120):
        """One turn, and what its script left in the journal."""
        path = self.root / "journal" / name
        before = len(path.read_text().splitlines()) if path.exists() else 0
        done = self.ended(self.send(name, leave), limit)
        assert done["outcome"] == "completed", done
        rows = path.read_text().splitlines()
        assert len(rows) == before + 1, rows
        return json.loads(rows[-1])

    def wait(self, check, limit, what):
        end = time.monotonic() + limit
        while not check():
            assert not self.process or self.process.poll() is None, f"the runner ended with {self.process.returncode}"
            assert time.monotonic() < end, f"waited {limit} s for {what}"
            time.sleep(.05)

    def pid(self, name, limit=60):
        path = self.root / "pids" / name
        eventually(lambda: path.exists() and path.read_text().strip(), limit, f"the process {name}")
        return int(path.read_text())

    def beat(self, limit=60):
        """The next heartbeat from now on."""
        count = len(self.beats)
        self.wait(lambda: len(self.beats) > count, limit, "a heartbeat")
        return self.beats[-1]

    def explain(self):
        print("      hub errors", self.errors[-3:], "unknown", sorted(self.unknown), "started", self.started)
        for name, done in list(self.completions.items())[-3:]:
            print("      completed", name, json.dumps(done)[:600], json.dumps(self.complaints.get(name))[:1500])
        for path in sorted((self.root / "journal").glob("*")):
            print("      journal", path.name, path.read_text()[-1500:])
        print("      log", self.said()[-3500:].replace("\n", "\n        "), flush=True)

    def close(self):
        if self.process and self.process.poll() is None:
            self.process.kill()
            self.process.wait()
        for path in (self.root / "pids").glob("*"):
            text = path.read_text().strip()
            if text and alive(int(text)):
                subprocess.run(["/usr/bin/sudo", "-n", "/bin/kill", "-9", text], capture_output=True)
        self.server.shutdown()
        self.server.server_close()


class Suite:
    """Runs named checks and tells a runner's difference from a failure."""

    def __init__(self, runner, tico):
        self.runner, self.tico, self.failed, self.differences = Path(runner).resolve(), tico, [], []

    @property
    def rust(self):
        return self.tico is not None

    def expect(self, holds, what):
        """A rule the Blood runner must keep. Where the Rust one does not, that is a finding, not a red run."""
        if not holds and self.rust:
            self.differences.append(what)
            print(f"      DIFFERENCE Rust: {what}", flush=True)
        else:
            assert holds, what

    @contextmanager
    def bench(self, **options):
        folder = Path(tempfile.mkdtemp(prefix="real-os-", dir="/tmp")).resolve()
        folder.chmod(0o755)
        bench = Bench(self.runner, folder, self.tico, **options)
        try:
            yield bench
            assert not bench.errors, bench.errors[:2]
        except Exception:
            bench.explain()
            raise
        finally:
            bench.close()
            subprocess.run(["/usr/bin/sudo", "-n", "rm", "-rf", str(folder)])

    def run(self, *checks):
        for check in checks:
            began = time.monotonic()
            try:
                note = check(self)
                print(f"   ok   {check.__name__:18} {time.monotonic() - began:5.1f} s  {note or check.__doc__}", flush=True)
            except Exception as error:
                self.failed.append(check.__name__)
                print(f"   FAIL {check.__name__:18} {time.monotonic() - began:5.1f} s  {type(error).__name__}: "
                      f"{str(error)[:2500]}", flush=True)
        if self.failed:
            raise SystemExit("failed: " + ", ".join(self.failed))
        print(f"all {len(checks)} checks passed" + (f"; {len(self.differences)} differences" if self.differences else ""))


def suite():
    """RUNNER [TICO_SOURCE]: the second word says that this is the Rust runner."""
    hosted()
    return Suite(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else None)
