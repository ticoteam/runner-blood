#!/usr/bin/env python3
"""TEMPORARY. How long twenty waiting turns take to be given out by the real hub, 40 ms away, by how they are asked for.

No turn runs here: this is the hub and the road alone. `ways` are (asks open at once, turns in one answer). More than one
turn in an answer is a trial patch of the hub (`serve`), one ordinary claim after another in the same request."""
import cProfile
import http.client
import json
import os
from pathlib import Path
import pstats
import secrets
import statistics
import sys
import tempfile
import threading
import time

sys.dont_write_bytecode = True
WAY, COUNT = .020, 20
WAYS = [(1, 1)]


def serve():
    """The hub, with a note of every claim: its time, its own processor time, and its waits for the one writer."""
    from backend import fleet_runner_routes as routes, server, store
    from starlette.requests import Request
    book, lock, here = open(os.environ["LAB_BOOK"], "a", buffering=1), threading.Lock(), threading.local()
    acquire, release, claim = store.WriterGate.acquire, store.WriterGate.release, routes._claim
    writes, profile = [0], cProfile.Profile()

    def acquired(self):
        began = time.monotonic()
        acquire(self)
        self.since = time.monotonic()
        writes[0] += 1
        here.waited, here.writes = getattr(here, "waited", 0) + self.since - began, getattr(here, "writes", 0) + 1

    def released(self):
        here.held = getattr(here, "held", 0) + time.monotonic() - self.since
        release(self)

    given = [0]

    def claimed(request, body, deps):
        here.waited = here.held = here.writes = 0
        began, own = time.monotonic(), time.thread_time()
        turns = int(request.headers.get("lab-turns", 1))
        key, answers = request.headers.get("idempotency-key"), []
        for number in range(turns):
            headers = [pair for pair in request.scope["headers"] if pair[0] != b"idempotency-key"]
            answer = profile.runcall(claim, Request({**request.scope, "headers": [*headers, (b"idempotency-key", f"{key}{number}".encode())]}), body, deps)
            if not answer.get("attempt"):
                break
            answers.append(answer["attempt"])
        if answers:
            given[0] += 1
            if given[0] % 20 == 0:
                profile.dump_stats(os.environ["LAB_BOOK"] + ".profile")
        with lock:
            book.write(json.dumps(dict(turns=len(answers), ms=1000 * (time.monotonic() - began), own=1000 * (time.thread_time() - own),
                                       waited=1000 * here.waited, held=1000 * here.held, writes=here.writes, all_writes=writes[0])) + "\n")
        return {"attempt": answers[0] if answers else None, "more": answers[1:]}

    store.WriterGate.acquire, store.WriterGate.release, routes._claim = acquired, released, claimed
    server.main()


def cpu(hub):
    ticks = 0
    for path in Path("/proc").glob("[0-9]*/stat"):
        try:
            fields = path.read_text().rsplit(")", 1)[1].split()
        except OSError:
            continue
        if int(fields[3]) == hub.process.pid:
            ticks += sum(map(int, fields[11:15]))
    return ticks * 1000 / os.sysconf("SC_CLK_TCK")


def ask_for(hub, token, asks, turns, ramp=True):
    """[seconds until each turn was here], and how many requests that took. After an empty answer nobody asks again."""
    body = json.dumps(dict(next_run=True, busy_bots=[], busy_lanes=[], start_places=True))
    lock, found, sent, began, stop = threading.Condition(), {}, [0], time.monotonic(), [False]

    def one(place):
        line = http.client.HTTPConnection("127.0.0.1", hub.port, timeout=30)
        while True:
            with lock:
                # The next ask opens once a turn came, so a lone turn costs what it costs today.
                lock.wait_for(lambda: stop[0] or not ramp or len(found) >= place)
                if stop[0]:
                    return
                sent[0] += 1
            time.sleep(WAY)
            line.request("POST", "/api/v2/jobs/claim", body, {"Authorization": "Bearer " + token, "Content-Type": "application/json",
                                                              "Idempotency-Key": secrets.token_hex(12), "Lab-Turns": str(turns)})
            answer = line.getresponse()
            said = json.loads(answer.read())
            assert answer.status == 200, said
            time.sleep(WAY)
            got = [one["id"] for one in [said["attempt"], *said["more"]] if one]
            with lock:
                assert not found.keys() & set(got), "a turn was given out twice"
                found.update(dict.fromkeys(got, time.monotonic() - began))
                stop[0] = stop[0] or not got
                lock.notify_all()

    threads = [threading.Thread(target=one, args=(place,)) for place in range(asks)]
    [thread.start() for thread in threads]
    [thread.join() for thread in threads]
    return sorted(found.values()), sent[0]


def main(runner):
    import real_hub
    from real_hub import Company
    from real_hub_server import Hub, eventually
    import real_hub_server
    root = Path(tempfile.mkdtemp(prefix="acme-", dir=os.environ["RUNNER_TEMP"]))
    book = root / "book"
    plain = real_hub_server.subprocess.Popen

    def popen(words, **more):
        if "backend.server" in words:
            at = words.index("-m")
            words = [words[0], "-c", f"import sys; sys.path[:0] = ['.', {str(Path(__file__).parent)!r}]; import claims_lab; claims_lab.serve()", *words[at + 2:]]
            more["env"] = {**more["env"], "LAB_BOOK": str(book)}
        return plain(words, **more)

    real_hub_server.subprocess.Popen = popen
    company = Company(root, runner, None, False)
    hub, computer = company.hub, company.computer("lab").enrol()

    def quiet_start():
        kept = computer.settings()
        kept.update(claim_work=False, browser=False, clean_caches=False)
        computer.config.write_text(json.dumps(kept))
        with computer.log.open("ab") as log:
            computer.process = plain([computer.runner, "--config", computer.config, "run"], env=computer.env, cwd=computer.home,
                                     stdin=real_hub.subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
    token = computer.settings()["token"]
    bots = [computer.bot(f"b{number}") for number in range(COUNT)]
    quiet_start()

    def queue(count):
        for bot in bots[:count]:
            bot.say("lab")

    def settle():
        hub.change("UPDATE attempts SET state='expired', finished_at=coalesce(finished_at, lease_until) WHERE state IN ('leased','running')")
        hub.change("UPDATE jobs SET state='canceled' WHERE state NOT IN ('canceled','done','completed')")
        time.sleep(1)

    queue(COUNT)
    got = []
    def warm():
        got.extend(ask_for(hub, token, 1, 1)[0])
        return len(got) >= COUNT
    try:
        eventually(warm, 120, lambda: f"only {len(got)} turns came")
        settle()
        table = {}
        for turn in range(4):
            for count in (20,):
                for way in WAYS[turn % len(WAYS):] + WAYS[:turn % len(WAYS)]:
                    if count < 20 and way[1] > 1 and turn > 1:
                        continue
                    queue(count)
                    time.sleep(.5)
                    mark, used = book.stat().st_size, cpu(hub)
                    times, sent = ask_for(hub, token, *way)
                    used = cpu(hub) - used
                    assert len(times) == count, (way, count, len(times))
                    rows = [json.loads(line) for line in book.read_text()[mark:].splitlines()]
                    table.setdefault((count, way), []).append(dict(
                        first=1000 * times[0], mean=1000 * statistics.mean(times), last=1000 * times[-1], asks=sent, hub_cpu=used,
                        **{f"claim_{name}": statistics.mean(row[name] for row in rows if row["turns"]) for name in ("ms", "own", "waited", "held")},
                        empty_ms=statistics.mean([row["ms"] for row in rows if not row["turns"]] or [0]),
                        writes=sum(row["writes"] for row in rows)))
                    settle()
        for (count, way), rows in sorted(table.items()):
            print(count, "turns", way, len(rows), "x", json.dumps({name: round(statistics.median(row[name] for row in rows), 1) for name in rows[0]}), flush=True)
        for order in ("cumulative", "tottime"):
            pstats.Stats(str(book) + ".profile").sort_stats(order).print_stats(70)
        pstats.Stats(str(book) + ".profile").print_callers("method 'execute' of")
    except BaseException:
        print("\n".join(line[:300] for line in computer.log.read_text(errors="replace").splitlines()[-30:]))
        print(hub.tail(40))
        raise
    finally:
        company.close_computers()
        hub.stop()


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve())
