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
    from backend import execution, run_header, server, store
    import livetrace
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
            book = livetrace.here.book = livetrace.Account() if os.environ.get("HUB_PROFILE") else None
            here.job, here.parts = name, collections.defaultdict(lambda: [0, 0, 0])
            began, own = time.monotonic_ns(), time.thread_time_ns()
            try:
                return work(*words, **more)
            finally:
                ended = time.monotonic_ns()
                note(kind="job", name=name, asked=asked, at=began, end=ended, own=time.thread_time_ns() - own, waited=here.waited,
                     held=here.held, writes=here.writes, parts=here.parts, book=book and dict(calls=book.calls))
                here.job = livetrace.here.book = None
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

    livetrace.install(note)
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
                if scope["path"] != "/api/v2/events":
                    return await send(message)
                used = []
                await livetrace.Stepped(send(message), used.append)
                note(kind="send", name="send", at=time.monotonic_ns(), own=sum(used))
            try:
                return await call(inner, scope, receive, sent)
            finally:
                note(kind="request", name=scope["method"] + " " + scope["path"], at=began, first=first[0], end=time.monotonic_ns())
        outer.state = inner.state
        return outer

    app.create_app = created
    print("hub trace: GIL", sys._is_gil_enabled(), sys.version, flush=True)
    server.main()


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
            if self.stop.wait(.25):
                return

    def told(self, since, until, messages):
        """The live updates from the first message to the last finished answer, and what each of the hub's threads used."""
        self.stop.set()
        self.thread.join()
        with self.book.open() as book:
            book.seek(self.at)
            notes = [json.loads(line) for line in book]
        import livetrace
        found = livetrace.summed(notes, since, until, messages)
        before = max((one for one in self.samples if one[0] <= since), default=self.samples[0], key=lambda one: one[0])
        after = min((one for one in self.samples if one[0] >= until), default=self.samples[-1], key=lambda one: one[0])
        used = collections.Counter()
        for number, pid in enumerate(self.pids):
            for tid, (name, ran, _) in after[1][number].items():
                name = "event loop" if tid == str(pid) else re.sub(r"[-_ ]*\d+$", "", name)
                used[(f"process {number}: " if number else "") + name] += (ran - before[1][number].get(tid, (name, 0, 0))[1]) / MS
        jobs = collections.defaultdict(lambda: [0, 0])
        for one in notes:
            if one["kind"] == "job" and since <= one["at"] <= until:
                jobs[one["name"]][0] += 1
                jobs[one["name"]][1] += one["own"] / MS
        return found | dict(threads=dict(used.most_common(12)), jobs=dict(sorted(jobs.items(), key=lambda pair: -pair[1][1])[:15]))
