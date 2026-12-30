#!/usr/bin/python3 -B
"""Put a proxy that breaks things between a real runner and a strict hub.

    real_network_faults.py RUNNER [--seed N] [--seconds N] [--rate F] [--faults NAME,NAME] [--clock LIBRARY] [--known NAME,NAME]

The seed decides which request of each kind meets which fault, so a failure prints
the seed that gives the same plan. When the faults stop, every job must still end
exactly once, with every word in order. `--clock` names libfaketime, which moves
the runner's wall clock by hours in both directions while turns run."""
import argparse
from collections import Counter
import http.client
from http.server import ThreadingHTTPServer
import os
from pathlib import Path
import random
import socket
import sys
import tempfile
import threading
import time

from faultlab import Exchange, Hub, Lab, MODEL_KEY, RUNNER_TOKEN, until

# before: the hub never sees the request. after: it does, and its answer is lost.
FAULTS = dict(reset_before=3, reset_after=4, stall_before=1, stall_after=2, half_close=2, cut_short=2, duplicate=4,
              error_before=2, limited=2, error_after=2, malformed_after=2, empty_after=1, oversized_after=1, drip=1)
CLOCK = ("+0", "-7200", "+3600", "+172800", "-86400", "+30", "-30", "+31536000")


class Proxy(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 256

    def __init__(self, hub, seed, rate, faults):
        super().__init__(("127.0.0.1", 0), Broken)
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

    def do_GET(self):
        proxy, raw = self.server, self.body()
        point = Hub.point(self.path[8:].partition("?")[0])
        fault, dice = proxy.choose(point)
        # The runner's own deadline is about ten seconds, so some stalls outlast it.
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
            data = data[:-1] + b',"padding":"' + b"x" * 3_000_000 + b'"}'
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
    asked.add_argument("--seed", type=int, default=int.from_bytes(os.urandom(4), "big"))
    asked.add_argument("--seconds", type=int, default=120)
    asked.add_argument("--rate", type=float, default=.2)
    asked.add_argument("--faults", default=",".join(FAULTS), help="only these kinds")
    asked.add_argument("--clock", default="")
    asked.add_argument("--known", default="")
    args = asked.parse_args()
    print(f"seed {args.seed}", flush=True)
    with tempfile.TemporaryDirectory(prefix="runner-faults-", dir="/tmp") as scratch:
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
