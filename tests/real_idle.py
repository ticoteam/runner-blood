#!/usr/bin/env python3
"""What a runner with thirty bots asks and holds while nothing happens, and how fast it still acts.

    real_idle.py RUNNER [--reference] [--minute SECONDS] [CASE...]

The hub is the benchmark's, with sign-ins, credential imports and an event stream that can
break in the ways a real one does. `--reference` is for the Rust runner: it prints the same
numbers, and is held only to what both runners promise. TICO_SOURCE names its source folder."""
import argparse
from collections import Counter
import json
import os
from pathlib import Path
import resource
import statistics
import subprocess
import sys
import tempfile
import threading
import time

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "ci/bench"))
import hub as bench  # noqa: E402
import trial  # noqa: E402

LINUX = sys.platform == "linux"
POLLS = ("runner-logins", "runner-credential-imports", "runner-claude-logins", "config")
CASES = []


def case(function):
    CASES.append(function)
    return function


LINE = threading.local()


class Handler(bench.Handler):
    def setup(self):
        super().setup()
        # Each connection has its own thread.
        LINE.asked = 0

    def say(self, status, reply):
        LINE.asked += 1
        time.sleep(self.server.slow if "/attempts/" in self.path else 0)
        held = self.server.held
        if held and self.path.endswith("/runner-logins"):
            held.wait(20)
        super().say(status, reply)

    def stream(self, query):
        """Like the hub's: missed rows are replayed, and a comment line comes at least every fifteen seconds."""
        hub = self.server
        self.close_connection = True
        if hub.broken:
            return self.say(503, {})
        self.wfile.write(b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nConnection: close\r\n\r\n")
        after = query.partition("after=")[2].partition("&")[0]
        with hub.changed:
            hub.streams += 1
            head = len(hub.pushed)
        sent = min(head, int(after)) if after.isdigit() else head
        self.wfile.write(f"event: ready\ndata: {json.dumps(dict(after=sent, release='', seq=head))}\n\n".encode())
        while True:
            with hub.changed:
                if not (hub.over or hub.broken) and (hub.mute or len(hub.pushed) == sent):
                    hub.changed.wait(15)
                if hub.over or hub.broken:
                    return
                if hub.mute:
                    continue
                fresh = hub.pushed[sent:]
            lines = ""
            for _, what in fresh:
                sent += 1
                # The benchmark's own rows are the bots that have work.
                row = dict(kind="work", bots=what) if isinstance(what, list) else dict(kind=what, bots=[])
                lines += f"id: {sent}\nevent: runner\ndata: {json.dumps(row | dict(seq=sent))}\n\n"
            self.wfile.write((lines or ": keepalive\n\n").encode())

    do_GET = do_POST = do_PUT = bench.Handler.do_GET


class Hub(bench.Hub):
    def __init__(self, bots):
        super().__init__(bots)
        self.RequestHandlerClass = Handler
        self.logins, self.imports, self.answers = [], [], {}
        self.held, self.broken, self.mute, self.places = None, False, False, 64
        self.slow, self.carried = 0, {}

    def answer(self, path, query, body, token, key, seen):
        if path == "runners/heartbeat":
            status, reply = super().answer(path, query, body, token, key, seen)
            return status, reply | dict(turns_at_once=self.places)
        if path == "runner-logins":
            return 200, dict(logins=list(self.logins))
        if path == "runner-credential-imports":
            return 200, dict(imports=list(self.imports))
        if path == "runner-claude-logins":
            return 200, dict(refreshes=[], usage=[], plans=[])
        if path.startswith(("runner-logins/", "runner-credential-imports/")):
            name = path.split("/")[1]
            self.answers.setdefault(name, seen)
            self.logins = [row for row in self.logins if row["id"] != name]
            self.imports = [row for row in self.imports if row["id"] != name]
            return 200, dict(state=body.get("state", ""))
        if path.endswith("/events") and any(row["kind"] == "delta" for row in body["events"]):
            self.carried.setdefault(path.split("/")[1], LINE.asked)
        return super().answer(path, query, body, token, key, seen)

    def tell(self, kind):
        with self.changed:
            self.pushed.append((bench.now(), kind))
            self.changed.notify_all()

    def let(self, **state):
        with self.changed:
            for name, value in state.items():
                setattr(self, name, value)
            self.changed.notify_all()

    def ask(self, kind, name, tell=True):
        """A person asks for something. This computer refuses the switch at once, so its answer shows when it heard."""
        with self.lock:
            if kind == "logins":
                self.logins.append(dict(id=name, kind="switch", runtime="antigravity", profile=""))
            else:
                self.imports.append(dict(id=name, bot="bench00", env="PLAIN"))
        asked = bench.now()
        if tell:
            self.tell(kind)
        return asked

    def heard(self, name, asked, seconds):
        trial.until(lambda: name in self.answers, seconds, f"an answer about {name}")
        return (self.answers[name] - asked) / 1e6


trial.Hub = Hub


def asked_in(hub, seconds):
    before = Counter(hub.routes)
    time.sleep(seconds)
    return {name: count for name, count in sorted((Counter(hub.routes) - before).items())}


def polls(found):
    return {name: count for name, count in found.items() if name.split()[0] in POLLS}


# A runner may hide its files from its own user, so this part runs as root.
LIST_FILES = r"""
import json, os, sys
from collections import Counter
root, provider, kids = int(sys.argv[1]), sys.argv[2], {}
def read(path):
    try: return open(path).read()
    except OSError: return ''
for name in filter(str.isdigit, os.listdir('/proc')):
    text = read(f'/proc/{name}/stat')
    if text: kids.setdefault(int(text.rsplit(')', 1)[1].split()[1]), []).append(int(name))
states = {'01': 'connected', '08': 'closed by the hub', '0A': 'listening'}
queue, found = [root], Counter()
while queue:
    pid = queue.pop()
    try:
        if os.readlink(f'/proc/{pid}/exe') == provider: continue
        fds = os.listdir(f'/proc/{pid}/fd')
    except OSError: continue
    queue += kids.get(pid, [])
    tcp = {row.split()[9]: row.split() for row in read(f'/proc/{pid}/net/tcp').splitlines()[1:]}
    for fd in fds:
        try: what = os.readlink(f'/proc/{pid}/fd/{fd}')
        except OSError: continue
        if what.startswith('socket:'):
            row = tcp.get(what[8:-1])
            what = 'tcp ' + states.get(row[3], row[3]) if row else 'unix socket'
        elif what.startswith('/'):
            what = 'file ' + ('/dev/null' if what == '/dev/null' else os.path.basename(what).split('-')[0])
        found[what.split(':')[0]] += 1
print(json.dumps(found))
"""


def files(pid, provider):
    """What every descriptor of the runner's own processes is."""
    done = subprocess.run(["sudo", "-n", sys.executable, "-c", LIST_FILES, str(pid), str(provider)],
                          check=True, capture_output=True, text=True, timeout=30)
    return dict(sorted(json.loads(done.stdout).items()))


def show(name, value):
    print(f"  {name}: {json.dumps(value) if isinstance(value, dict) else value}", flush=True)


def secret(computer):
    folder = computer.root / "projects/secrets"
    folder.mkdir(mode=0o700, exist_ok=True)
    (folder / "bench00.env").write_text("PLAIN=plain-value\n")
    (folder / "bench00.env").chmod(0o600)


@case
def a_quiet_minute(test):
    """With the stream up nothing is asked that a hint would say."""
    with test.computer(30) as c:
        c.launch()
        c.settled()
        if LINUX:
            show("descriptors just after the start", files(c.process.pid, c.pi))
        # A new stream asks for everything once more, spread over half a minute.
        time.sleep(40)
        found = asked_in(c.hub, test.minute)
        rate = sum(found.values()) * 60 / test.minute
        show("requests", found)
        show("a minute", round(rate, 1))
        if LINUX:
            held = files(c.process.pid, c.pi)
            show("descriptors", held)
            show("in all", sum(held.values()))
            assert test.reference or sum(held.values()) <= 19, "more descriptors than the Rust runner holds"
        assert not polls(found), found
        assert rate <= 7, "too many requests for a runner with nothing to do"
        c.stop()


@case
def a_person_asks(test):
    """Fewer questions must not make an answer later: with the stream up, broken, silent and back."""
    with test.computer(30) as c:
        hub = c.hub
        secret(c)
        c.launch()
        c.settled()
        time.sleep(35)

        def times(name, tell, limit, rounds=5):
            for kind in ("logins", "credential_imports"):
                took = []
                for number in range(rounds):
                    # At another moment of any poll each time.
                    time.sleep(1.3 + number * .37)
                    row = f"{name}-{kind}-{number}".replace(" ", "-").replace("_", "-")
                    took.append(hub.heard(row, hub.ask(kind, row, tell), 60))
                show(f"{name}, {kind}, ms", [round(ms) for ms in took])
                assert statistics.median(took) <= limit and max(took) <= limit * 3, f"{name}: {kind} waited too long"

        times("stream up", True, 250)

        # What a bot may use changed.
        grants = "runner-credential-grants 200"
        before, asked = hub.routes[grants], bench.now()
        hub.tell("credentials")
        trial.until(lambda: hub.routes[grants] > before, 10, "a new look at the credentials")
        show("credentials looked at again, ms", round((bench.now() - asked) / 1e6))

        # The hint comes while an answer without the row is on its way.
        held = threading.Event()
        hub.held = held
        before = hub.routes["runner-logins 200"]
        hub.tell("logins")
        trial.until(lambda: hub.routes["runner-logins 200"] > before, 20, "the poll that is held")
        asked = hub.ask("logins", "crossed")
        time.sleep(.7)
        hub.held = None
        held.set()
        took = hub.heard("crossed", asked, 60)
        show("a hint that crossed an answer, ms", round(took))
        assert took < 3000

        hub.let(broken=True)
        asked = hub.ask("logins", "just-broken", tell=False)
        took = hub.heard("just-broken", asked, 60)
        show("just after the stream broke, ms", round(took))
        assert test.reference or took < 4000
        time.sleep(20)
        times("stream broken", False, 6500, 3)

        hub.let(broken=False)
        time.sleep(100)
        found = asked_in(hub, 20)
        show("requests once the stream is back", found)
        assert not polls(found), found
        times("stream back", True, 600, 2)

        # Open, but nothing arrives on it any more. Rust notices that after 90 seconds and then trusts the next stream
        # for as long, so it would answer much later here.
        if not test.reference:
            hub.let(mute=True)
            time.sleep(60)
            times("stream silent", False, 6500, 2)
        c.stop()
        assert not hub.errors, hub.errors[:3]


@case
def first_texts_at_once(test):
    """A turn's first text finds an open connection, also when every other turn has one on its way."""
    with test.computer(12, (100, 10_000_000, 0)) as c:
        c.launch()
        c.settled()
        ids = [f"w0t{number:02d}" for number in range(12)]
        c.hub.offer([bench.attempt(aid, bot, c.turns) for aid, bot in zip(ids, c.hub.bots, strict=True)])
        trial.until(lambda: all((c.turns / f"ready-{aid}").exists() for aid in ids), 60, "the providers", c.process)
        # A model thinks before it writes. The replies are slow only from here
        # on, so what the runner asked before could share one connection.
        time.sleep(1.5)
        c.hub.slow = .3
        c.go("w0")
        c.finished(ids, 60)
        show("requests before the first text on its connection", c.hub.carried)
        late = [aid for aid in ids if not c.hub.carried[aid]]
        assert test.reference or not late, f"the first text of {late} waited for a new connection"
        c.stop()


@case
def room_for_answers(test):
    """Turns that wait for the hub hold room for the answers that came, not for the longest there could be."""
    if not LINUX:
        return

    def own():
        status = Path(f"/proc/{c.process.pid}/status").read_text()
        return int(status.partition("RssAnon:")[2].split()[0])

    with test.computer(12, (100, 10_000_000, 0)) as c:
        c.launch()
        c.settled()
        before, most = own(), 0
        c.hub.slow = .3
        for wave in ("w0", "w1", "w2"):
            ids = [f"{wave}t{number:02d}" for number in range(12)]
            c.hub.offer([bench.attempt(aid, bot, c.turns) for aid, bot in zip(ids, c.hub.bots, strict=True)])
            c.go(wave)
            end = time.monotonic() + 60
            while not all(aid in c.hub.turns and c.hub.turns[aid]["completed"] for aid in ids):
                assert c.process.poll() is None, "the runner ended"
                assert time.monotonic() < end, "not every turn ended"
                most = max(most, own())
                time.sleep(.02)
        show("own memory before, at most and after, kB", dict(before=before, most=most, after=own()))
        # The longest answer is two million bytes, and twelve turns wait at once.
        assert test.reference or most - before < 8000, "each waiting turn holds room it does not use"
        c.stop()


@case
def files_of_thirty_turns(test):
    """What the descriptors of thirty turns at once are, and that they are gone afterwards."""
    if not LINUX:
        return
    with test.computer(30, (600, 10_000_000, 0)) as c:
        c.launch()
        c.settled()
        ids = c.wave("w0", 30)
        time.sleep(1.5)
        seen = [files(c.process.pid, c.pi) for _ in range(5)]
        most = max(seen, key=lambda row: sum(row.values()))
        show("descriptors", most)
        show("in all", sum(most.values()))
        assert test.reference or sum(most.values()) <= 189, "more descriptors than the Rust runner holds"
        c.finished(ids, 60)
        time.sleep(20)
        show("twenty seconds after the last turn", files(c.process.pid, c.pi))
        c.stop()


def crowd(test, turns, limit):
    """Every turn arrives whole when the runner may open no more than this many files."""
    with test.computer(turns, (200, 10_000_000, 0), limit=limit) as c:
        kept = json.loads(c.config.read_text())
        c.config.write_text(json.dumps(kept | dict(capacity=turns, capacity_auto=False)))
        c.hub.places = turns
        c.launch()
        c.settled(90)
        ids = [f"w0t{number:03d}" for number in range(turns)]
        c.hub.offer([bench.attempt(aid, bot, c.turns) for aid, bot in zip(ids, c.hub.bots, strict=True)])
        c.go("w0")
        most, end = {}, time.monotonic() + 240
        while not all(aid in c.hub.turns and c.hub.turns[aid]["completed"] for aid in ids):
            assert c.process.poll() is None, "the runner ended"
            assert time.monotonic() < end, "not every turn ended"
            if LINUX:
                now = files(c.process.pid, c.pi)
                most = max(most, now, key=lambda row: sum(row.values()))
            time.sleep(.5)
        ended = Counter(c.hub.turns[aid]["completion"]["outcome"] for aid in ids)
        show(f"{turns} turns at a limit of {limit}", dict(ended))
        if LINUX:
            show("most descriptors", most)
            show("in all", sum(most.values()))
        bad = [str(c.hub.turns[aid]["completion"])[:300] for aid in ids
               if c.hub.turns[aid]["completion"]["outcome"] != "completed"]
        if test.reference and bad:
            # The old runner holds nearly four files a turn and has none left for the last of 256 turns.
            show("turns it could not start, and one reason", [len(bad), bad[0]])
            return
        assert not bad, bad[:3]
        for aid in ids:
            bench.check(aid, c.hub.turns[aid], c.turns / f"stamps-{aid}", c.plan)
        c.stop()
        assert not c.hub.errors, c.hub.errors[:3]


@case
def sixty_four_turns_at_1024_files(test):
    """The most that a computer offers by itself."""
    crowd(test, 64, 1024)


@case
def two_hundred_fifty_six_turns_at_1024_files(test):
    """The most that a person can set."""
    crowd(test, 256, 1024)


@case
def far_too_few_files(test):
    """Turns that cannot be started are given an end, and the runner goes on afterwards."""
    with test.computer(64, (200, 10_000_000, 0), limit=150) as c:
        c.config.write_text(json.dumps(json.loads(c.config.read_text()) | dict(capacity=64, capacity_auto=False)))
        c.launch()
        c.settled(90)
        ids = [f"w0t{number:02d}" for number in range(64)]
        c.hub.offer([bench.attempt(aid, bot, c.turns) for aid, bot in zip(ids, c.hub.bots, strict=True)])
        c.go("w0")
        trial.until(lambda: all(aid in c.hub.turns and c.hub.turns[aid]["completed"] for aid in ids), 240,
                    "an end for every turn", c.process)
        show("64 turns at a limit of 150", dict(Counter(c.hub.turns[aid]["completion"]["outcome"] for aid in ids)))
        show("one reason", next((str(c.hub.turns[aid]["completion"])[:300] for aid in ids
                                 if c.hub.turns[aid]["completion"]["outcome"] != "completed"), "none was needed"))
        if test.reference:
            # The old runner keeps the files of every session that it ended a turn of, so the next turn has none.
            return
        later = c.wave("w1", 1)
        c.finished(later, 60)
        bench.check(later[0], c.hub.turns[later[0]], c.turns / f"stamps-{later[0]}", c.plan)
        c.stop()


class Test:
    def __init__(self, options, scratch):
        self.reference, self.minute, self.scratch = options.reference, options.minute, scratch
        self.runner = Path(options.runner).resolve()

    def computer(self, bots, plan=(20, 10_000_000, 0), limit=0):
        folder = Path(tempfile.mkdtemp(dir=self.scratch))
        if limit:
            (folder / "runner").write_text(f'#!/bin/sh\nulimit -n {limit}\nexec "{self.runner}" "$@"\n')
            (folder / "runner").chmod(0o700)
        else:
            (folder / "runner").symlink_to(self.runner)
        if self.reference:
            (folder / "source").symlink_to(Path(os.environ["TICO_SOURCE"]).resolve())
        kind = "rust" if self.reference else "blood"
        return trial.computer(dict(kind=kind, folder=folder, label="one"), bots, plan, self.scratch)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("runner")
    parser.add_argument("cases", nargs="*")
    parser.add_argument("--reference", action="store_true")
    parser.add_argument("--minute", type=int, default=60)
    options = parser.parse_args()
    # The hub stand-in shares this process with every connection to it.
    hard = resource.getrlimit(resource.RLIMIT_NOFILE)[1]
    resource.setrlimit(resource.RLIMIT_NOFILE, (8192 if hard == resource.RLIM_INFINITY else min(hard, 8192), hard))
    failed = []
    with tempfile.TemporaryDirectory(prefix="idle-", dir=os.environ.get("RUNNER_TEMP")) as scratch:
        scratch = Path(scratch).resolve()
        subprocess.run(["cc", "-O2", "-Wall", "-o", scratch / "pi", HERE.parent / "ci/bench/pi.c"], check=True)
        test = Test(options, scratch)
        for function in CASES:
            if options.cases and function.__name__ not in options.cases:
                continue
            print(function.__name__, flush=True)
            try:
                function(test)
                print("PASS", function.__name__, flush=True)
            except Exception as error:
                failed.append(function.__name__)
                print("FAIL", function.__name__, repr(error)[:1500], flush=True)
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
