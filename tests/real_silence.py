#!/usr/bin/python3 -B
"""How a real runner gets its turns through a hub that goes silent, and how often it asks meanwhile.

    real_silence.py RUNNER

A proxy in front of the strict hub takes requests and never answers them, as a cut
network does to those on their way. Every turn then runs through three outages: a
short silence while its lease is renewed, a long silence, and a hub that refuses.
The limits are those of the released Rust runner, which gives a request ten seconds
and tries again at once or after 1 to 1.2 s, by turns. A turn must be through that soon after a lost
request, must not ask more often, and must not ask in an even beat, which would
bring many runners back in step. A try carries what the turn wrote since the last one,
so that the hub gets a turn that ended meanwhile in one upload."""
from collections import Counter, defaultdict
import json
from pathlib import Path
import statistics
import sys
import tempfile
import threading
import time

from faultlab import Hub, Lab, until
from real_network_faults import Broken, FAULTS, Proxy

# These carry a turn's result, one at a time.
RESULT = ("events", "complete")


class Mute(Broken):
    def do_GET(self):
        proxy, raw = self.server, self.body()
        path = self.path[8:].partition("?")[0]
        mode = proxy.mode
        if mode:
            with proxy.guard:
                proxy.asked.append((time.monotonic(), Hub.point(path), path.split("/")[1] if path.startswith("attempts/") else ""))
        if mode == "silent":
            # The answer never comes, also not once the hub speaks again.
            self.close_connection = True
            self.connection.recv(1)
            return None
        if mode == "refusing":
            return self.reply(503, b"<html>Bad gateway</html>", "text/html")
        if Hub.point(path) == "events":
            with proxy.guard:
                proxy.passed.append((path.split("/")[1], len(json.loads(raw)["events"])))
        return self.reply(*self.ask(raw))

    do_POST = do_PATCH = do_GET


def outage(hub, proxy, mode, wait, seconds, count, gap):
    """Start one turn in every place, take the hub away for a while and return what was asked in that time."""
    jobs = [hub.add(count, gap, lane) for lane in range(hub.places)]
    until(lambda: all(job.state == "running" for job in jobs), 60, lambda: f"not all turns started: {[job.state for job in jobs]}")
    time.sleep(wait)
    proxy.asked = []
    proxy.mode = mode
    time.sleep(seconds)
    proxy.passed = []
    proxy.mode, back = "", time.monotonic()
    ended = {}

    def all_done():
        for job in jobs:
            if job.state == "done":
                ended.setdefault(job.attempts[-1].id, time.monotonic())
        return len(ended) == len(jobs)

    until(all_done, 90, lambda: f"turns did not end: {[job.state for job in jobs]}")
    with proxy.guard:
        asked = list(proxy.asked)
    tries = defaultdict(list)
    for at, point, attempt in asked:
        if point in RESULT:
            tries[attempt].append(at)
    print(f"  {mode} for {seconds} s: {dict(sorted(Counter(point for _, point, _ in asked).items()))}", flush=True)
    return back, ended, tries, [after - before for row in tries.values() for before, after in zip(row, row[1:])]


def shown(values):
    return f"{min(values):.2f} to {max(values):.2f} s, median {statistics.median(values):.2f}"


def main():
    wrong = []

    def check(right, what):
        print(f"  {'ok' if right else 'FAIL'} {what}", flush=True)
        if not right:
            wrong.append(what)

    with tempfile.TemporaryDirectory(prefix="runner-silence-", dir="/tmp") as scratch:
        hub = Hub(lease=90)
        proxy = Proxy(hub, 0, 0, FAULTS)
        proxy.RequestHandlerClass, proxy.mode, proxy.asked, proxy.passed = Mute, "", [], []
        lab = Lab(sys.argv[1], Path(scratch) / "lab", hub, url=proxy.url)
        serving = threading.Thread(target=proxy.serve_forever, kwargs={"poll_interval": .05}, daemon=True)
        serving.start()
        try:
            lab.start()
            # A lease is renewed ten seconds after its claim, so that request is lost as well.
            _, ended, tries, _ = outage(hub, proxy, "silent", 7, 6, 65, .13)
            check(len(tries) == hub.places, "every turn lost a request in the short silence")
            check(any(point == "renew" for _, point, _ in proxy.asked), "a renewal was lost too")
            late = [ended[name] - row[0] for name, row in tries.items()]
            check(max(late) < 13.5, f"turns ended {shown(late)} after their first lost request")

            back, ended, tries, gaps = outage(hub, proxy, "silent", 2, 45, 40, .1)
            check(len(tries) == hub.places and min(gaps) > 9.8, f"a silent hub is asked again after {shown(gaps)}")
            check(max(map(len, tries.values())) <= 5, f"at most {max(map(len, tries.values()))} tries of a turn in 45 s")
            late = [at - back for at in ended.values()]
            check(max(late) < 12.5, f"turns ended {shown(late)} after the long silence")

            back, ended, tries, gaps = outage(hub, proxy, "refusing", 2, 20, 40, .1)
            check(len(tries) == hub.places and max(map(len, tries.values())) <= 28,
                  f"at most {max(map(len, tries.values()))} tries of a turn at a refusing hub, again after {shown(gaps)}")
            check(statistics.pstdev(gaps) > .035, f"the tries are spread by {statistics.pstdev(gaps):.3f} s")
            late = [at - back for at in ended.values()]
            check(max(late) < 5, f"turns ended {shown(late)} after the refusals")
            uploads = Counter(name for name, _ in proxy.passed)
            check(uploads == Counter(ended.keys()),
                  f"every turn that ended meanwhile came in one upload: {sorted(rows for _, rows in proxy.passed)} events")

            lab.check_prompts()
            lab.stop()
            lab.check_databases()
            check(not hub.violations, f"broken rules: {hub.violations[:10]}")
        except AssertionError as error:
            check(False, f"{error}\n{lab.said()}")
        finally:
            lab.close()
            proxy.shutdown()
            serving.join()
            proxy.server_close()
    if wrong:
        raise SystemExit(1)
    print("PASS")


if __name__ == "__main__":
    main()
