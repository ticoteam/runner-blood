"""One hosted worker's share of the benchmark through Tico: every build behind the real hub, in this worker's order.

Usage: tico.py WORKER BUILDS OUT, with TICO_SOURCE and TICO_PYTHON as tests/real_hub.py takes them.

    person -- loopback -- hub -- loopback -- relay == the road == runner -- pipes -- scripted model

A person posts a message to Tico's own server and watches the live stream the web app watches. The runner sits in a
network namespace, and link.py puts the delay of a real road on its cable. Person, relay and scripted model read one
clock, so every time here is one subtraction. The hub, its database and the tests' way to start them are the real hub
suite's own. Every turn is checked word for word, at the person, in the hub's database and in the final reply."""
import gzip
import http.client
import json
import os
from pathlib import Path
import pickle
import random
import re
import shutil
import signal
import sqlite3
import statistics
import struct
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import urllib.error
import urllib.request
import zlib

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent.parent / "tests")]
import link  # noqa: E402
import script  # noqa: E402
import squeeze  # noqa: E402
from real_hub_server import eventually  # noqa: E402
from orders import orders  # noqa: E402

now = time.monotonic_ns
QUIET = .9  # after a turn: longer than either gathering window of the hub, so that no turn starts in the last one's
PATIENCE = 60
WAYS = ("near", "far")  # the roads of this half of the benchmark; cases.py has one more
TICK = os.sysconf("SC_CLK_TCK")
# This work ends with a request that comes after the reply, and a turn is over only once it was answered.
LAST = {"file": "file"}
# `back` is a short turn of an agent after this many others had theirs: more than the 8 providers Blood keeps for the next
# turn, fewer than the 20 the first Rust runner keeps on four processors.
OTHERS = 11


class Watch:
    """The live stream of a person with the conversation open, asked for as web/src/live/stream.ts asks."""

    TOPICS = "bots,needs,threads,calendar,setup,screen,messages,runs"

    def __init__(self, hub, conversation, source=None):
        """`source` is the address the person has, if that matters."""
        self.events, self.news, self.over = [], threading.Condition(), False
        self.line = http.client.HTTPConnection("127.0.0.1", hub.port, timeout=PATIENCE, source_address=source and (source, 0))
        self.line.request("GET", f"/api/v2/events?topics={self.TOPICS}&needs=changes&output=compact&client=bench"
                          f"&conversation={conversation}", headers={"Authorization": "Bearer " + hub.owner, "Accept": "text/event-stream"})
        self.answer = self.line.getresponse()
        assert self.answer.status == 200, self.answer.read(500)
        threading.Thread(target=self.read, daemon=True).start()
        self.until(lambda: any(name == "ready" for _, name, _ in self.events), 0, "the live stream")

    def read(self):
        rest = b""
        try:
            while data := self.answer.read1(1 << 18):
                at = now()
                *frames, rest = (rest + data).split(b"\n\n")
                with self.news:
                    for frame in frames:
                        fields = dict(line.split(b": ", 1) for line in frame.split(b"\n") if b": " in line and line[:1] != b":")
                        if b"event" in fields:
                            self.events.append((at, fields[b"event"].decode(), json.loads(fields[b"data"])))
                    self.news.notify_all()
        except (OSError, ValueError, AttributeError, http.client.HTTPException):
            pass  # closed here, or cut: whoever waits says so
        with self.news:
            self.over = True
            self.news.notify_all()

    def until(self, found, since, what, seconds=PATIENCE):
        """`found()` once it is true, asked again whenever something arrives."""
        with self.news:
            end = time.monotonic() + seconds
            while not (value := found()):
                assert not self.over, "the live stream ended before " + what
                left = end - time.monotonic()
                assert left > 0, f"timed out waiting for {what}; the last events: {str(self.events[since:][-6:])[:1500]}"
                self.news.wait(left)
            return value

    def close(self):
        try:
            self.line.sock and self.line.sock.shutdown(2)
        except OSError:
            pass


class Relay:
    def __init__(self, hub):
        self.process = subprocess.Popen([sys.executable, "-B", HERE / "link.py", "relay", str(hub.port)],
                                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        assert self.process.stdout.readline() == "ready\n", "the relay did not start"
        self.reader = link.Reader()

    def take(self):
        self.process.stdin.write("take\n")
        self.process.stdin.flush()
        path = self.process.stdout.readline().strip()
        with open(path, "rb") as file:
            rows = pickle.load(file)
        os.unlink(path)
        return self.reader.read(rows)

    def close(self):
        self.process.stdin.close()
        self.process.wait(20)


class Road:
    """The hub as the runner may address it: everything is the hub's own but the address."""

    def __init__(self, hub):
        self.hub, self.url = hub, f"http://{link.NAME}:{link.PORT}"

    def __getattr__(self, name):
        return getattr(self.hub, name)


def picture(path, name):
    """A real PNG of noise, 600 kB that no compression makes smaller, another one for every turn."""
    side = 448
    noise = random.Random(name).randbytes(side * side * 3)
    lines = b"".join(b"\0" + noise[at:at + side * 3] for at in range(0, len(noise), side * 3))
    chunk = lambda kind, data: struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", side, side, 8, 2, 0, 0, 0))
                     + chunk(b"IDAT", zlib.compress(lines, 1)) + chunk(b"IEND", b""))


def computer_of(real_hub, company, build, python, providers=None):
    """The real hub suite's computer, with its runner in the namespace and the scripted model for Codex. With `providers`,
    the program files of a real one, whoever asks puts its command there."""

    class Computer(real_hub.Computer):
        def start(self):
            assert self.process is None
            kept = self.settings()
            kept.update(claim_work=True, browser=False, clean_caches=False)
            self.config.write_text(json.dumps(kept))
            self.pid = self.probe = None
            said = self.root / "pid"
            said.unlink(missing_ok=True)
            with self.log.open("ab") as log:
                self.process = link.inside([self.runner, "--config", self.config, "run"], self.env, self.home, said,
                                           stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
            end = time.monotonic() + 20
            while not said.exists():
                assert self.process.poll() is None and time.monotonic() < end, "the runner did not start"
                time.sleep(.01)
            self.pid = int(said.read_text())
            self.probe = subprocess.Popen(["sudo", "-n", sys.executable, "-B", HERE / "probe.py", str(self.pid), *(providers or [python])],
                                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
            assert self.probe.stdout.readline() == "ready\n", "the probe did not start"
            return self

        def mark(self):
            self.probe.stdin.write("mark\n")
            self.probe.stdin.flush()
            return json.loads(self.probe.stdout.readline())

        def seen(self):
            """What the probe has seen so far."""
            self.probe.stdin.write("seen\n")
            self.probe.stdin.flush()
            return json.loads(self.probe.stdout.readline())

        def starts(self):
            """Every provider this runner has started so far: its agent, when it began, when it was last seen and the processor time it and its children used, if it lives."""
            self.probe.stdin.write("starts\n")
            self.probe.stdin.flush()
            return json.loads(self.probe.stdout.readline())

        def leave_probe(self):
            """It cleans up and ends, and nobody reads its last answer."""
            self.probe.stdout.close()
            self.probe.stdin.close()

        def stop(self):
            """The exit code. What the probe saw meanwhile is in `samples`."""
            self.samples = json.loads(self.probe.communicate("stop\n", timeout=20)[0])
            os.kill(self.pid, signal.SIGTERM)
            code = self.process.wait(60)
            self.process = None
            return code

        def kill(self):
            if self.probe:
                self.leave_probe()
            if self.pid is None:
                link.root("kill", "-KILL", self.process.pid, check=False)  # it never got as far as the runner
            else:
                try:
                    os.kill(self.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            self.process.wait(30)
            self.process = None

    made = Computer(Road(company.hub), company.root / build["label"], build["folder"] / "runner", build["label"])
    company.computers.append(made)
    for name in ("turns", "pictures"):
        (made.root / name).mkdir()
    if not providers:
        (made.bin / "codex").write_text(f"#!{python} -IS\nimport runpy, sys\nsys.argv.insert(1, {str(made.root)!r})\n"
                                        f"runpy.run_path({str(HERE / 'codex.py')!r}, run_name='__main__')\n")
    if build["kind"] == "rust":
        # The Rust runner reads files of its own revision's checkout, and the release it reports is the tag there.
        made.env["TICO_ROOT"] = str(build["folder"] / "source")
    elif build["release"] != "dev":
        # Blood has no release of its own yet. Here it speaks as the one it would be shipped as.
        made.env["TICO_FIXTURE_RELEASE"] = build["release"]
    return made


def reported(hub, computer, build, seconds=60):
    """Wait until the hub has the release that this build must report. Tico gives work that a restart cut off out again
    at once only to a runner of 0.7.0 or later, so a wrong release would measure another hub."""
    end = time.monotonic() + seconds
    while not (rows := hub.rows("SELECT release, kind FROM runner_versions WHERE runner_id=? AND release<>''", computer.id)):
        assert time.monotonic() < end, f"{build['label']} told the hub no release"
        time.sleep(.2)
    print("the hub has", build["label"], "as release", rows[0]["release"], rows[0]["kind"], flush=True)
    assert rows[0]["release"] == build["release"], f"{build['label']} is release {rows[0]['release']} to the hub, not {build['release']}"


def kind_of(request):
    path = request["path"].split("?")[0]
    if path.endswith("/capture"):
        return "raw transcript"
    if path.endswith("/complete"):
        return "final reply"
    if path.endswith("/files/uploads"):
        return "file"
    if path.endswith("/events"):
        kinds = {event["kind"] for event in json.loads(request["body"])["events"]} if request["body"] else set()
        return "text" if kinds <= {"delta"} else "tool and other events" if "tool" in kinds else "text with a message or tokens"
    return "everything else"


def found_words(texts):
    """({number: when it was first there}, how many came twice or out of order). `texts` is (at, text) in order."""
    seen, tail, wrong, last = {}, "", 0, -1
    for at, text in texts:
        joined = tail + text
        for match in script.WORD.finditer(joined):
            number = int(match[1])
            wrong += number <= last
            last = max(last, number)
            seen.setdefault(number, at)
        tail = joined[-4:]
    return seen, wrong


def hub_cpu(hub):
    """Milliseconds the hub and everything it started have used."""
    ticks = 0
    for path in Path("/proc").glob("[0-9]*/stat"):
        try:
            fields = path.read_text().rsplit(")", 1)[1].split()
        except OSError:
            continue
        if int(fields[3]) == hub.process.pid:  # its session, which it was started as the head of
            ticks += sum(map(int, fields[11:15]))
    return ticks * 1000 / TICK


def free_threaded(hub):
    """The Python that the hub really runs on, by its own record of its start, as a row of the results. Tico ships its
    server on free-threaded Python, where threads run at once. With the lock (GIL) on it has one processor at most, and
    every time at twenty at once would be another. So there is no run without it off."""
    facts = eventually(lambda: started(hub), 30, "the hub has no record of its start")
    build = subprocess.run([hub.python, "-VV"], capture_output=True, text=True, check=True, timeout=30).stdout.strip()
    print("the hub runs on", build, "GIL", "on" if facts["gil"] else "off", "SQLite", facts["sqlite"], flush=True)
    assert "free-threading" in build and facts["gil"] is False, f"the hub runs with the GIL: {build}, {facts['gil']}"
    return dict(build="all", kind="hub", python=build, gil=facts["gil"], sqlite=facts["sqlite"])


def started(hub):
    """What the hub wrote down about itself once it had started."""
    book = hub.data / "hub.flight.db"
    if not book.exists():
        return None
    store = sqlite3.connect(f"file:{book}?mode=ro", uri=True, timeout=20)
    try:
        found = store.execute("SELECT detail FROM flight_events WHERE kind='start' ORDER BY rowid DESC LIMIT 1").fetchone()
    except sqlite3.OperationalError:  # it is just being made
        return None
    finally:
        store.close()
    return found and json.loads(found[0])


def still_free(hub):
    """A module that is loaded later can turn the lock on again. Python says so on the hub's log."""
    said = [line for line in hub.log.read_text(errors="replace").splitlines() if "global interpreter lock" in line]
    for line in said[:3]:
        print("the hub's GIL came on:", line[:400], flush=True)
    return not said


class Session:
    """One build with its runner up, on one road, and a person who has its conversation open."""

    def __init__(self, relay, computer, bot, place, road="near"):
        self.relay, self.computer, self.bot, self.place, self.road = relay, computer, bot, place, road
        self.watch, self.count, self.provider = None, 0, None

    def turn(self, work, warm=False, last=None):
        """Post, watch and check one turn. All times are from the moment before the message is posted."""
        hub, name = self.bot.hub, f"{self.place}n{self.count}"
        self.count += 1
        if work == "file":
            picture(self.computer.root / f"pictures/{name}.png", name)
        if self.watch is None:
            # The person's first message opens the conversation, and with it the page.
            message = self.bot.say(f"bench-do {name} {work}")
            self.watch = Watch(hub, message["conversation_id"])
            self.wait_for_reply(message, work, 0, name)
            self.provider = self.played(name)["process"]
            time.sleep(QUIET)
            self.relay.take()
            return None
        since = len(self.watch.events)
        self.relay.take()
        posted = now()
        message = self.bot.say(f"bench-do {name} {work}")
        gone = self.lose_the_road(name) if work == "cut" else None
        run, done = self.wait_for_reply(message, work, since, name)
        model = self.played(name)
        kept, self.provider = model["process"] == self.provider, model["process"]
        requests, opened, up, down = [], 0, 0, 0

        def more():
            nonlocal opened, up, down
            found, new, sent, got = self.relay.take()
            requests.extend(found)
            opened, up, down = opened + new, up + sent, down + got

        time.sleep(QUIET)
        more()
        stored, last = None, last or LAST.get(work)
        if last:
            end = time.monotonic() + 10
            while (stored := self.answered(requests, last, name)) is None and time.monotonic() < end:
                time.sleep(.2)
                more()
            time.sleep(QUIET if stored else 0)
            more()
        if warm:
            return None
        found = self.numbers(work, name, posted, run, done, since, model, stored, requests, opened, up, down)
        found["count"]["kept_provider"] = int(kept)
        if gone:
            self.after_the_cut(found, gone, model, requests)
        return found

    def played(self, name):
        """The scripted model's own account of a turn."""
        path, end = self.computer.root / f"turns/{name}.json", time.monotonic() + 10
        while not path.exists():
            assert time.monotonic() < end, "the scripted model never ended the turn"
            time.sleep(.01)
        return json.loads(path.read_text())

    def lose_the_road(self, name):
        """(lost, back): the road is gone from one moment of the model's turn to another."""
        asked, end = self.computer.root / f"turns/{name}.asked", time.monotonic() + PATIENCE
        while not asked.exists() or not asked.read_text():
            assert time.monotonic() < end, "the model was never asked"
            time.sleep(.005)
        begin, moments = int(asked.read_text()), []
        try:
            for at, off in zip(script.CUT, (True, False), strict=True):
                time.sleep(max(0, begin / 1e9 + at / 1000 - time.monotonic()))
                link.cut(self.road, off)
                moments.append(now())
        finally:
            if len(moments) != 2:
                link.choose(self.road)
        return moments

    def after_the_cut(self, found, gone, model, requests):
        lost, back = gone
        # What was on its way when the road went still arrives, and the road is back a little before the command that
        # brings it back has ended.
        crossed = [row["path"] for row in requests if lost + 1e8 < row["arrived"] < back - 1e8]
        assert not crossed, f"the road was not cut: {crossed[:3]}"
        arrived = found.pop("arrived")
        waiting = [there for wrote, there in arrived if wrote <= back]
        found["times"]["catch_up"] = [(max(waiting) - back) / 1e6]
        found["times"]["away"] = [(back - lost) / 1e6]

    def wait_for_reply(self, message, work, since, name, patience=PATIENCE):
        """(run, when the finished reply was on the stream)."""
        hub, watch, wanted = self.bot.hub, self.watch, script.answer(work, name).strip()
        runs = lambda: hub.rows("SELECT a.id, a.state FROM attempts a JOIN jobs j ON j.id=a.job_id WHERE j.message_id=?",
                                message["id"])
        if not since:
            # The page opened after the person's message, perhaps after its reply too.
            end = time.monotonic() + PATIENCE
            while not any(run["state"] in ("completed", "done", "succeeded") for run in runs()):
                assert time.monotonic() < end, "the first turn never ended"
                time.sleep(.2)
            return None, None
        # An earlier reply can be sent once more, when something about it changed. The words are the same each turn.
        old = {data.get("id") for _, topic, data in watch.events[:since] if topic == "messages"}

        def reply():
            for at, topic, data in watch.events[since:]:
                body = data.get("message") if topic == "messages" and data.get("id") not in old else None
                if body and str(body.get("sender_id", "")).startswith("bot:") and (body.get("body") or "").strip() == wanted:
                    return at
            return None

        at = watch.until(reply, since, "the finished reply", patience)
        found = runs()
        assert len(found) == 1, f"{len(found)} runs for one message"
        return found[0]["id"], at

    def answered(self, requests, kind, name):
        """When the hub had answered the runner's upload of this kind. A picture must be this turn's, whole."""
        for request in requests:
            if kind_of(request) == kind and request["status"] in (200, 201, 204):
                if kind == "file":
                    if f"{name}.png" not in request["path"]:
                        continue
                    whole = (self.computer.root / f"pictures/{name}.png").read_bytes()
                    assert request["body"] == whole, "the hub was sent another picture"
                return request["answered"]
        return None

    def numbers(self, work, name, posted, run, done, since, model, stored, requests, opened, up, down):
        plan = [(what, detail) for _, what, detail in script.parts(work, name) if what != "picture"]
        assert len(model["stamps"]) == len(plan), "the scripted model did not play its whole turn"
        wrote = {}
        for (what, detail), (_, at) in zip(plan, model["stamps"], strict=True):
            wrote[what, int(detail[1][:4]) if what == "piece" else detail[0]] = at
        written = {number: at for (what, number), at in wrote.items() if what == "piece"}
        mine = [(at, data) for at, topic, data in self.watch.events[since:] if topic == "runs" and data.get("run_id") == run]
        steps = [(at, data["output"]) for at, data in mine if data.get("output")]
        begun = [at for at, data in mine if data.get("state") in ("leased", "running")]
        # The web app shows a turn as under way from either word, and from its first text at the latest.
        started = min(begun + [at for at, _ in steps])
        here, wrong_here = found_words((at, step["payload"].get("text") or "") for at, step in steps if step["kind"] == "delta")
        live = len(here)
        for at, step in steps:
            if step["kind"] == "message":  # a whole paragraph, which shows whatever of it had not come by itself
                for word in script.WORD.finditer(step["payload"].get("text") or ""):
                    here.setdefault(int(word[1]), at)
        for number in written:
            here.setdefault(number, done)  # the person first read it in the finished reply
        sent = sorted((row for row in requests if row["path"].endswith(f"/attempts/{run}/events") and row["status"] < 300),
                      key=lambda row: row["arrived"])
        there = {}
        for request in sent:
            for event in json.loads(request["body"])["events"]:
                if event["kind"] == "delta":
                    there.setdefault(event["seq"], (request["arrived"], event["payload"].get("text") or ""))
        there, _ = found_words(there[seq] for seq in sorted(there))
        # What the hub keeps is what every later reader gets.
        stored_rows = self.bot.hub.rows("SELECT seq, kind, payload FROM attempt_events WHERE attempt_id=? ORDER BY seq", run)
        kept, wrong_kept = found_words((0, json.loads(row["payload"]).get("text") or "") for row in stored_rows
                                       if row["kind"] == "delta")
        numbers = [row["seq"] for row in stored_rows]
        wrong = [line for bad, line in (
            (written.keys() - kept.keys(), f"{len(written.keys() - kept.keys())} pieces of text are not in the hub's database"),
            (wrong_kept, f"{wrong_kept} pieces are in the hub's database twice or out of order"),
            (wrong_here, f"{wrong_here} pieces reached the person twice or out of order"),
            (here.keys() - written.keys(), "text nobody wrote reached the person"),
            (numbers != list(range(1, len(numbers) + 1)), "the run's steps in the hub's database have gaps")) if bad]
        tools = [at for at, step in steps if step["kind"] == "tool"]
        calls = [at for (what, _), at in sorted(wrote.items(), key=lambda item: item[1]) if what in ("tool", "told", "hold", "burn")]
        if len(tools) != len(calls):
            wrong.append(f"{len(calls)} tool steps were written and {len(tools)} reached the person")
        ms = lambda later, earlier: (later - earlier) / 1e6
        times = dict(
            started=[ms(started, posted)], asked=[ms(model["asked"], posted)], first=[ms(here[min(written)], posted)],
            # What the model's own pace does not explain, so that turns of every kind compare.
            added=[ms(here[min(written)], posted) - ms(written[min(written)], model["asked"])],
            piece=[ms(here[number], at) for number, at in written.items()],
            piece_to_hub=[ms(there[number], at) for number, at in written.items() if number in there],
            tool=[ms(there_at, at) for there_at, at in zip(tools, calls)] if len(tools) == len(calls) else [],
            complete=[ms(done, posted)], ending=[ms(done, model["ended"])], model=[ms(model["ended"], model["asked"])],
            stored=[ms(stored, posted)] if stored else [])
        refused = [f"{row['status']} {row['method']} {row['path'][:90]}" for row in requests if row["status"] >= 400]
        routes = {}
        for row in requests:
            shown = re.sub(r"/(?:[0-9a-f]{8}-[0-9a-f-]{27}|[a-z]+_[0-9A-Za-z]{8,}|[0-9a-f]{16,})(?=/|$)", "/ID", row["path"].split("?")[0])
            routes[f"{row['method']} {shown}"] = routes.get(f"{row['method']} {shown}", 0) + 1
        return dict(times=times, count=dict(requests=len(requests), connections=opened, up_kb=up / 1000, down_kb=down / 1000,
                                            event_uploads=len(sent), not_live=len(written) - live, wrong=len(wrong)),
                    wrong=wrong, arrived=[(at, here[number]) for number, at in written.items()], refused=refused,
                    routes=routes, bodies=[(kind_of(row), row["body"]) for row in requests if row["body"]])


def takes_gzip(hub):
    """The hub's status for one request sent plain, and for the same request compressed and labelled so."""
    said = {}
    for name in ("plain", "gzip"):
        body = json.dumps(dict(title="Count the anvils", owner="human:ana")).encode()
        headers = {"Authorization": "Bearer " + hub.owner, "Content-Type": "application/json", "Idempotency-Key": "bench-" + name}
        if name == "gzip":
            body, headers["Content-Encoding"] = gzip.compress(body), "gzip"
        request = urllib.request.Request(hub.url + "/api/v2/tasks", method="POST", data=body, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=30) as answer:
                said[name] = answer.status
        except urllib.error.HTTPError as error:
            said[name] = error.code
    assert said["plain"] < 300, said
    return said


def main():
    worker, folder, out = int(sys.argv[1]), Path(sys.argv[2]).resolve(), Path(sys.argv[3])
    config = json.loads((HERE.parent / "bench.json").read_text())
    plan = config["tico"]
    builds = [dict(build, folder=folder / build["label"]) for build in config["builds"]]
    import real_hub  # it reads TICO_SOURCE and TICO_PYTHON as it is imported
    root = Path(tempfile.mkdtemp(prefix="acme-", dir=os.environ["RUNNER_TEMP"]))
    # A copy of its own, so that the probe can tell the scripted model from anything else written in Python.
    python = root / "scripted-model"
    shutil.copy(Path("/usr/bin/python3").resolve(), python)
    using = squeeze.methods()
    out.mkdir(parents=True, exist_ok=True)
    cpu = re.search(r"model name\s*: (.*)", Path("/proc/cpuinfo").read_text())
    rows, failed = [], 0
    keep = lambda: (out / f"worker-{worker}.json").write_text(json.dumps(rows, indent=1))
    print("worker", worker, cpu and cpu[1], os.cpu_count(), "processors", flush=True)
    link.build()
    company = real_hub.Company(root, builds[0]["folder"] / "runner", None)
    relay = Relay(company.hub)
    try:
        rows.append(dict(free_threaded(company.hub), worker=worker))
        roads = {}
        for road in WAYS:
            link.choose(road)
            roads[road] = link.check(road)
            print("road", road, {name: round(value, 2) for name, value in roads[road].items()}, flush=True)
        rows.append(dict(worker=worker, build="all", kind="road", roads=roads, takes_gzip=takes_gzip(company.hub),
                         cpu=cpu and cpu[1]))
        keep()
        link.choose("near")
        bots, others = {}, {}
        for build in builds:
            computer = computer_of(real_hub, company, build, python).enrol().start()
            bots[build["label"]] = computer, computer.bot(build["label"]), computer.bot(build["label"] + "-raw")
            others[build["label"]] = [computer.bot(f"{build['label']}-{index}")
                                      for index in range(OTHERS + 1 if "back" in plan["turns"] else 0)]
            # The transcript is off unless an owner turns it on, so only its size is of interest.
            revision = next(bot for bot in company.hub.call("GET", "bots") if bot["slug"] == build["label"] + "-raw")["revision"]
            company.hub.call("POST", f"bots/{build['label']}-raw/definition", dict(capture_stream="on", expected_revision=revision))
            first = Session(relay, computer, bots[build["label"]][1], "p")
            first.turn("short")
            first.watch.close()
            reported(company.hub, computer, build)
            assert computer.stop() == 0, "the runner did not stop cleanly"
        places = orders(len(builds))
        for number in range(plan["rounds"]):
            roads = list(WAYS)[::1 if (worker + number) % 2 else -1]
            for step, road in enumerate(roads):
                for place, index in enumerate(places[(worker + number * 2 + step) % len(places)]):
                    label = builds[index]["label"]
                    computer, bot, raw = bots[label]
                    began, first = time.monotonic(), len(rows)
                    where = dict(worker=worker, build=label, kind="tico", road=road, turn=number, place=place)
                    try:
                        link.choose(road)
                        seen = link.check(road)
                        computer.start()
                        session, bodies = Session(relay, computer, bot, f"r{number}{road}", road), []
                        session.turn("short")
                        session.turn("short", warm=True)
                        for work, count in plan["turns"].items():
                            if work == "cut" and not link.ROADS[road]:
                                continue  # nobody loses the way to a hub on the same machine
                            playing = [session] * count
                            if work == "back":
                                if link.ROADS[road]:
                                    continue  # starting a provider does not use the road
                                playing = [Session(relay, computer, one, f"b{number}x{index}")
                                           for index, one in enumerate(others[label])]
                                for index, one in enumerate(playing):
                                    one.turn("short")
                                    if index >= count:
                                        one.watch.close()
                                playing = playing[:count]
                            before, hub_before, mine = computer.mark(), hub_cpu(company.hub), []
                            for one in playing:
                                mine.append(one.turn("short" if work == "back" else work))
                                if work == "file" and not mine[-1]["times"]["stored"]:
                                    break  # this runner sends no file, and each wait for one is ten seconds
                            after, hub_after = computer.mark(), hub_cpu(company.hub)
                            used = after["cpu_ms"] + after["gone_ms"] - before["cpu_ms"] - before["gone_ms"]
                            for one in playing:
                                if one is not session:
                                    one.watch.close()
                            for one in mine:
                                bodies += one["bodies"]
                            rows.append(dict(
                                where, work=work, turns=len(mine), road_seen=seen, cpu_ms=used / len(mine),
                                hub_cpu_ms=(hub_after - hub_before) / len(mine), between=(before["at"], after["at"]),
                                times={name: [value for one in mine for value in one["times"][name]] for name in mine[0]["times"]},
                                counts={name: [one["count"][name] for one in mine] for name in mine[0]["count"]},
                                refused=[line for one in mine for line in one["refused"]],
                                wrong=[line for one in mine for line in one["wrong"]], routes=mine[0]["routes"]))
                            failed += bool(rows[-1]["wrong"])
                            keep()
                        session.watch.close()
                        if number == 0 and road == "near":
                            extra = Session(relay, computer, raw, "raw")
                            extra.turn("short")
                            bodies += extra.turn("tools", last="raw transcript")["bodies"]
                            extra.watch.close()
                        assert computer.stop() == 0, "the runner did not stop cleanly"
                        for row in rows[first:]:
                            begin, end = row["between"]
                            sizes_seen = [one for one in computer.samples if begin <= one["at"] <= end and "pss_kib" in one]
                            row["peak_pss_mib"] = max(one["pss_kib"] for one in sizes_seen) / 1024
                            row["peak_total_pss_mib"] = max(one["pss_kib"] + one["provider_pss_kib"] for one in sizes_seen) / 1024
                        if number == 0:
                            rows.append(dict(where, kind="bodies", sizes=squeeze.sizes(bodies, using)))
                    except Exception as error:
                        failed += 1
                        traceback.print_exc()
                        if computer.log.exists():
                            print(computer.log.read_text(errors="replace")[-3000:], flush=True)
                        rows.append(dict(where, failed=str(error)[:800] or repr(error)))
                        if computer.process is not None:
                            computer.kill()
                    keep()
                    shown = {row["work"]: round(statistics.median(row["times"]["first"])) for row in rows[first:] if "times" in row}
                    print(f"round {number} {road} {label} {time.monotonic() - began:.0f} s, first text p50 ms:", shown,
                          *(row["wrong"] for row in rows[first:] if row.get("wrong")), flush=True)
        failed += not still_free(company.hub)
    finally:
        company.close_computers()
        relay.close()
        company.hub.stop()
    raise SystemExit(1 if failed else 0)


if __name__ == "__main__":
    main()
