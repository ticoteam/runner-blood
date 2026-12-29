"""The real Tico hub, started from its own source as a separate process.

The hub's own `docker/entrypoint.sh prepare` makes the data folder, so a schema or
start-up change in Tico reaches this suite unchanged. The hub listens on loopback,
keeps everything under the folder it is given, and has every outgoing service off.
Killing it is a real SIGKILL of the whole process group, on a real database file."""
import http.client
import json
import os
from pathlib import Path
import queue
import secrets
import signal
import socket
import sqlite3
import subprocess
import threading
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
        named = subprocess.run([self.python, "-m", "backend.boot", "stored-id"], cwd=self.source, env=self.env,
                               capture_output=True, text=True, timeout=60)
        assert named.returncode == 0, named.stderr[-2000:]
        self.env["TICO_ENVIRONMENT_ID"] = named.stdout.strip()
        self.owner = (self.data / "local-owner.token").read_text().strip()

    def start(self):
        assert self.process is None
        with self.log.open("ab") as log:
            self.process = subprocess.Popen(
                [self.python, "-m", "backend.server", "--host", "127.0.0.1", "--port", str(self.port)],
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

    def change(self, sql, *values):
        """Put something in the hub's database that would take a person too long to make by hand."""
        store = sqlite3.connect(self.data / "hub.sqlite", timeout=20)
        try:
            with store:
                store.execute(sql, values)
        finally:
            store.close()


class Line:
    """A way to the hub that carries everything `delay` seconds later, in both directions."""

    def __init__(self, port, delay):
        self.port, self.delay = port, delay
        self.door = socket.create_server(("127.0.0.1", 0))
        self.url = f"http://127.0.0.1:{self.door.getsockname()[1]}"
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self):
        while True:
            try:
                near, _ = self.door.accept()
            except OSError:
                return  # closed below
            try:
                far = socket.create_connection(("127.0.0.1", self.port))
            except OSError:
                near.close()
                continue
            for source, target in ((near, far), (far, near)):
                target.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                sent = queue.Queue()
                threading.Thread(target=self.take, args=(source, sent), daemon=True).start()
                threading.Thread(target=self.give, args=(target, sent), daemon=True).start()

    def take(self, source, sent):
        data = b"."
        while data:
            try:
                data = source.recv(1 << 16)
            except OSError:
                data = b""
            sent.put((time.monotonic() + self.delay, data))

    def give(self, target, sent):
        while True:
            due, data = sent.get()
            time.sleep(max(0, due - time.monotonic()))
            try:
                if not data:
                    target.shutdown(socket.SHUT_WR)
                    return
                target.sendall(data)
            except OSError:
                return

    def close(self):
        self.door.close()


class Viewer:
    """A person with a conversation open: what the hub's live stream shows, and when."""

    def __init__(self, hub, conversation):
        self.seen = []
        self.line = http.client.HTTPConnection("127.0.0.1", hub.port, timeout=120)
        self.line.request("GET", "/api/v2/events?topics=bots,needs,threads,calendar,setup,screen,messages,runs&needs=changes"
                          f"&output=compact&client=acme&conversation={conversation}",
                          headers={"Authorization": "Bearer " + hub.owner, "Accept": "text/event-stream"})
        self.answer = self.line.getresponse()
        assert self.answer.status == 200, self.answer.read(500)
        threading.Thread(target=self.read, daemon=True).start()
        eventually(lambda: any(topic == "ready" for _, topic, _ in self.seen), 30, "the live stream never began")

    def read(self):
        rest = b""
        try:
            while data := self.answer.read1(1 << 18):
                at = time.time()
                *frames, rest = (rest + data).split(b"\n\n")
                for frame in frames:
                    fields = dict(line.split(b": ", 1) for line in frame.split(b"\n") if b": " in line and line[:1] != b":")
                    if b"event" in fields:
                        self.seen.append((at, fields[b"event"].decode(), json.loads(fields[b"data"])))
        except (OSError, ValueError, AttributeError, http.client.HTTPException):
            pass  # closed below

    def ended(self, run, still):
        """When this run was first shown in a state that is not one of `still`."""
        return next((at for at, topic, data in list(self.seen) if topic == "runs" and data.get("run_id") == run["id"]
                     and data.get("state", still[0]) not in still), None)

    def close(self):
        if self.line.sock:
            self.line.sock.shutdown(socket.SHUT_RDWR)
