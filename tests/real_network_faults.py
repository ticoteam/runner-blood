#!/usr/bin/python3 -B
"""Put a proxy that breaks things between a real runner and a strict hub.

    real_network_faults.py RUNNER --reply-limits
    real_network_faults.py RUNNER [--seed N] [--seconds N] [--rate F] [--faults NAME,NAME] [--clock LIBRARY] [--known NAME,NAME]

The seed decides which request of each kind meets which fault, so a failure prints
the seed that gives the same plan. When the faults stop, every job must still end
exactly once, with every word in order. `--clock` names libfaketime, which moves
the runner's wall clock by hours in both directions while turns run."""
import argparse
from collections import Counter
from contextlib import closing
import http.client
from http.server import ThreadingHTTPServer
import json
import os
from pathlib import Path
import random
import socket
import sqlite3
import sys
import tempfile
import threading
import time

from faultlab import Exchange, Hub, Lab, MODEL_KEY, RUNNER_TOKEN, until

# before: the hub never sees the request. after: it does, and its answer is lost.
FAULTS = dict(reset_before=3, reset_after=4, stall_before=1, stall_after=2, half_close=2, cut_short=2, duplicate=4,
              error_before=2, limited=2, error_after=2, malformed_after=2, empty_after=1, oversized_after=1, drip=1)
CLOCK = ("+0", "-7200", "+3600", "+172800", "-86400", "+30", "-30", "+31536000")
LIMITS = {"jobs/claim": 128 * 1024 * 1024, "inputs": 32_000_000, "complete": 8_000_000}


class Proxy(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 256

    def __init__(self, hub, seed, rate, faults, handler=None):
        super().__init__(("127.0.0.1", 0), handler or Broken)
        self.hub, self.seed, self.rate, self.faults = hub, seed, rate, faults
        self.url = f"http://127.0.0.1:{self.server_port}"
        self.guard, self.seen, self.tally = threading.Lock(), Counter(), Counter()
        self.on = True

    def handle_error(self, request, client_address):
        """A peer that left is the point of this proxy, so only other errors count."""
        error = sys.exc_info()[1]
        if not isinstance(error, (OSError, http.client.HTTPException)):
            self.hub.wrong(f"the proxy failed: {error!r}")

    def choose(self, point):
        with self.guard:
            self.seen[point] += 1
            dice = random.Random(f"{self.seed}/{point}/{self.seen[point]}")
            if not self.on or dice.random() >= self.rate:
                return "", dice
            fault = dice.choices(list(self.faults), list(self.faults.values()))[0]
            self.tally[f"{fault} {point}"] += 1
            return fault, dice


class Broken(Exchange):
    def ask(self, raw):
        """One exchange with the hub, on a connection of its own."""
        link = http.client.HTTPConnection("127.0.0.1", self.server.hub.server_port, timeout=60)
        try:
            kept = {name: value for name, value in self.headers.items()
                    if name.lower() in ("authorization", "content-type", "idempotency-key")}
            link.request(self.command, self.path, raw, kept)
            answer = link.getresponse()
            return answer.status, answer.read()
        finally:
            link.close()

    def head(self, status, size):
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(size))
        self.end_headers()

    def padded(self, data, size, slow=False):
        """Valid JSON at exactly the requested wire size, with the answer at the end."""
        self.head(200, size)
        self.wfile.write(data[:1])
        left = size - len(data)
        chunk = b" " * (1024 * 1024)
        while left > 0:
            self.wfile.write(chunk[:left])
            left -= len(chunk)
            if slow:
                time.sleep(.25)
        self.wfile.write(data[1:])

    def do_GET(self):
        proxy, raw = self.server, self.body()
        point = Hub.point(self.path[8:].partition("?")[0])
        fault, dice = proxy.choose(point)
        # A live claim allows only ten seconds stalled.
        pause = dice.uniform(1, 14)
        if fault == "reset_before":
            return self.drop()
        if fault == "stall_before":
            time.sleep(pause)
            return self.drop()
        if fault == "error_before":
            return self.reply(dice.choice([500, 502, 503]), b"<html>Bad gateway</html>", "text/html")
        if fault == "limited":
            return self.reply(429, b'{"error":{"code":"rate_limited","detail":"Slow down"}}', Retry_After="2")
        if fault == "oversized_after" and point == "jobs/claim":
            # Overflow retires the key. Never lease work behind that response,
            # or hide an existing lease whose first reply was lost in transit.
            with proxy.hub.guard:
                replay = (point, self.headers.get("Idempotency-Key")) in proxy.hub.receipts
            if not replay:
                return self.padded(b'{"attempt":null}', LIMITS[point] + 1)
            fault = ""
        if fault == "duplicate":
            self.ask(raw)
        status, data = self.ask(raw)
        if fault == "reset_after":
            return self.drop()
        if fault == "stall_after":
            time.sleep(pause)
        if fault == "error_after":
            return self.reply(502, b"<html>Bad gateway</html>", "text/html")
        if fault == "malformed_after":
            return self.reply(200, dice.choice([b"<html>Sign in to this network</html>", b'{"ack_seq":', b"\xff\xfe{}", b"[1,2"]))
        if fault == "empty_after":
            return self.reply(200, b"")
        if fault == "oversized_after" and status == 200 and data.startswith(b"{") and len(data) > 2:
            limit = 36_000_000 if point == "runner-browser-commands" else LIMITS.get(point, 3_000_000)
            return self.padded(data, limit + 1)
        if fault in ("cut_short", "half_close"):
            self.head(status, len(data) + 1)
            self.wfile.write(data[:dice.randint(0, len(data))])
            self.close_connection = True
            if fault == "half_close":
                # This side is done and the other one is left open for a while.
                self.connection.shutdown(socket.SHUT_WR)
                time.sleep(3)
            return None
        if fault == "drip":
            self.head(status, len(data))
            for start in range(0, len(data), max(1, len(data) // 20)):
                self.wfile.write(data[start:start + max(1, len(data) // 20)])
                time.sleep(.05)
            return None
        return self.reply(status, data)

    do_POST = do_PATCH = do_GET


class Boundary(Broken):
    """Once per endpoint exceed the limit, then deliver the full permitted reply."""
    def do_GET(self):
        proxy, raw = self.server, self.body()
        path = self.path[8:].partition("?")[0]
        point = Hub.point(path)
        # Run a second lane through the stall and backoff without faulting
        # its own inputs or completion.
        companion = proxy.companion
        if point == "jobs/claim" and not companion.attempts:
            return self.reply(*self.ask(raw))
        if companion.attempts and path.startswith(f"attempts/{companion.attempts[0].id}/"):
            return self.reply(*self.ask(raw))
        if point == "jobs/claim" and not proxy.stalled:
            proxy.stalled = True
            proxy.stalled_key = self.headers.get("Idempotency-Key")
            began = time.monotonic()
            self.connection.settimeout(25)
            try:
                self.connection.recv(1)
            except ConnectionResetError:
                pass
            except socket.timeout:
                proxy.hub.wrong("a silent claim was still open after 25 seconds")
            proxy.stall_seconds = time.monotonic() - began
            self.close_connection = True
            return
        if point == "jobs/claim":
            with proxy.guard:
                calls = proxy.calls[point]
                number = len(calls) + 1
                if number <= 2:
                    calls.append((time.monotonic(), self.headers.get("Idempotency-Key")))
                    proxy.progress.append(len(companion.attempts[0].text))
            if number == 1:
                # A synthetic empty answer cannot strand a leased job when
                # the runner switches keys. Only the new key may get work.
                return self.padded(b'{"attempt":null}', LIMITS[point] + 1)
            if number == 2 and (not calls[1][1] or calls[1][1] == calls[0][1]):
                proxy.hub.wrong("oversized claim did not rotate its key")
                return self.reply(200, b'{"attempt":null}')
            status, data = self.ask(raw)
            leased = status == 200 and json.loads(data).get("attempt") is not None
            if number == 2 and leased:
                # Continuous progress beyond the old 15-second deadline.
                return self.padded(data, LIMITS[point], slow=True)
            if number == 2 or leased:
                proxy.hub.wrong("expected exactly one nonempty claim at the wire limit")
            return self.reply(status, data)
        status, data = self.ask(raw)
        if point not in LIMITS or status != 200:
            return self.reply(status, data)
        with proxy.guard:
            calls = proxy.calls[point]
            calls.append((time.monotonic(), self.headers.get("Idempotency-Key")))
            number = len(calls)
        if number == 1:
            return self.padded(data, LIMITS[point] + 1)
        if number == 2:
            # A real stop at the very end proves the runner decoded the input.
            if point == "inputs":
                data = b'{"messages":[],"stop":true}'
            return self.padded(data, LIMITS[point])
        return self.reply(status, data)

    do_POST = do_PATCH = do_GET


def reply_limits(runner, root):
    hub = Hub(lanes=2, places=2, lease=90)
    proxy = Proxy(hub, 0, 0, {}, Boundary)
    proxy.stalled, proxy.stall_seconds = False, 0
    proxy.calls = {point: [] for point in LIMITS}
    proxy.progress = []
    lab = Lab(runner, root, hub, url=proxy.url)
    serving = threading.Thread(target=proxy.serve_forever, kwargs={"poll_interval": .05}, daemon=True)
    serving.start()
    try:
        proxy.companion = hub.add(400, .1)
        job = hub.add(450, .1)
        lab.start()
        # The hub settles before sending its reply. Wait for the runner's own
        # durable receipt too, or a discarded completion would look successful.
        def synced():
            if hub.open:
                return False
            with closing(sqlite3.connect(f"file:{lab.state}/runner.sqlite?mode=ro", uri=True)) as db:
                return all(db.execute("SELECT phase FROM attempts WHERE id=?", (j.attempts[-1].id,)).fetchone() == ("synced",)
                           for j in (proxy.companion, job))

        until(synced, 150, lambda: f"{proxy.calls}, {hub.violations}, {lab.said()}")
        lab.stop()
        lab.check_prompts()
        assert not hub.violations, hub.violations
        assert 8 <= proxy.stall_seconds < 25, proxy.stall_seconds
        assert proxy.stalled_key and proxy.calls["jobs/claim"][0][1] == proxy.stalled_key
        assert proxy.progress[1] > proxy.progress[0], proxy.progress
        assert not hub.stranded and hub.settled == 2 and hub.outcomes == {"completed": 1, "interrupted": 1}, dict(hub.outcomes)
        assert Counter(row["job"] for row in lab.rows("prompt")) == {proxy.companion.id: 1, job.id: 1}
        for j, outcome in ((proxy.companion, "completed"), (job, "interrupted")):
            [attempt] = j.attempts
            assert attempt.started and attempt.completion["outcome"] == outcome, j.id
        log = lab.log.read_text(errors="replace")
        for point, calls in proxy.calls.items():
            assert len(calls) == 2, (point, calls, lab.said())
            (first, key), (second, replay) = calls
            assert 8 <= second - first < 60, f"{point} did not back off and retry in time: {calls}"
            if point == "jobs/claim":
                # Rotation must happen before the ordinary one-minute key expiry.
                assert replay and replay != key and second - first < 30, calls
            elif point == "complete":
                assert key and replay == key, (point, calls)
            route = point if point == "jobs/claim" else f"attempts/*/{point}"
            assert f"{route} reply exceeds {LIMITS[point]} bytes" in log, (point, lab.said())
        print("PASS same-key stall, new-key overflow, parallel delivery and at-limit claim, inputs and completion")
    finally:
        lab.close()
        proxy.shutdown()
        serving.join()
        proxy.server_close()


def run(runner, root, seed, seconds, rate, faults, clock):
    # The real hub's own lease. A failed renewal is only tried again ten seconds later, so a
    # shorter one runs out under these faults.
    hub = Hub(lease=90)
    proxy = Proxy(hub, seed, rate, faults)
    lab = Lab(runner, root, hub, url=proxy.url)
    serving = threading.Thread(target=proxy.serve_forever, kwargs={"poll_interval": .05}, daemon=True)
    serving.start()
    dice, found = random.Random(f"{seed}/work"), {}
    extra = {}
    if clock:
        offset = lab.root / "clock"
        offset.write_text("+0\n")
        extra = dict(LD_PRELOAD=clock, FAKETIME_TIMESTAMP_FILE=str(offset), FAKETIME_NO_CACHE="1",
                     DONT_FAKE_MONOTONIC="1", FAKETIME_DONT_FAKE_MONOTONIC="1")
    try:
        lab.start(**extra)
        end, jump, moves = time.monotonic() + seconds, time.monotonic() + 5, []
        while time.monotonic() < end:
            assert lab.process.poll() is None, f"the runner ended by itself with {lab.process.returncode}: {lab.said()}"
            while hub.waiting() < hub.places:
                hub.add(*((130, .3) if dice.random() < .08 else (dice.randint(3, 80), dice.uniform(.002, .05))))
            if clock and time.monotonic() >= jump:
                if not moves:
                    assert clock in Path(f"/proc/{lab.process.pid}/maps").read_text(), "the clock was never replaced"
                moves.append(dice.choice(CLOCK))
                offset.write_text(moves[-1] + "\n")
                jump = time.monotonic() + dice.uniform(2, 8)
            time.sleep(.1)
        proxy.on = False
        try:
            until(lambda: not hub.open, 180, lambda: "")
        except AssertionError:
            found["lost"] = [f"{job.id} is {job.state}: {[(a.id, a.state, a.last_seq) for a in job.attempts]}"
                             for job in list(hub.open.values())[:12]]
            found["lost"] += lab.about([a.id for job in hub.open.values() for a in job.attempts]) + [lab.said()]
        lab.check_prompts()
        lab.stop()
        lab.check_databases()
        found["rules"] = hub.violations
        found["secrets"] = lab.holding("-attempt-token", MODEL_KEY, RUNNER_TOKEN)
        found["orphans"] = [f"provider {pid} outlived a clean stop" for pid in lab.providers()]
        print(f"  {len(hub.jobs)} jobs, {dict(hub.outcomes)}, {sum(proxy.tally.values())} faults in {sum(proxy.seen.values())} "
              f"requests, {hub.counts['replayed']} answers from receipts, {len(hub.stranded)} claims lapsed unstarted, "
              f"{len(moves)} clock jumps", flush=True)
        kinds = Counter()
        for name, count in proxy.tally.items():
            kinds[name.split()[0]] += count
        print("  " + ", ".join(f"{name} {count}" for name, count in sorted(kinds.items())), flush=True)
        return {name: rows for name, rows in found.items() if rows}
    finally:
        lab.close()
        proxy.shutdown()
        serving.join()
        proxy.server_close()


def main():
    asked = argparse.ArgumentParser()
    asked.add_argument("runner")
    asked.add_argument("--reply-limits", action="store_true", help="only the deterministic live reply boundary cases")
    asked.add_argument("--seed", type=int, default=int.from_bytes(os.urandom(4), "big"))
    asked.add_argument("--seconds", type=int, default=120)
    asked.add_argument("--rate", type=float, default=.2)
    asked.add_argument("--faults", default=",".join(FAULTS), help="only these kinds")
    asked.add_argument("--clock", default="")
    asked.add_argument("--known", default="")
    args = asked.parse_args()
    print(f"seed {args.seed}", flush=True)
    with tempfile.TemporaryDirectory(prefix="runner-faults-", dir="/tmp") as scratch:
        if args.reply_limits:
            return reply_limits(args.runner, Path(scratch) / "lab")
        found = run(args.runner, Path(scratch) / "lab", args.seed, args.seconds, args.rate,
                    {name: FAULTS[name] for name in args.faults.split(",")}, args.clock)
    known = {name for name in args.known.split(",") if name}
    for name, rows in sorted(found.items()):
        print(f"{'KNOWN' if name in known else 'FAIL'} {name}: {len(rows)}")
        for row in rows[:40]:
            print("   ", row)
    gone, fresh = known - found.keys(), found.keys() - known
    if gone:
        print("These known failures did not happen, so take them out of --known:", *sorted(gone))
    if gone or fresh:
        print(f"Replay with --seed {args.seed} --seconds {args.seconds} --rate {args.rate} --faults {args.faults}")
        raise SystemExit(1)
    print("PASS")


if __name__ == "__main__":
    main()
