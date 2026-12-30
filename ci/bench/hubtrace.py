"""TEMPORARY. The hub with a note of all it does, and what it did in one burst of pings.

Every request, every job a thread took (its wait for a thread, its time, its own processor time, its wait for the one
writer and how long it held it), and the parts of a claim. `Trace` reads the notes and the kernel's count per thread."""
import collections
import json
import os
from pathlib import Path
import re
import threading
import time

BOOK = "HUB_TRACE_BOOK"
MS = 1e6


def serve():
    import asyncio
    import sys
    import anyio
    import anyio.to_thread
    from backend import execution, fleet_runner_routes, run_header, server, store
    book, lock, here = open(os.environ[BOOK], "a", buffering=1), threading.Lock(), threading.local()

    def note(**words):
        line = json.dumps(words) + "\n"
        with lock:
            book.write(line)

    acquire, release = store.WriterGate.acquire, store.WriterGate.release

    def acquired(self):
        began = time.monotonic_ns()
        acquire(self)
        self.since = time.monotonic_ns()
        here.waited = getattr(here, "waited", 0) + self.since - began

    def released(self):
        held = time.monotonic_ns() - self.since
        here.held, here.writes = getattr(here, "held", 0) + held, getattr(here, "writes", 0) + 1
        release(self)
        if getattr(here, "job", None) is None:
            note(kind="write", name=threading.current_thread().name, at=self.since, held=held)

    store.WriterGate.acquire, store.WriterGate.release = acquired, released

    def timed(work, name, asked):
        def run(*words, **more):
            here.waited = here.held = here.writes = 0
            here.job, here.parts = name, collections.defaultdict(lambda: [0, 0, 0])
            began, own = time.monotonic_ns(), time.thread_time_ns()
            try:
                return work(*words, **more)
            finally:
                ended = time.monotonic_ns()
                note(kind="job", name=name, asked=asked, at=began, end=ended, own=time.thread_time_ns() - own, waited=here.waited,
                     held=here.held, writes=here.writes, parts=here.parts)
                here.job = None
        return run

    def name_of(work):
        work = getattr(work, "func", work)
        work = getattr(work, "__wrapped__", work)
        return getattr(work, "__qualname__", type(work).__name__).replace(".<locals>", "")

    run_sync, to_thread = anyio.to_thread.run_sync, asyncio.to_thread

    def run_sync_noted(work, *words, **more):
        return run_sync(timed(work, name_of(work), time.monotonic_ns()), *words, **more)

    async def to_thread_noted(work, /, *words, **more):
        return await to_thread(timed(work, name_of(work), time.monotonic_ns()), *words, **more)

    anyio.to_thread.run_sync, asyncio.to_thread = run_sync_noted, to_thread_noted

    def part(owner, name):
        work = getattr(owner, name)

        def run(*words, **more):
            if getattr(here, "job", None) != "_claim":
                return work(*words, **more)
            began, own = time.monotonic_ns(), time.thread_time_ns()
            try:
                return work(*words, **more)
            finally:
                it = here.parts[name]
                it[0] += 1
                it[1] += time.monotonic_ns() - began
                it[2] += time.thread_time_ns() - own
        setattr(owner, name, run)

    for name in ("idle_claim", "plan_claim", "maintain", "claim", "finalize_claim_prompt"):
        part(execution.Execution, name)
    part(run_header, "build")
    part(store.Store, "mutate")

    if os.environ.get("HUB_APART"):
        apart(execution, fleet_runner_routes)
    from backend import app
    create = app.create_app

    def created(*words, **more):
        inner = create(*words, **more)
        call = type(inner).__call__

        async def outer(scope, receive, send):
            if scope["type"] != "http":
                return await call(inner, scope, receive, send)
            began, first = time.monotonic_ns(), [None]

            async def sent(message):
                if first[0] is None:
                    first[0] = time.monotonic_ns()
                await send(message)
            try:
                return await call(inner, scope, receive, sent)
            finally:
                note(kind="request", name=scope["method"] + " " + scope["path"], at=began, first=first[0], end=time.monotonic_ns())
        outer.state = inner.state
        return outer

    app.create_app = created
    print("hub trace: GIL", sys._is_gil_enabled(), sys.version, flush=True)
    server.main()


def apart(execution, routes):
    """Two claims of one computer at once never choose the same agent: the second passes over the agent whose turn the
    first is giving out. When nothing else waits it chooses as it does today."""
    lock, giving, here = threading.Lock(), {}, threading.local()
    pick, claim = execution.Execution._candidate, routes._claim

    def candidate(self, c, body, runner, job_id, people_only, failed, skip, assigned_runner, **more):
        mine = getattr(here, "mine", None)
        if job_id is not None or mine is None or more:
            return pick(self, c, body, runner, job_id, people_only, failed, skip, assigned_runner, **more)
        for turn in range(3):
            with lock:
                giving.pop(mine, None)
                others = [bot for rid, bot in giving.values() if rid == assigned_runner]
            ids = [row[0] for row in c.execute(f"SELECT id FROM jobs WHERE state='queued' AND bot_id IN ({','.join('?' * len(others))})", others)] if others else []
            row = pick(self, c, body, runner, job_id, people_only, failed, [*skip, *ids], assigned_runner)
            if row is None:
                return pick(self, c, body, runner, job_id, people_only, failed, skip, assigned_runner) if ids else None
            with lock:
                if turn == 2 or not any((assigned_runner, row["bot_id"]) == one for one in giving.values()):
                    giving[mine] = assigned_runner, row["bot_id"]
                    return row

    def claimed(*words):
        here.mine = object()
        try:
            return claim(*words)
        finally:
            with lock:
                giving.pop(here.mine, None)
            here.mine = None

    claimed.__qualname__ = "_claim"
    execution.Execution._candidate, routes._claim = candidate, claimed


def threads(pid):
    """{thread: (name, ns on a processor, ns ready but waiting for one)}."""
    found = {}
    for one in Path(f"/proc/{pid}/task").iterdir():
        try:
            ran, waited, _ = (one / "schedstat").read_text().split()
            found[one.name] = ((one / "comm").read_text().strip(), int(ran), int(waited))
        except (OSError, ValueError):
            pass
    return found


def children(pid):
    for path in Path("/proc").glob("[0-9]*/stat"):
        try:
            if int(path.read_text().rsplit(")", 1)[1].split()[1]) == pid:
                yield int(path.parent.name)
        except OSError:
            pass


class Trace:
    def __init__(self, hub):
        self.pids, self.book = [hub.process.pid, *children(hub.process.pid)], Path(hub.env[BOOK])
        self.at, self.samples, self.stop = self.book.stat().st_size, [], threading.Event()
        self.thread = threading.Thread(target=self.watch)
        self.thread.start()

    def watch(self):
        while True:
            self.samples.append((time.monotonic_ns(), [threads(pid) for pid in self.pids]))
            if self.stop.wait(.05):
                return

    def told(self, since, until, claims):
        """Print it: from the first message to the moment that the last turn was given out."""
        self.stop.set()
        self.thread.join()
        with self.book.open() as book:
            book.seek(self.at)
            notes = [json.loads(line) for line in book]
        span = (until - since) / MS
        print(f"    TRACE {span:.0f} ms, {claims} turns given out")
        before = max((one for one in self.samples if one[0] <= since), default=self.samples[0], key=lambda one: one[0])
        after = min((one for one in self.samples if one[0] >= until), default=self.samples[-1], key=lambda one: one[0])
        for number, pid in enumerate(self.pids):
            used = collections.defaultdict(lambda: [0, 0, 0])
            for tid, (name, ran, waited) in after[1][number].items():
                old = before[1][number].get(tid, (name, 0, 0))
                if ran > old[1]:
                    it = used["main" if tid == str(pid) else re.sub(r"[-_ ]*\d+$", "", name)]
                    it[0] += 1
                    it[1] += (ran - old[1]) / MS
                    it[2] += (waited - old[2]) / MS
            print(f"      process {number}: on a processor {sum(it[1] for it in used.values()):.0f} ms of {(after[0] - before[0]) / MS:.0f}; threads [count, ran, waited for one]",
                  {name: [it[0], round(it[1]), round(it[2])] for name, it in sorted(used.items(), key=lambda pair: -pair[1][1])[:9]})
        print("      in all, on a processor ms:", [round(sum(ran for _, ran, _ in self.samples[-1][1][number].values()) / MS - sum(ran for _, ran, _ in self.samples[0][1][number].values()) / MS) for number in range(len(self.pids))])
        inside = [one for one in notes if since <= one["at"] <= until]
        mean = lambda values: round(sum(values) / len(values) / MS, 1)
        groups = collections.defaultdict(list)
        for one in inside:
            groups[one["kind"], re.sub(r"/[0-9a-f-]{12,}|/[a-z]+_[0-9A-Za-z]+", "/*", one["name"])].append(one)
        for (kind, name), rows in sorted(groups.items(), key=lambda pair: (pair[0][0], -sum(one.get("own", one.get("end", one["at"]) - one["at"]) for one in pair[1])))[:60]:
            if kind == "job":
                print(f"      job {name[:60]} x{len(rows)}: for a thread {mean([one['at'] - one['asked'] for one in rows])}, ran {mean([one['end'] - one['at'] for one in rows])}, own {mean([one['own'] for one in rows])},"
                      f" for the writer {mean([one['waited'] for one in rows])}, held {mean([one['held'] for one in rows])}, writes {sum(one['writes'] for one in rows)}")
            elif kind == "write":
                print(f"      write by {name[:40]} x{len(rows)}: held {mean([one['held'] for one in rows])}")
            else:
                print(f"      request {name[:70]} x{len(rows)}: first byte {mean([(one['first'] or one['end']) - one['at'] for one in rows])}")
        parts = collections.defaultdict(list)
        given = [one for one in inside if one["kind"] == "job" and one["name"] == "_claim" and "finalize_claim_prompt" in one["parts"]]
        for one in given:
            for name, (count, wall, own) in one["parts"].items():
                parts[name].append((count, wall, own))
        print(f"      a claim that gave a turn x{len(given)}, wall/own ms:", {name: f"{mean([one[1] for one in rows])}/{mean([one[2] for one in rows])} x{sum(one[0] for one in rows)}" for name, rows in parts.items()}, flush=True)
