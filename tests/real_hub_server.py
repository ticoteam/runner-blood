"""The real Tico hub, started from its own source as a separate process.

The hub's own `docker/entrypoint.sh prepare` makes the data folder, so a schema or
start-up change in Tico reaches this suite unchanged. The hub listens on loopback,
keeps everything under the folder it is given, and has every outgoing service off.
Killing it is a real SIGKILL of the whole process group, on a real database file."""
import json
import os
from pathlib import Path
import secrets
import signal
import socket
import sqlite3
import subprocess
import time
import urllib.error
import urllib.request

OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def eventually(check, seconds, what):
    """The first true answer of `check`. `what` may be a function that explains the wait."""
    end = time.monotonic() + seconds
    while True:
        found = check()
        if found:
            return found
        assert time.monotonic() < end, what() if callable(what) else what
        time.sleep(.2)


class Refused(Exception):
    def __init__(self, method, path, status, body):
        super().__init__(f"{method} {path}: {status} {body[:800]}")
        self.status, self.body = status, body


class Hub:
    def __init__(self, root, source, python):
        self.root, self.source, self.data = Path(root), Path(source), Path(root) / "data"
        self.data.mkdir(parents=True)
        self.port = free_port()
        self.url = f"http://127.0.0.1:{self.port}"
        self.log = self.root / "hub.log"
        self.process, self.python = None, str(python)
        # npm is left off this PATH: the hub would build its web app, which no runner asks for.
        self.env = {
            "PATH": f"{Path(python).parent}:/usr/bin:/bin", "HOME": str(self.root), "LANG": "C.UTF-8",
            "TICO_DATA_DIR": str(self.data), "TICO_TEAM_NAME": "Acme", "TICO_OWNER_EMAIL": "ana@acme.example",
            "TICO_OWNER_NAME": "Ana", "TICO_AUTH_PROXY": "none", "TICO_PORT": str(self.port), "TICO_BACKUP": "off",
            "TICO_TELEMETRY": "off", "TICO_UPDATE_CHECK": "off", "TICO_SUPPORT": "off", "TICO_SCHEDULER": "1",
            "TICO_LITESTREAM_CONFIG": str(self.root / "litestream.yml"),
            # As Tico's Dockerfile sets them for its server, which runs on free-threaded Python.
            "PYTHON_THREAD_INHERIT_CONTEXT": "0", "MALLOC_ARENA_MAX": "2",
        }
        if relay := os.environ.get("TICO_SCREEN_RELAY_BIN"):
            self.env["TICO_SCREEN_RELAY_BIN"] = relay
        done = subprocess.run(["bash", "docker/entrypoint.sh", "prepare"], cwd=self.source, env=self.env,
                              capture_output=True, text=True, timeout=300)
        assert done.returncode == 0, done.stdout[-3000:] + done.stderr[-3000:]
        # What the entrypoint exports for the server it starts next.
        data = str(self.data)
        self.env.update({
            "TICO_COMPANY_NAME": "Acme", "TICO_APP_NAME": "Acme", "TICO_ASSISTANT_NAME": "Assistant",
            "TICO_DB": data + "/hub.sqlite", "TICO_REGISTRY_DIR": data + "/registry", "TICO_BLOB_DIR": data + "/blobs",
            "TICO_LOCAL_OWNER_TOKEN_FILE": data + "/local-owner.token", "TICO_PUBLIC_URL": self.url,
            "TICO_BACKUP_MODE": "off",
        })
        del self.env["TICO_AUTH_PROXY"]
        # Without a sign-in service the hub knows its owner, and one more person by a secret of theirs.
        self.second = secrets.token_hex(32)
        self.env.update(TICO_LOCAL_OWNER_EMAIL="ben@acme.example", TICO_LOCAL_OWNER_TOKEN=self.second)
        self.env.update(HUB_TRACE_BOOK=str(self.root / "trace"), **{name: "1" for name in ("HUB_PROFILE",) if os.environ.get(name)})
        named = subprocess.run([self.python, "-m", "backend.boot", "stored-id"], cwd=self.source, env=self.env,
                               capture_output=True, text=True, timeout=60)
        assert named.returncode == 0, named.stderr[-2000:]
        self.env["TICO_ENVIRONMENT_ID"] = named.stdout.strip()
        self.owner = (self.data / "local-owner.token").read_text().strip()

    def start(self):
        assert self.process is None
        with self.log.open("ab") as log:
            self.process = subprocess.Popen(
                [self.python, *(["-c", f"import sys; sys.path[:0] = ['.', {str(Path(__file__).resolve().parent.parent / 'ci/bench')!r}]; import hubtrace; hubtrace.serve()"] if "HUB_TRACE_BOOK" in self.env else ["-m", "backend.server"]), "--host", "127.0.0.1", "--port", str(self.port)],
                cwd=self.source, env=self.env, stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
        eventually(self.healthy, 90, lambda: "the hub did not start\n" + self.tail(60))

    def healthy(self):
        assert self.process.poll() is None, "the hub ended\n" + self.tail(60)
        try:
            with OPENER.open(self.url + "/healthz", timeout=5) as answer:
                return answer.status == 200
        except OSError:
            return False

    def tail(self, lines=40):
        return "\n".join(self.log.read_text(errors="replace").splitlines()[-lines:]) if self.log.exists() else ""

    def kill(self):
        """What a crash or a lost power supply does: no goodbye to runners, no last write."""
        os.killpg(self.process.pid, signal.SIGKILL)
        self.process.wait(30)
        self.process = None

    def stop(self):
        if self.process is None:
            return
        self.process.terminate()
        try:
            self.process.wait(20)
        except subprocess.TimeoutExpired:
            pass
        try:
            os.killpg(self.process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        self.process.wait(30)
        self.process = None

    def call(self, method, path, body=None):
        """One request as Ana, the company's owner."""
        headers = {"Authorization": "Bearer " + self.owner, "Content-Type": "application/json"}
        if method != "GET":
            headers["Idempotency-Key"] = secrets.token_hex(12)
        request = urllib.request.Request(f"{self.url}/api/v2/{path}", method=method, headers=headers,
                                         data=None if body is None else json.dumps(body).encode())
        try:
            with OPENER.open(request, timeout=60) as answer:
                return json.loads(answer.read() or b"{}")
        except urllib.error.HTTPError as error:
            raise Refused(method, path, error.code, error.read().decode(errors="replace")) from None

    def rows(self, sql, *values):
        """What the hub has on disk, read beside it and never written."""
        store = sqlite3.connect(f"file:{self.data}/hub.sqlite?mode=ro", uri=True, timeout=20)
        store.row_factory = sqlite3.Row
        try:
            return [dict(row) for row in store.execute(sql, values)]
        finally:
            store.close()
