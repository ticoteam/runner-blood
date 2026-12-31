#!/usr/bin/python3 -B
"""A strict fake hub, a fake provider that numbers its words, and one runner under test.

real_crash.py, real_network_faults.py and real_soak.py build on this. The hub keeps
the rules of the real one: a receipt for each idempotency key, no gap and no change
in an attempt's events, one start and one end for an attempt, and a lease that runs
out. Whatever breaks a rule goes in `violations`. Every token here is made up and
nothing leaves this computer."""
import json
import os
from pathlib import Path
import re
import sys
import time

sys.dont_write_bytecode = True
NAME = Path(sys.argv[0]).name


def lab_folder():
    """The lab's folder, seen from a fake command in its bin folder."""
    return Path(sys.argv[0]).resolve().parent.parent


def send(**fields):
    print(json.dumps(fields), flush=True)


def journal(**fields):
    """One short line per write, so that lines of several processes never mix."""
    line = (json.dumps(fields) + "\n").encode()
    log = os.open(lab_folder() / "journal", os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    os.write(log, line)
    os.close(log)


def words(count):
    return "".join(f"w{number} " for number in range(1, count + 1))


def turn(message):
    """Say the numbered words the job asks for, at the pace it asks for."""
    order = json.loads(re.search(r"\[\[(\{.*?\})\]\]", message)[1])
    marker = ""
    if os.environ.get("HUB_TOKEN", "").startswith("tico-file:"):
        with open(os.environ["HUB_TOKEN"].removeprefix("tico-file:"), "rb") as lease:
            marker = os.pread(lease.fileno(), 4096, 0).decode()
    journal(what="prompt", job=order["job"], token=marker, pid=os.getpid())
    for number in range(1, order["words"] + 1):
        send(type="message_update", assistantMessageEvent={"type": "text_delta", "delta": f"w{number} "})
        time.sleep(order["gap"])
    text = words(order["words"])
    send(type="message_end", message={"role": "assistant", "content": [{"type": "text", "text": text}],
                                      "stopReason": "stop", "usage": {"input": 10, "output": 4, "totalTokens": 14}})
    send(type="agent_settled")


def pi():
    for line in sys.stdin:
        frame = json.loads(line)
        action = frame["type"]
        if action == "abort":
            send(type="agent_settled", aborted=True)
            continue
        send(type="response", id=frame.get("id"), success=True, command=action, data={})
        if action == "prompt":
            turn(frame["message"])


def codex():
    """Only the sign-in: a new login lands in CODEX_HOME, and any whole login counts as signed in."""
    home = Path(os.environ.get("CODEX_HOME") or Path(os.environ["HOME"]) / ".codex")
    if sys.argv[1:] == ["login", "status"]:
        try:
            works = json.loads((home / "auth.json").read_text())["tokens"]["refresh_token"].endswith("-refresh")
        except (OSError, ValueError, KeyError):
            works = False
        print("Logged in using ChatGPT" if works else "Not logged in", file=sys.stderr)
        raise SystemExit(0 if works else 1)
    assert sys.argv[1] == "login", sys.argv
    print("Open this link\n  https://auth.example.invalid/device\nEnter this code\n  AB12-CDE34", flush=True)
    time.sleep(.05)
    (home / "auth.json").write_text(json.dumps(dict(tokens=dict(
        access_token="new-access", refresh_token="new-refresh", account_id="acct"))))


VERSIONS = dict(pi="0.80.1", gh="2.60.0", codex="codex-cli 0.150.0")
if NAME in VERSIONS:
    if sys.argv[1:] == ["--version"]:
        print(VERSIONS[NAME])
    elif NAME != "gh":
        dict(pi=pi, codex=codex)[NAME]()
    raise SystemExit

from collections import OrderedDict, defaultdict  # noqa: E402
import hashlib  # noqa: E402
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer  # noqa: E402
import shutil  # noqa: E402
import signal  # noqa: E402
import socket  # noqa: E402
import sqlite3  # noqa: E402
import struct  # noqa: E402
import subprocess  # noqa: E402
import tempfile  # noqa: E402
import threading  # noqa: E402

RUNNER_TOKEN = "synthetic-runner-token"
MODEL_KEY = "synthetic-model-key"
SETUP = dict(runtime="pi", harness="pi", model="kimi-k3")


class Refused(Exception):
    def __init__(self, status, code):
        super().__init__(code)
        self.status, self.code = status, code


def problem(status, code):
    return status, dict(error=dict(code=code, detail=code))


class Attempt:
    def __init__(self, name, job, lease):
        self.id, self.job = name, job
        self.token = f"{name}-attempt-token"
        self.state, self.until = "leased", time.monotonic() + lease
        self.last_seq, self.events, self.text = 0, {}, ""
        self.started, self.completion = False, None


class Job:
    def __init__(self, number, lane, count, gap):
        self.id, self.lane, self.words, self.gap = f"j{number}", lane, count, gap
        self.state, self.attempts = "queued", []


class Hub(ThreadingHTTPServer):
    """The part of the hub a turn needs, with the real one's refusals."""
    daemon_threads = True
    request_queue_size = 256

    def __init__(self, lanes=8, lease=12, places=8, keep=None):
        super().__init__(("127.0.0.1", 0), API)
        self.url = f"http://127.0.0.1:{self.server_port}"
        self.guard = threading.RLock()
        self.lanes, self.lease, self.places, self.keep = lanes, lease, places, keep
        self.jobs, self.attempts, self.open = [], {}, OrderedDict()
        self.receipts, self.violations, self.counts = OrderedDict(), [], defaultdict(int)
        self.stranded, self.settled, self.outcomes = [], 0, defaultdict(int)
        self.logins, self.reports = [], defaultdict(list)
        self.trap = None

    def handle_error(self, request, client_address):
        error = sys.exc_info()[1]
        if not isinstance(error, OSError):
            self.wrong(f"the fake hub failed: {error!r}")

    def wrong(self, what):
        with self.guard:
            self.violations.append(what)

    def add(self, count, gap, lane=None):
        with self.guard:
            self.counts["jobs"] += 1
            number = self.counts["jobs"]
            job = Job(number, number % self.lanes if lane is None else lane, count, gap)
            self.jobs.append(job)
            self.open[job.id] = job
            return job

    def waiting(self):
        with self.guard:
            return sum(job.state == "queued" for job in self.open.values())

    def idle(self):
        """Lanes with no work at all, so that a job there can start at once."""
        with self.guard:
            return sorted(set(range(self.lanes)) - {job.lane for job in self.open.values()})

    def lapse(self):
        """Leases run out here. Work that never started is handed out again."""
        now = time.monotonic()
        for job in self.open.values():
            for attempt in job.attempts:
                if attempt.state in ("leased", "running") and attempt.until <= now:
                    if attempt.state == "leased":
                        self.stranded.append(attempt.id)
                        job.state = "queued"
                    else:
                        job.state = "uncertain"
                    attempt.state = "expired"

    def claim(self):
        self.lapse()
        busy = {job.lane for job in self.open.values() if job.state in ("leased", "running", "uncertain")}
        for job in self.open.values():
            if job.state != "queued" or job.lane in busy:
                continue
            attempt = Attempt(f"{job.id}a{len(job.attempts) + 1}", job, self.lease)
            job.attempts.append(attempt)
            job.state = "leased"
            self.attempts[attempt.id] = attempt
            order = json.dumps(dict(job=job.id, words=job.words, gap=job.gap))
            return dict(attempt=dict(
                id=attempt.id, bot=f"bot{job.lane}", token=attempt.token, lease_seconds=self.lease,
                credential_vault=True, job_id=job.id, conversation_id=f"c{job.lane}", config=SETUP,
                message=dict(id=f"m-{job.id}", body=f"Say it. [[{order}]]", conversation_id=f"c{job.lane}")))
        return dict(attempt=None)

    # What a turn asks for itself.
    def active(self, attempt):
        self.lapse()
        if attempt.state == "expired":
            raise Refused(409, "stale_lease")
        if attempt.state == "done":
            raise Refused(409, "terminal")

    def do_started(self, attempt, body):
        self.active(attempt)
        if attempt.started:
            raise Refused(409, "already_started")
        attempt.started, attempt.state, attempt.job.state = True, "running", "running"
        return dict(started=True)

    def do_renew(self, attempt, body):
        self.active(attempt)
        attempt.until = time.monotonic() + self.lease
        return dict(lease_seconds=self.lease, stop=False)

    def do_inputs(self, attempt, body):
        self.active(attempt)
        return dict(messages=[], stop=False)

    def do_events(self, attempt, body):
        seq = attempt.last_seq
        for event in body["events"]:
            payload = event["payload"]
            kind = event.get("kind") or payload.get("kind")
            digest = hashlib.sha256(json.dumps([kind, payload], sort_keys=True).encode()).digest()
            number = event["seq"]
            if number in attempt.events:
                if attempt.events[number] != digest:
                    self.wrong(f"{attempt.id} event {number} came again with other content")
                    raise Refused(409, "event_conflict")
                continue
            if number != seq + 1:
                self.wrong(f"{attempt.id} event {number} came after {seq}")
                raise Refused(409, "event_gap")
            if attempt.state == "done":
                self.wrong(f"{attempt.id} event {number} came after the end")
                raise Refused(409, "terminal")
            attempt.events[number] = digest
            if kind == "delta":
                attempt.text += payload.get("text", "")
            seq = number
        attempt.last_seq = seq
        return dict(ack_seq=seq, historical=attempt.state == "expired")

    def do_complete(self, attempt, body):
        self.lapse()
        job, outcome, said = attempt.job, body["outcome"], str(body.get("text") or "")
        if attempt.state == "done":
            self.wrong(f"{attempt.id} ended twice")
            raise Refused(409, "terminal")
        if body.get("last_seq") != attempt.last_seq:
            self.wrong(f"{attempt.id} ended at event {body.get('last_seq')}, the hub has {attempt.last_seq}")
            raise Refused(409, "event_gap")
        if not attempt.started:
            if outcome != "interrupted":
                self.wrong(f"{attempt.id} ended as {outcome} without a start: {said[:300]}")
                raise Refused(409, "not_started")
            if attempt.state == "leased":
                job.state = "queued"
            attempt.state, attempt.completion = "done", body
            return dict(handed_back=True)
        whole = words(job.words)
        if not whole.startswith(attempt.text) or (attempt.text and not attempt.text.endswith(" ")):
            self.wrong(f"{attempt.id} lost or repeated words: {attempt.text[-200:]!r}")
        if outcome == "completed" and not attempt.text.strip() == said.strip() == whole.strip():
            self.wrong(f"{attempt.id} completed with {len(attempt.text.split())} of {job.words} words, "
                       f"answer {said[-120:]!r}")
        if outcome == "failed":
            self.wrong(f"{attempt.id} failed: {said[:300]}")
        attempt.state, attempt.completion, job.state = "done", body, "done"
        self.outcomes[outcome] += 1
        self.settled += 1
        self.open.pop(job.id, None)
        if self.keep:
            # A long run would otherwise grow here, on the machine it measures.
            attempt.events, attempt.text = {}, ""
            while len(self.jobs) > self.keep and self.jobs[0].state == "done":
                for old in self.jobs.pop(0).attempts:
                    self.attempts.pop(old.id, None)
        return dict(attempt_id=attempt.id, outcome=outcome)

    def answer(self, path, body, token, key):
        """The status and body the real hub would give to one request."""
        if path.startswith("credential-runtime"):
            return 200, dict(credentials=[dict(id=1, name="Router", env="OPENROUTER_API_KEY", value=MODEL_KEY)])
        if path.startswith("attempts/"):
            _, name, action = path.split("/", 2)
            attempt, method = self.attempts.get(name), getattr(self, "do_" + action, None)
            if attempt is None or method is None:
                return problem(404, "not_found")
            if token not in (RUNNER_TOKEN, attempt.token):
                self.wrong(f"{path} came with a foreign token")
                return problem(401, "unauthorized")
            return self.once(path, body, key, lambda: method(attempt, body))
        if token != RUNNER_TOKEN:
            return problem(404, "not_found")
        if path == "jobs/claim":
            return self.once(path, body, key, self.claim)
        if path == "runners/assignments":
            return 200, [dict(bot=f"bot{lane}", runner_id="live-1", config=SETUP) for lane in range(self.lanes)]
        if path == "runners/eligible":
            return 200, []
        if path == "config":
            return 200, {}
        if path == "runners/heartbeat":
            return 200, dict(ok=True, turns_at_once=self.places)
        if path == "runner-logins":
            return 200, dict(logins=self.logins)
        if path.startswith("runner-logins/"):
            name = path.split("/")[1]
            self.reports[name].append(body)
            state = body.get("state", "")
            if state in ("failed", "signed_in", "signed_out"):
                self.logins = [row for row in self.logins if row["id"] != name]
            return 200, dict(state=state)
        if path == "runner-browser-commands":
            return 200, dict(commands=[])
        return problem(404, "not_found")

    def once(self, path, body, key, work):
        """A repeated key gets the first answer again, and is refused for another body."""
        name = (path, key)
        shape = hashlib.sha256(json.dumps(body, sort_keys=True).encode()).digest()
        if key and name in self.receipts:
            seen, answer = self.receipts[name]
            if seen != shape:
                self.wrong(f"{path} reused the key {key} for another body")
                return problem(409, "idempotency_conflict")
            self.counts["replayed"] += 1
            return 200, answer
        try:
            answer = work()
        except Refused as refusal:
            return problem(refusal.status, refusal.code)
        empty = path == "jobs/claim" and not answer["attempt"]
        if key and not empty and not path.endswith(("/renew", "/events", "/inputs")):
            self.receipts[name] = (shape, answer)
            while self.keep and len(self.receipts) > 4 * self.keep:
                self.receipts.popitem(last=False)
        return 200, answer

    @staticmethod
    def point(path):
        """The name of a request in the crash and fault plans."""
        return path.split("/")[2] if path.startswith("attempts/") and path.count("/") >= 2 else path

    def sprung(self, point, moment):
        """Spring the trap here if this is the moment the plan chose."""
        with self.guard:
            trap = self.trap
            if not trap or (trap["point"], trap["moment"]) != (point, moment):
                return False
            trap["skip"] -= 1
            if trap["skip"] >= 0:
                return False
            self.trap = None
        time.sleep(trap["delay"])
        trap["spring"]()
        return True


def reset(connection):
    """Close with a reset, as a crashed peer or a dropped tunnel does."""
    connection.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
    connection.close()


class Exchange(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    # An idle connection of a killed runner must not hold a thread for good.
    timeout = 90

    def log_message(self, *args):
        pass

    def body(self):
        size = int(self.headers.get("Content-Length", 0))
        data = self.rfile.read(size)
        if len(data) < size:
            # The runner was killed while it sent this. A hub never sees half a request.
            raise ConnectionResetError("the request was cut off")
        return data

    def reply(self, status, data, kind="application/json", **headers):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        for name, value in headers.items():
            self.send_header(name.replace("_", "-"), value)
        self.end_headers()
        self.wfile.write(data)

    def drop(self):
        self.close_connection = True
        reset(self.connection)


class API(Exchange):
    def do_GET(self):
        hub, raw = self.server, self.body()
        assert self.path.startswith("/api/v2/"), self.path
        path, _, query = self.path[8:].partition("?")
        token = self.headers.get("Authorization", "").removeprefix("Bearer ")
        point = hub.point(path)
        if path == "runner-browser-commands" and query:
            time.sleep(3)
        if hub.sprung(point, "received"):
            return self.drop()
        with hub.guard:
            hub.counts[point] += 1
            status, answer = hub.answer(path, json.loads(raw or b"{}"), token, self.headers.get("Idempotency-Key"))
        # An empty claim is no moment worth a kill.
        counted = point != "jobs/claim" or bool(answer.get("attempt"))
        if counted and hub.sprung(point, "accepted"):
            return self.drop()
        self.reply(status, json.dumps(answer).encode())
        if counted:
            hub.sprung(point, "answered")

    do_POST = do_PATCH = do_GET


class Lab:
    """One home, one hub and one runner that can be killed and started again."""

    def __init__(self, runner, root, hub, url=None, **registration):
        self.runner, self.root, self.hub = Path(runner).resolve(), Path(root).resolve(), hub
        (self.root / "bin").mkdir(parents=True)
        for name in VERSIONS:
            shutil.copy(__file__, self.root / "bin" / name)
            (self.root / "bin" / name).chmod(0o700)
        for name in ("work/secrets", "tmp"):
            (self.root / name).mkdir(parents=True)
        self.env = dict(HOME=str(self.root), PATH=f"{self.root}/bin:/usr/bin:/bin", USER="tester", LOGNAME="tester",
                        LANG="C.UTF-8", TMPDIR=str(self.root / "tmp"))
        if os.environ.get("TICO_SOURCE"):
            # The Rust runner takes the folder it starts in for its own install, and refuses to work inside it.
            self.env["TICO_ROOT"] = os.environ["TICO_SOURCE"]
        for lane in range(hub.lanes):
            self.checkout(self.root / "work" / f"bot-bot{lane}")
        folder = self.root / "registration"
        folder.mkdir(mode=0o700)
        self.config, self.state = folder / "runner.json", folder / "state-live-1"
        self.config.write_text(json.dumps(dict(
            runner_id="live-1", token=RUNNER_TOKEN, url=url or hub.url, projects_dir=str(self.root / "work"),
            claim_work=True, capacity=max(hub.places, 5), **registration)))
        self.config.chmod(0o600)
        self.log, self.process, self.kills = self.root / "run.log", None, 0
        self.serving = threading.Thread(target=hub.serve_forever, kwargs={"poll_interval": .05}, daemon=True)
        self.serving.start()

    def checkout(self, path):
        path.mkdir()
        (path / "README.md").write_text("# Synthetic\n")
        for args in (["init", "-q", "-b", "main"], ["add", "."],
                     ["-c", "user.name=Tester", "-c", "user.email=tester@example.invalid", "commit", "-qm", "Start"]):
            subprocess.run(["git", *args], cwd=path, env=self.env, check=True, capture_output=True, timeout=30)

    def start(self, **extra):
        with self.log.open("a") as log:
            self.process = subprocess.Popen([self.runner, "--config", self.config, "run"], cwd=self.root,
                                            env=self.env | extra, stdout=log, stderr=log, stdin=subprocess.DEVNULL)

    def kill(self):
        """SIGKILL, from whichever thread reaches the chosen moment first."""
        if self.process.poll() is None:
            self.process.send_signal(signal.SIGKILL)

    def reap(self):
        code = self.process.wait(20)
        assert code == -signal.SIGKILL, f"the runner ended by itself with {code}: {self.said()}"
        self.kills += 1

    def stop(self, seconds=60):
        self.process.send_signal(signal.SIGTERM)
        try:
            code = self.process.wait(seconds)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()
            raise AssertionError(f"the runner did not stop within {seconds} s: {self.said()}") from None
        assert code == 0, f"the runner stopped with {code}: {self.said()}"

    def close(self):
        if self.process and self.process.poll() is None:
            self.process.kill()
            self.process.wait()
        for pid in self.providers():
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass
        self.hub.shutdown()
        self.serving.join()
        self.hub.server_close()

    def said(self):
        return self.log.read_text(errors="replace")[-3000:] if self.log.exists() else ""

    def about(self, attempts):
        """What the runner said about these attempts and how each stands in its database."""
        said = self.log.read_text(errors="replace").splitlines() if self.log.exists() else []
        found = [line[:400] for line in said for name in attempts if name in line]
        with tempfile.TemporaryDirectory(dir=self.root) as side:
            for ending in ("", "-wal"):
                if Path(f"{self.state}/runner.sqlite{ending}").exists():
                    shutil.copy(f"{self.state}/runner.sqlite{ending}", f"{side}/db{ending}")
            link = sqlite3.connect(f"{side}/db")
            try:
                for name in attempts:
                    found += [f"{name} is saved as {row}" for row in link.execute(
                        "SELECT phase,ack,(SELECT max(seq) FROM events WHERE attempt_id=id),substr(completion,1,300) "
                        "FROM attempts WHERE id=?", (name,))]
            except sqlite3.Error as error:
                found.append(f"the database could not be read: {error}")
            finally:
                link.close()
        return found

    def rows(self, what):
        path = self.root / "journal"
        found = [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []
        return [row for row in found if row["what"] == what]

    def providers(self):
        """Fake providers of this lab that still run, found by the path in their command line."""
        listed = subprocess.run(["ps", "-axww", "-o", "pid=,command="], capture_output=True, text=True, timeout=30)
        return [int(line.split()[0]) for line in listed.stdout.splitlines() if f"{self.root}/bin/" in line]

    def files(self):
        """Regular state files. A running or killed runner may remove one while this looks."""
        for path in sorted(self.state.rglob("*")) if self.state.exists() else []:
            if path.is_file() and not path.is_symlink():
                yield path

    def databases(self):
        found = []
        for path in self.files():
            try:
                with path.open("rb") as file:
                    if file.read(16) == b"SQLite format 3\0":
                        found.append(path)
            except FileNotFoundError:
                pass  # The runner removed it after it was listed.
        return found

    def check_databases(self):
        """Read copies, so that the runner recovers its own files afterwards."""
        for path in self.databases():
            with tempfile.TemporaryDirectory(dir=self.root) as side:
                for ending in ("", "-wal"):
                    if Path(f"{path}{ending}").exists():
                        shutil.copy(f"{path}{ending}", f"{side}/db{ending}")
                link = sqlite3.connect(f"{side}/db")
                try:
                    said = link.execute("PRAGMA integrity_check").fetchall()
                finally:
                    link.close()
            assert said == [("ok",)], f"{path.name} is damaged: {said[:3]}"

    def holding(self, *secrets):
        """State files that hold one of these values."""
        return [f"{path.relative_to(self.state)} holds {secret}" for path in self.files()
                for data in [path.read_bytes()] for secret in secrets if secret.encode() in data]

    def check_prompts(self):
        """No job was put to a provider twice, and none before the hub knew of its start."""
        seen = defaultdict(int)
        for row in self.rows("prompt"):
            seen[row["job"]] += 1
            name = row["token"].removesuffix("-attempt-token")
            attempt = self.hub.attempts.get(name)
            if attempt is None or attempt.job.id != row["job"]:
                self.hub.wrong(f"{row['job']} ran with the token {row['token']!r}")
            elif not attempt.started:
                self.hub.wrong(f"{name} ran although the hub has no start for it")
        for job, count in seen.items():
            if count > 1:
                self.hub.wrong(f"{job} ran {count} times")


def until(check, seconds, what):
    end = time.monotonic() + seconds
    while not (found := check()):
        if time.monotonic() > end:
            raise AssertionError(what() if callable(what) else what)
        time.sleep(.02)
    return found
