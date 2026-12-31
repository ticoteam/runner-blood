"""Real mode against private loopback hubs: enrollment, TLS, the run loop, upgrades,
self-update and service files. Every home, hub, token and release here is synthetic."""
from contextlib import contextmanager
import fcntl
import gzip
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import platform
import plistlib
import shutil
import signal
import sqlite3
import ssl
import stat
import subprocess
import sys
import tempfile
import threading
import time

RUNNER = Path(sys.argv[1]).resolve()
PLATFORM = "darwin" if sys.platform == "darwin" else "linux"
TOKEN = "synthetic-live-token"
VERSION = "9.9.9"


class API(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_CONNECT(self):
        # A corporate proxy handshake ends here. No forwarding or dial.
        with self.server.guard:
            self.server.seen.append((time.monotonic(), "CONNECT", self.path, dict(self.headers)))
        self.send_response(403)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        hub = self.server
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        assert self.path.startswith("/api/v2/"), self.path
        path = self.path[8:]
        if path == "runner-credential-migration":
            assert self.command == "GET" and not body
        with hub.guard:
            hub.seen.append((time.monotonic(), path, body, dict(self.headers)))
        status, answer = hub.answer(path, body)
        data = json.dumps(answer).encode()
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass

    do_POST = do_GET


class Hub(ThreadingHTTPServer):
    def __init__(self, tls):
        super().__init__(("127.0.0.1", 0), API)
        self.guard = threading.Lock()
        self.seen = []
        self.errors = []
        self.down = False
        self.replies = []
        if tls:
            self.socket = tls.wrap_socket(self.socket, server_side=True, do_handshake_on_connect=False)
        self.url = f"{'https' if tls else 'http'}://127.0.0.1:{self.server_port}"

    def handle_error(self, request, client_address):
        error = sys.exc_info()[1]
        if not isinstance(error, (ssl.SSLError, ConnectionResetError, BrokenPipeError)):
            self.errors.append(repr(error))

    def answer(self, path, body):
        if self.down:
            return 503, {"error": {"detail": "synthetic outage"}}
        if path == "runners/enroll":
            if self.replies:
                return self.replies.pop(0)
            return 200, {"runner_id": "live-1", "token": TOKEN, "operator": "Fixture Person", "later": {"kept": True}}
        if path == "runners/assignments":
            return 200, []
        if path == "runners/eligible":
            return 200, [{"team": "dev", "bot": "other", "generation": 5}]
        if path in ("runners/adopt", "runners/heartbeat"):
            return 200, {}
        if path == "jobs/claim":
            return 200, {"attempt": None}
        return 404, {"error": {"title": "Not found"}}

    def requests(self, path):
        with self.guard:
            return [row for row in self.seen if row[1] == path]


@contextmanager
def serving(tls=None):
    hub = Hub(tls)
    thread = threading.Thread(target=hub.serve_forever, kwargs={"poll_interval": 0.05})
    thread.start()
    try:
        yield hub
        assert not hub.errors, hub.errors
    finally:
        hub.shutdown()
        thread.join()
        hub.server_close()


@contextmanager
def home():
    with tempfile.TemporaryDirectory(prefix="runner-live-") as scratch:
        root = Path(scratch).resolve()
        (root / "work").mkdir()
        (root / "code.json").write_text(json.dumps({"code": "one-time"}))
        yield root


def environment(root, **extra):
    return {"HOME": str(root), "PATH": "/usr/bin:/bin", "USER": "tester", "LOGNAME": "tester", **extra}


def call(root, *args, expected=0, **extra):
    done = subprocess.run([RUNNER, *map(str, args)], cwd=root, env=environment(root, **extra),
                          capture_output=True, text=True, timeout=60)
    assert done.returncode == expected, (args, done.returncode, done.stdout, done.stderr)
    assert TOKEN not in done.stdout + done.stderr
    return done


def enroll(root, url, *more, expected=0, **extra):
    return call(root, "enroll", "--url", url, "--code-file", root / "code.json", "--label", "Test computer",
                "--projects", root / "work", *more, expected=expected, **extra)


def register(root, hub, **more):
    folder = root / "registration"
    folder.mkdir(mode=0o700)
    path = folder / "runner.json"
    path.write_text(json.dumps({"runner_id": "live-1", "token": TOKEN, "url": hub.url,
                                "projects_dir": str(root / "work"), **more}))
    path.chmod(0o600)
    return path


def mode(path):
    return stat.S_IMODE(path.lstat().st_mode)


def certificate(root, label):
    cert, key = root / (label + ".pem"), root / (label + ".key")
    subprocess.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1",
                    "-pkeyopt", "ec_param_enc:named_curve",
                    "-nodes", "-days", "1", "-subj", "/CN=synthetic.invalid",
                    "-addext", "basicConstraints=critical,CA:TRUE",
                    "-addext", "subjectAltName=IP:127.0.0.1",
                    "-keyout", key, "-out", cert],
                   env={"HOME": str(root), "PATH": "/usr/bin:/bin"}, cwd=root, check=True, capture_output=True, timeout=10)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert, key)
    return context, cert


def check_https_enrollment():
    with home() as root:
        context, trusted = certificate(root, "trusted")
        _, stranger = certificate(root, "stranger")
        with serving(context) as hub:
            path = root / ".config/tico/runner.json"
            incomplete = root / "incomplete.pem"
            incomplete.write_text("-----BEGIN CERTIFICATE-----\n")
            enroll(root, hub.url, expected=1)
            assert not hub.seen and not path.exists()
            for bundle in (stranger, root / "missing.pem", root / "code.json", incomplete):
                enroll(root, hub.url, expected=1, TICO_CA_BUNDLE=str(bundle))
                assert not hub.seen and not path.exists()
            done = enroll(root, hub.url + "/", "--environment", "staging", TICO_CA_BUNDLE=str(trusted))
            assert json.loads(done.stdout) == {"runner_id": "live-1", "config": str(path), "operator": "Fixture Person"}
            (_, _, body, headers), = hub.requests("runners/enroll")
            assert "Authorization" not in headers and headers["Idempotency-Key"]
            assert body["code"] == "one-time" and body["label"] == "Test computer" and body["platform"] == PLATFORM
            saved = json.loads(path.read_text())
            assert saved["token"] == TOKEN and saved["url"] == hub.url and saved["later"] == {"kept": True}
            assert saved["projects_dir"] == str(root / "work") and saved["environment"] == "staging"
            assert saved.get("device_id") == body.get("device_id")
            assert mode(path) == 0o600 and mode(path.parent) == 0o700
            again = enroll(root, hub.url, expected=2, TICO_CA_BUNDLE=str(trusted))
            assert "already configured" in again.stderr and len(hub.requests("runners/enroll")) == 1
            report = json.loads(call(root, "status", TICO_CA_BUNDLE=str(trusted)).stdout)
            assert report["runner_id"] == "live-1" and report["eligible"][0]["bot"] == "other"
            assert hub.requests("runners/eligible")[0][3]["Authorization"] == "Bearer " + TOKEN
            asked = len(hub.seen)
            call(root, "status", expected=1, TICO_CA_BUNDLE=str(stranger))
            assert len(hub.seen) == asked


def check_https_proxy():
    # A trusted TLS proxy can see the hub authority. It cannot see the
    # registration bearer. An untrusted TLS proxy must see neither.
    with home() as root:
        context, trusted = certificate(root, "proxy")
        _, stranger = certificate(root, "stranger")
        with serving(context) as proxy, serving(context) as hub:
            config = register(root, hub)
            env = dict(https_proxy=proxy.url, no_proxy="")
            call(root, "--config", config, "status", expected=1, TICO_CA_BUNDLE=str(stranger), **env)
            assert not proxy.seen and not hub.seen
            call(root, "--config", config, "status", expected=1, TICO_CA_BUNDLE=str(trusted), **env)
            connects = proxy.requests("CONNECT")
            assert connects and not hub.seen
            for _, _, authority, headers in connects:
                assert authority == f"127.0.0.1:{hub.server_port}", authority
                assert TOKEN not in repr(headers) and "Authorization" not in headers


def check_enrollment_answers():
    with home() as root, serving() as hub:
        plain = hub.answer

        def older(path, body):
            if "device_id" in body:
                return 422, {"error": {"detail": "body.device_id: Extra inputs are not permitted"}}
            return plain(path, body)

        hub.answer = older
        enroll(root, hub.url, "--config", root / "older.json")
        rows = hub.requests("runners/enroll")
        named = PLATFORM == "darwin" or Path("/etc/machine-id").exists() and not Path("/.dockerenv").exists()
        assert len(rows) == (2 if named else 1) and "device_id" not in rows[-1][2]
        assert ("device_id" in rows[0][2]) == named and all(row[2]["code"] == "one-time" for row in rows)
        assert len({row[3]["Idempotency-Key"] for row in rows}) == len(rows)
        hub.answer = plain

        hub.seen.clear()
        hub.replies = [(503, {}), (200, {"runner_id": "live-2", "token": TOKEN})]
        done = enroll(root, hub.url, "--config=" + str(root / "deep/er/retry.json"))
        assert json.loads(done.stdout)["operator"] is None and mode(root / "deep/er") == 0o700
        rows = hub.requests("runners/enroll")
        assert len(rows) == 2 and len({row[3]["Idempotency-Key"] for row in rows}) == 1

        refused = root / "refused.json"
        hub.replies = [(409, {"error": {"detail": "This code was already used"}})]
        assert "This code was already used" in enroll(root, hub.url, "--config", refused, expected=1).stderr
        hub.replies = [(200, ["not a registration"])]
        assert "invalid enrollment" in enroll(root, hub.url, "--config", refused, expected=1).stderr
        hub.seen.clear()
        assert "requires HTTPS" in enroll(root, "http://hub.example.invalid", "--config", refused, expected=1).stderr
        assert "origin URL" in enroll(root, "https://user@hub.example.invalid", "--config", refused, expected=1).stderr
        assert "--label" in call(root, "enroll", "--url", hub.url, "--code-file", "code.json", "--projects", ".",
                                 "--config", refused, expected=2).stderr
        (root / "code.json").write_text("{}")
        assert "has no code" in enroll(root, hub.url, "--config", refused, expected=1).stderr
        (root / "code.json").write_text("{")
        assert "is not JSON" in enroll(root, hub.url, "--config", refused, expected=1).stderr
        assert not hub.seen and not refused.exists()


def check_commands():
    with home() as root, serving() as hub:
        path = register(root, hub, unknown=[1])
        done = call(root, "--config", path, "adopt", "--team=dev")
        assert "Assigned other" in done.stdout
        assert hub.requests("runners/adopt")[0][2] == {"bot": "other", "expected_generation": 5}
        report = json.loads(call(root, "doctor", TICO_RUNNER_CONFIG=str(path)).stdout)
        assert report["runner_id"] == "live-1" and report["credentials_directory"] == str(root / "work/secrets")
        assert "Synthetic" not in report["note"]
        initial = path.read_bytes()
        plain = hub.answer
        for result, payload, code in [(200, {"bots": []}, 0), (200, {"bots": ["private-name"]}, 1),
                                      (403, {"detail": "private-name"}, 1), (200, {}, 1), (200, {"bots": None}, 1)]:
            hub.seen.clear()
            hub.answer = lambda route, body: (result, payload)
            check = call(root, "--config", path, "doctor", "--check-migration", expected=code)
            assert [row[1] for row in hub.seen] == ["runner-credential-migration"]
            assert path.read_bytes() == initial and "private-name" not in check.stdout + check.stderr
            if not code:
                assert json.loads(check.stdout) == {"credential_migration": "clear"}
            elif payload.get("bots"):
                assert "pending" in check.stderr
        hub.answer = lambda path, body: (403, {"error": {"detail": "This machine was removed"}})
        assert "This machine was removed" in call(root, "--config", path, "status", expected=1).stderr
        hub.answer = plain

        # A renewed token file applies without editing the registration.
        secret = root / "token"
        data = json.loads(path.read_text())
        path.write_text(json.dumps({**data, "token": f"tico-file:{secret}"}))
        for token in ("first-token", "second-token"):
            secret.write_text(token + "\n")
            call(root, "--config", path, "status")
            assert hub.requests("runners/eligible")[-1][3]["Authorization"] == "Bearer " + token

        # The mark wins over any registration, real or not.
        marked = root / "marked"
        marked.mkdir()
        (marked / ".synthetic").touch()
        asked = len(hub.seen)
        for args in (["--config", str(path), "status"], ["enroll"], ["run"]):
            done = subprocess.run([RUNNER, *args], cwd=marked, env=environment(root, TICO_RUNNER_CONFIG=str(path)),
                                  capture_output=True, timeout=20)
            assert done.returncode == 2, args
        assert len(hub.seen) == asked and [entry.name for entry in marked.iterdir()] == [".synthetic"]


def old_store(path):
    db = sqlite3.connect(path)
    db.executescript("""
        CREATE TABLE attempts (id TEXT PRIMARY KEY, payload TEXT NOT NULL, phase TEXT NOT NULL, completion TEXT);
        CREATE TABLE attempt_stderr (attempt_id TEXT PRIMARY KEY, tail TEXT NOT NULL);
        CREATE TABLE operator_notes (body TEXT);
        INSERT INTO attempts VALUES('old','{}','synced',NULL);
        INSERT INTO operator_notes VALUES('mine');
    """)
    db.close()


def check_run_migrations():
    with home() as root, serving() as hub:
        path = register(root, hub, capacity=4, synthetic={"supervised": True})
        state = path.parent / "state-live-1"
        previous = path.parent / "state-older"
        secrets, mail = root / "work/secrets", root / "work/runtime/mail"
        for folder in (state, previous, secrets, mail / "venv"):
            folder.mkdir(parents=True)
        old_store(state / "runner.sqlite")
        target = root / "operator-target.json"
        target.write_text("target")
        (secrets / "google-oauth.json").symlink_to(target)
        (secrets / "google-sa.json").write_text("operator key")
        (secrets / "unrelated.json").write_text("unrelated")
        for gone in (state / ".mail-key-carried", previous / "google-sa.json.new", mail / "mail.db", mail / "venv/tool"):
            gone.write_text("retired")
        # A runner that was killed in a turn leaves the file with its token.
        lease, note = state / ".turn-aB3dE6", state / ".turn-notes.txt"
        lease.write_text("left-over-token")
        note.write_text("mine")
        named = {"GOOGLE_SA_KEY": str(secrets / "google-sa.json"), "TICO_IDLE_EXIT_SECS": "2"}

        with open(state / "runner.lock", "w") as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            done = call(root, "--config", path, "run", expected=1, **named)
            assert "already holds this registration" in done.stderr and mail.exists() and not hub.seen
            assert lease.exists(), "the lease of a running runner was removed"

        done = call(root, "--config", path, "run", **named)
        assert done.stderr.count("removed") >= 5 and "without taking work" in done.stderr
        assert not lease.exists() and note.read_text() == "mine"
        assert not mail.exists() and not (secrets / "google-oauth.json").is_symlink()
        assert not (state / ".mail-key-carried").exists() and not (previous / "google-sa.json.new").exists()
        assert target.read_text() == "target" and (secrets / "google-sa.json").read_text() == "operator key"
        assert (secrets / "unrelated.json").read_text() == "unrelated"
        beat = hub.requests("runners/heartbeat")[0]
        assert beat[2]["platform"] == PLATFORM and beat[3]["Authorization"] == "Bearer " + TOKEN
        # These run only fixture workloads, so a real hub must never send them work.
        offers = set(beat[2]["capabilities"])
        assert offers and not offers & {"compute_jobs_v1", "compute_jobs_v2", "inbox_rewrites_v1", "inbox_rewrites_v2"}
        assert not hub.requests("jobs/claim")
        db = sqlite3.connect(state / "runner.sqlite")
        assert db.execute("SELECT ack FROM attempts WHERE id='old'").fetchone() == (0,)
        assert db.execute("SELECT body FROM operator_notes").fetchone() == ("mine",)
        columns = {row[1] for row in db.execute("PRAGMA table_info(attempt_stderr)")}
        assert {"revision", "uploaded", "updated"} <= columns
        db.close()
        saved = json.loads(path.read_text())
        assert saved["capacity"] == "auto" and saved["capacity_auto"] is True and saved["synthetic"] == {"supervised": True}
        assert mode(state) == 0o700 and mode(path) == 0o600
        path.write_text(json.dumps({**saved, "claim_work": True}))
        done = call(root, "--config", path, "run", **named)
        assert "removed" not in done.stderr and hub.requests("jobs/claim")


def wait_for(process, check, seconds, what):
    until = time.monotonic() + seconds
    while not check():
        assert process.poll() is None, (what, process.returncode)
        assert time.monotonic() < until, what
        time.sleep(0.05)


@contextmanager
def running(root, path, program=RUNNER, **extra):
    with open(root / "run.log", "w") as log:
        process = subprocess.Popen([program, "--config", path, "run"], cwd=root, env=environment(root, **extra),
                                   stdout=log, stderr=log)
        try:
            yield process
        finally:
            if process.poll() is None:
                process.kill()
            process.wait()


def check_private_registration():
    """Use a disposable Tico Cloud VM and a new registration with separate bot users."""
    assert os.geteuid() == 0 and PLATFORM == "linux"
    assert os.environ.get("RUNNER_ENVIRONMENT") == "self-hosted"
    assert os.environ.get("GITHUB_WORKFLOW_REF") == "ticoteam/tico/.github/workflows/remote-run.yml@refs/heads/main"
    with home() as root, serving() as hub:
        root.chmod(0o711)
        binary = root / "runner"
        shutil.copyfile(RUNNER, binary)
        binary.chmod(0o755)
        path = register(root, hub)
        secrets = root / "work/secrets"
        nested = secrets / "profiles"
        nested.mkdir(parents=True)
        value = nested / "example.env"
        value.write_text("EXAMPLE=fixture\n")
        value.chmod(0o644)
        regular = root / "untouched"
        regular.write_text("outside")
        regular.chmod(0o644)
        (secrets / "link").symlink_to(regular)
        settings = dict(TICO_RUNNER_BOT_UIDS="20000-20999")
        with running(root, path, program=binary, **settings) as proc:
            wait_for(proc, lambda: hub.requests("runners/heartbeat"), 40, "separate users")
            assert mode(secrets) == mode(nested) == 0o700 and mode(value) == 0o600
            assert mode(regular) == 0o644 and (secrets / "link").is_symlink()
            # A second command can check the same registration without taking
            # its lock, altering the caller's folder or stopping the runner.
            report = subprocess.run([binary, "--config", path, "doctor"], cwd=root,
                                    env=environment(root, **settings), capture_output=True, text=True, timeout=45)
            assert report.returncode == 0, report.stderr
            assert json.loads(report.stdout)["runner_id"] == "live-1"
            assert mode(root) == 0o711 and mode(regular) == 0o644
            assert not (root / "users").exists() and proc.poll() is None
    print("PASS separate bot users, private files and concurrent doctor")


def check_doctor_logins():
    with home() as root, serving() as hub:
        path = register(root, hub)
        tool = root / "claude"
        tool.write_text("""#!/bin/sh
case "$1" in
    --version) echo '2.1.212 (Claude Code)' ;;
    auth) test "$2" = status || exit 2
          if test -f "$HOME/signed"; then
              echo '{"loggedIn":true,"authMethod":"claude.ai"}'
          else
              echo '{"loggedIn":false}'
              exit 1
          fi ;;
    *) touch "$HOME/unexpected"; exit 2 ;;
esac
""")
        tool.chmod(0o700)
        for state in ("missing", "ready", "missing"):
            signed = root / "signed"
            if state == "ready":
                signed.touch()
            else:
                signed.unlink(missing_ok=True)
            result = call(root, "--config", path, "doctor", PATH=f"{root}:/usr/bin:/bin")
            runtime = json.loads(result.stdout)["readiness"]["runtimes"]["claude"]
            assert runtime["installed"] and runtime["authenticated"] == state, runtime
            assert not (root / "unexpected").exists()
            assert not list(path.parent.glob(".doctor-*"))
        assert not hub.requests("jobs/claim") and not hub.requests("runners/heartbeat")


def check_local_status():
    """The status script reads these files from a separate process."""
    with home() as root, serving() as hub:
        path = register(root, hub)
        state = path.parent / "state-live-1"
        install = root / "install"
        install.mkdir()
        def git(*args):
            return subprocess.run(["/usr/bin/git", *args], cwd=install, env=environment(root),
                                  check=True, text=True, capture_output=True, timeout=10).stdout.strip()
        git("init", "-q")
        git("-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "--allow-empty", "-qm", "start")
        started = int(time.time())
        with running(root, path, TICO_ROOT=str(install)) as proc:
            wait_for(proc, lambda: (state / "runtimes.json").exists(), 30, "local status")
            marker = state / "heartbeat"
            assert marker.stat().st_mtime >= started and hub.requests("runners/heartbeat")
            row = json.loads((state / "runner-revision").read_text())
            assert row["revision"] == git("rev-parse", "HEAD") and row["version"] and row["started"] >= started
            runtimes = (state / "runtimes.json").read_text()
            assert isinstance(json.loads(runtimes), dict) and TOKEN not in runtimes
            for name in ("runner-revision", "runtimes.json", "heartbeat"):
                assert mode(state / name) == 0o600
        (install / ".git").rename(root / "saved")
        hub.seen.clear()
        with running(root, path, TICO_ROOT=str(install)) as proc:
            wait_for(proc, lambda: hub.requests("runners/heartbeat"), 30, "standalone run")
            assert not (state / "runner-revision").exists()


def check_outage():
    with home() as root, serving() as hub:
        path = register(root, hub, claim_work=True)
        with running(root, path) as process:
            wait_for(process, lambda: hub.requests("jobs/claim"), 20, "first claim")
            hub.seen.clear()
            hub.down = True
            wait_for(process, lambda: len(hub.requests("runners/assignments")) >= 4, 60, "outage heartbeats")
            hub.down = False
            beats = [row[0] for row in hub.requests("runners/assignments")]
            gaps = [after - before for before, after in zip(beats[:3], beats[1:4])]
            assert gaps[0] >= 0.45 and gaps[1] >= 0.95 and gaps[2] >= 1.95 and gaps[2] > gaps[0], gaps
            assert not [row for row in hub.requests("jobs/claim") if beats[0] + 0.5 < row[0] < beats[3]]
            # The event stream backs off on its own schedule.
            assert len([row for row in hub.seen if row[1].startswith("runners/me/events?")]) < 12
            wait_for(process, lambda: [row for row in hub.requests("jobs/claim") if row[0] > beats[3]], 40, "later claim")
            process.send_signal(signal.SIGTERM)
            assert process.wait(20) == 0
        log = (root / "run.log").read_text()
        assert log.count("did not accept a heartbeat") == 1 and log.count("the hub answers again") == 1


class Releases(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        data = self.server.files.get(self.path)
        self.server.tokens += "Authorization" in self.headers
        self.send_response(404 if data is None else 200)
        self.send_header("Content-Length", str(len(data or b"")))
        self.end_headers()
        self.wfile.write(data or b"")


@contextmanager
def releases(files):
    server = ThreadingHTTPServer(("127.0.0.1", 0), Releases)
    server.files, server.tokens = files, 0
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05})
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/fixtures"
        assert not server.tokens
    finally:
        server.shutdown()
        thread.join()
        server.server_close()


def program(version):
    return f"#!/bin/sh\necho 'tico-runner {version} (fixture)'\n".encode()


def check_update():
    system = "macos" if PLATFORM == "darwin" else "linux"
    machine = "arm64" if platform.machine() in ("arm64", "aarch64") else "x86_64"
    asset = f"tico-runner-{system}-{machine}.gz"
    files = {}

    def publish(version, body, checksum=None):
        packed = gzip.compress(body)
        base = f"/fixtures/download/v{version}"
        listed = checksum or hashlib.sha256(packed).hexdigest()
        files[f"{base}/{asset}"] = packed
        files[f"{base}/tico-runner-SHA256SUMS"] = f"{'0' * 64}  another.gz\n{listed}  {asset}\n".encode()

    publish(VERSION, program(VERSION))
    publish("9.9.8", program("9.9.8"), "1" * 64)
    publish("9.9.7", program("1.0.0"))
    files["/fixtures/download/v9.9.6/tico-runner-SHA256SUMS"] = b"nothing here\n"
    with home() as root, serving() as hub, releases(files) as source:
        path = register(root, hub)
        folder = root / "bin"
        folder.mkdir()
        installed = folder / "tico-runner"
        installed.write_bytes(program("1.0.0"))
        installed.chmod(0o755)
        update = ["--config", path, "update", "--install", installed]
        for target in ("main", "../9", "9.9.9/x"):
            call(root, *update, "--target", target, "--releases", source, expected=2)
        call(root, *update, "--target", VERSION, "--releases", "http://releases.example.invalid", expected=2)
        for target, reason in (("9.9.8", "does not match its checksum"), ("9.9.7", "does not start as version"),
                               ("9.9.6", "is not in this release"), ("9.9.5", "HTTP 404")):
            assert reason in call(root, *update, "--target", target, "--releases", source, "--apply", expected=1).stderr
            assert [entry.name for entry in folder.iterdir()] == ["tico-runner"]
        assert installed.read_bytes() == program("1.0.0")
        done = json.loads(call(root, *update, "--target", VERSION, TICO_RUNNER_RELEASES=source).stdout)
        assert done == {"target": VERSION, "install": str(installed), "verified": True, "applied": False}
        assert installed.read_bytes() == program("1.0.0") and len(list(folder.iterdir())) == 1
        apply = [*update, "--target", VERSION, "--releases", source, "--apply"]
        assert "pinned" in call(root, *apply, expected=1, TICO_RUNNER_PINNED="1").stderr
        assert "turned off" in call(root, *apply, expected=1, TICO_RUNNER_SELF_UPDATE="0").stderr

        # A supervised runner sees the handoff, finishes and exits for its manager.
        state = path.parent / "state-live-1"
        with running(root, path, TICO_SUPERVISED="1") as process:
            wait_for(process, lambda: hub.requests("runners/heartbeat"), 20, "first heartbeat")
            assert "already holds" in call(root, "--config", path, "run", expected=1).stderr
            assert json.loads(call(root, *apply).stdout)["applied"] is True
            assert process.wait(30) == 0
        # The new version is only on trial, and tests/full_update_trial.py runs one.
        status = json.loads((state / "update-status.json").read_text())
        assert status["state"] == "updating" and status["target"] == VERSION
        assert not (state / "update-handoff.json").exists()
        staged, = (entry for entry in folder.iterdir() if entry != installed)
        assert installed.read_bytes() == program("1.0.0") and staged.read_bytes() == program(VERSION) and mode(staged) == 0o755
        call(root, *update, "--rollback")
        assert [entry.name for entry in folder.iterdir()] == ["tico-runner"]
        assert json.loads((state / "update-status.json").read_text())["state"] == "rolled_back"

        # Where no runner has worked yet there is nothing to try it with.
        shutil.rmtree(state)
        call(root, *apply)
        assert installed.read_bytes() == program(VERSION) and mode(installed) == 0o755
        assert (folder / "tico-runner.previous").read_bytes() == program("1.0.0")
        call(root, *update, "--rollback")
        assert installed.read_bytes() == program("1.0.0")
        assert (folder / "tico-runner.previous").read_bytes() == program(VERSION)
        assert sorted(entry.name for entry in folder.iterdir()) == ["tico-runner", "tico-runner.previous"]


def check_follow():
    """The runner updates itself to the release that its hub names, and says why where it cannot."""
    system = "macos" if PLATFORM == "darwin" else "linux"
    asset = f"tico-runner-{system}-{'arm64' if platform.machine() in ('arm64', 'aarch64') else 'x86_64'}.gz"
    packed, base = gzip.compress(program(VERSION)), f"/fixtures/download/v{VERSION}"
    files = {f"{base}/{asset}": packed,
             f"{base}/tico-runner-SHA256SUMS": f"{hashlib.sha256(packed).hexdigest()}  {asset}\n".encode()}
    with home() as root, serving() as hub, releases(files) as source:
        plain = hub.answer
        hub.answer = lambda path, body: (200, {"version": VERSION, "features": {"runner_drain": True, "runner_entry": True}}) \
            if path.startswith("runners/desired?") else plain(path, body)
        path = register(root, hub, releases=source)
        folder = root / "bin"
        folder.mkdir()
        installed = folder / "tico-runner"
        installed.write_bytes(RUNNER.read_bytes())
        installed.chmod(0o755)

        def told():
            return [row[2]["update"] for row in hub.requests("runners/heartbeat") if "update" in row[2]]

        for state, why, extra in (("blocked", "supervisor", {}), ("pinned", VERSION, {"TICO_SUPERVISED": "1", "TICO_RUNNER_PINNED": "1"})):
            hub.seen.clear()
            with running(root, path, installed, **extra) as process:
                wait_for(process, lambda: told() and told()[-1]["state"] == state, 30, state)
                assert why in told()[-1]["error"] and told()[-1]["target"] == VERSION
            assert installed.read_bytes() == RUNNER.read_bytes()
        # An existing disk failure must hold this version while there is no
        # gain. Use a private status file so the test never fills the host.
        hub.seen.clear()
        status_file = path.parent / "state-live-1/update-status.json"
        failure = dict(state="failed", target=VERSION, error="ENOSPC", at=int(time.time()), disk_free=2**62)
        status_file.write_text(json.dumps(failure))
        with running(root, path, installed, TICO_SUPERVISED="1") as process:
            wait_for(process, lambda: told() and told()[-1]["state"] == "failed", 30, "waiting for free space")
            assert "disk space" in told()[-1]["error"], told()
            assert installed.read_bytes() == RUNNER.read_bytes() and list(folder.iterdir()) == [installed]
            # Recreate the same status with a baseline below today's free
            # bytes. The next check should run well before the normal delay.
            changed = status_file.with_suffix(".new")
            changed.write_text(json.dumps(dict(failure, disk_free=0)))
            changed.replace(status_file)
            hub.seen.clear()
            assert process.wait(60) == 0, (root / "run.log").read_text()
        # Its next start has the new one on trial. tests/full_update_trial.py goes on from here.
        status = json.loads((path.parent / "state-live-1/update-status.json").read_text())
        assert status["state"] == "updating" and status["target"] == VERSION, (status, (root / "run.log").read_text())
        staged, = (entry for entry in folder.iterdir() if entry != installed)
        assert staged.read_bytes() == program(VERSION) and installed.read_bytes() == RUNNER.read_bytes()
        beats = [row[2] for row in hub.requests("runners/heartbeat")]
        assert beats[-1]["entry"] == "runner_support" and beats[-1]["release"] == "dev"
        # An idle runner installs within a second, so it may be gone before a heartbeat says "updating".
        assert {row["state"] for row in told()} <= {"failed", "idle", "waiting", "updating"} and "waiting" in {row["state"] for row in told()}, told()
        assert told()[-1]["target"] == VERSION and not told()[-1]["error"], told()


def check_service():
    with home() as root, serving() as hub:
        path = register(root, hub)
        base = ["--config", path, "service"]
        unit = call(root, *base, "print", "--kind", "systemd", "--program", "/opt/100%/tico-runner").stdout
        assert f'ExecStart="/opt/100%%/tico-runner" "--config" "{path}" "run"\n' in unit
        assert 'Environment="TICO_SYSTEMD_UNIT=tico-bot.service"\n' in unit
        assert "Restart=always\nRestartSec=10\n" in unit
        plist = plistlib.loads(call(root, *base, "print", "--kind", "launchd", "--environment", "test").stdout.encode())
        assert plist["Label"] == "team.tico.tico-test-bot" and plist["KeepAlive"] is True and plist["RunAtLoad"] is True
        assert plist["ProgramArguments"] == [str(RUNNER), "--config", str(path), "run"] and plist["ThrottleInterval"] == 10
        assert plist["EnvironmentVariables"]["HOME"] == str(root) and TOKEN not in str(plist)
        assert not (root / ".config").exists() and not (root / "Library").exists()
        for _ in range(2):
            call(root, *base, "install", "--kind", "systemd", TICO_SYSTEMD_USER_DIR=str(root / "units"))
        call(root, *base, "install", "--kind", "launchd")
        files = [root / "units/tico-bot.service", root / "Library/LaunchAgents/team.tico.tico-bot.plist",
                 path.parent / "logs/tico-bot.log"]
        assert all(mode(file) == 0o600 for file in files) and mode(path.parent / "logs") == 0o700
        assert len(list((root / "units").iterdir())) == 1
        call(root, *base, "print", "--environment", "Not A Label", expected=2)
        call(root, *base, "start", expected=2)
        assert not hub.seen


assert "TICO_SYNTHETIC" not in os.environ
if sys.argv[2:] == ["--private-registration"]:
    check_private_registration()
    sys.exit(0)
for check in (check_https_enrollment, check_https_proxy, check_enrollment_answers, check_commands, check_run_migrations,
              check_doctor_logins, check_local_status, check_outage, check_update, check_follow, check_service):
    check()
    print("ok", check.__name__, flush=True)
print("PASS real-mode TLS, enrollment, commands, upgrades, outage backoff, self-update and service files")
