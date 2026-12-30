"""TEMPORARY. Where the hub's time for live updates goes. Test side only: hubtrace.py puts these wrappers around Tico's
own functions as the hub starts, and Tico's files stay as they are.

Always: each round of reads for the open pages (`events.Rounds._round`), with its own processor time, and what the event
loop spends to build and send the frames. With HUB_PROFILE also a clock inside each round, which says whose time it was:
an area of the code (access to agents, to threads, ...) and a kind of work (database, JSON, or Python itself). That clock
costs time of its own, so its runs only say how the time divides."""
import collections
import hmac
import json
import os
import re
import sys
import threading
import time

own = time.thread_time_ns
here = threading.local()
last = {}  # what an access question was answered with the time before, by asker and question
SAME = threading.Lock()


class Account:
    """The processor time of one piece of work, by (area, kind). Only the innermost of both is charged."""

    def __init__(self):
        self.spent, self.calls, self.asked = collections.Counter(), collections.Counter(), collections.Counter()
        self.statements = collections.defaultdict(lambda: [0, 0])
        self.areas, self.kinds, self.at = ["rest"], ["python"], own()

    def charge(self):
        at = own()
        self.spent[self.areas[-1] + "|" + self.kinds[-1]] += at - self.at
        self.at = at

    def told(self):
        self.charge()
        top = sorted(self.statements.items(), key=lambda pair: -pair[1][1])[:25]
        return dict(spent=self.spent, calls=self.calls, asked=self.asked, statements=dict(top))


def inside(stack, name, work, count=None, answered=None):
    """`work`, with its time charged to `name` in the account of this thread, if it has one."""
    def run(*words, **more):
        book = getattr(here, "book", None)
        if book is None:
            return work(*words, **more)
        book.charge()
        getattr(book, stack).append(name)
        if count:
            book.calls[count] += 1
        try:
            found = work(*words, **more)
        finally:
            book.charge()
            getattr(book, stack).pop()
        if answered:
            book.areas.append("the measuring itself")
            answered(book, found, *words, **more)
            book.charge()
            book.areas.pop()
        return found
    run.__wrapped__ = work
    for word in ("__name__", "__qualname__", "__doc__", "__module__"):
        if hasattr(work, word):
            setattr(run, word, getattr(work, word))
    return run


def everywhere(old, new):
    """Put `new` where any of the hub's modules has `old` under a name of its own."""
    for name, module in list(sys.modules.items()):
        if name.split(".")[0] == "backend" and module is not None:
            for key, value in list(vars(module).items()):
                if value is old:
                    setattr(module, key, new)


def same(book, name, key, value):
    with SAME:
        book.asked[name] += 1
        book.asked[name + ", the same answer as before"] += last.get(key) == value
        last[key] = value


def bots_answered(book, found, c, viewer, slugs=None, *_, **__):
    who = str(getattr(viewer, "actor", ""))
    slugs = None if slugs is None else tuple(sorted(slugs))
    value = hash(tuple((slug, *levels.values()) for slug, levels in sorted(found.items())))
    same(book, "agents' levels, all at once" if slugs is None else "agents' levels, some", ("bots", who, slugs), value)
    book.asked["agents decided"] += len(found)


def threads_answered(book, found, c, v, ids):
    who = str(getattr(v, "actor", ""))
    for one in dict.fromkeys(ids):
        same(book, "threads decided", ("thread", who, one), one in found)


def profile(modules):
    """The areas. Each name is a function of Tico's code; one that is gone stops the hub, so nothing is missed in silence."""
    events, auth, teammate_access, threads, rooms, privacy, store = modules
    areas = {
        "access: agents": [(auth.Auth, "bot_accesses"), (teammate_access, "bot_levels", bots_answered), (rooms, "shared_member_bots")],
        "access: people and groups": [(teammate_access, name) for name in ("hidden", "unseen", "levels_many", "open_group_ids")]
        + [(teammate_access.Known, name) for name in ("message", "whole", "source", "prime", "strangers_of", "unseen_of", "seen", "member")],
        "access: threads": [(threads, "readable_ids", threads_answered), *((threads, name) for name in (
            "readable_sql", "thread_readable", "message_readable", "message_sql", "chain_only", "prime_owners")),
            (auth.Auth, "conversation"), (events._Viewer, "prime")],
        "access: tasks": [(auth.Auth, "task_sql"), (auth.Auth, "task_row")],
        "access: words and runs": [(privacy, name) for name in ("message_readable", "attempt_readable", "content_readable", "content_readable_rows")],
        "sign-in and standing": [(events.SignIn, "__call__"), (events.Standing, "__call__"), (events.Watch, "__call__")],
        "read the changes": [(events._Snapshot, "__init__"), (events._Snapshot, "changes"), (events, "_within_budget")],
        "build: tasks": [(events, "_tasks")], "build: messages": [(events, "_messages"), (events, "_event")], "build: runs": [(events, "_runs")],
        "build: agents": [(events, "_bots")], "build: threads": [(events, "_threads")], "build: needs you": [(events, "_needs_list")],
    }
    for area, places in areas.items():
        for owner, name, *answered in places:
            old = getattr(owner, name)
            new = inside("areas", area, old, name if name != "__call__" else owner.__name__, *answered)
            setattr(owner, name, new)
            if not isinstance(owner, type):
                everywhere(old, new)
    encode = store.encode
    everywhere(encode, inside("kinds", "json", encode, "encode"))
    json.loads, json.dumps = inside("kinds", "json", json.loads, "loads"), inside("kinds", "json", json.dumps, "dumps")

    pooled = store._pooled

    def timed(base):
        # With its flight recorder, as a server always has it, Tico has a cursor of its own that this one extends.
        kept = base.cursor_class
        body = {name: inside("kinds", "database", getattr(kept, name)) for name in ("fetchone", "fetchall", "fetchmany")}
        # Rows are read as they are asked for, so that is the database's time too.
        body["__iter__"] = lambda self: iter(self.fetchall()) if getattr(here, "book", None) else kept.__iter__(self)
        made = pooled(type(base.__name__, (base,), dict(cursor_class=type(kept.__name__, (kept,), body))))
        plain = made.execute

        def execute(self, statement, *words, **more):
            book = getattr(here, "book", None)
            if book is None:
                return plain(self, statement, *words, **more)
            book.charge()
            book.kinds.append("database")
            began = book.at
            try:
                return plain(self, statement, *words, **more)
            finally:
                book.charge()
                book.kinds.pop()
                book.calls["execute"] += 1
                row = book.statements[book.areas[-1] + ": " + re.sub(r"\s+", " ", re.sub(r"'[^']*'", "'.'", statement[:400]))[:110]]
                row[0] += 1
                row[1] += book.at - began
        made.execute = execute
        return made
    store._pooled = timed


class Stepped:
    """An awaitable whose own processor time on the event loop goes to `add`, without what runs while it waits."""

    def __init__(self, inner, add):
        self.inner, self.add = inner, add

    def __await__(self):
        steps, value, error = self.inner.__await__(), None, None
        while True:
            began = own()
            try:
                out = steps.send(value) if error is None else steps.throw(error)
            except StopIteration as over:
                return over.value
            finally:
                self.add(own() - began)
            value = error = None
            try:
                value = yield out
            except GeneratorExit:
                steps.close()
                raise
            except BaseException as problem:
                error = problem


def install(note):
    """Before the hub makes its app. `note(**words)` writes a line."""
    from backend import app, auth, events, rooms, store, task_privacy, teammate_access, threads  # noqa: F401 - app brings the rest
    profiled = bool(os.environ.get("HUB_PROFILE"))
    if profiled:
        profile((events, auth, teammate_access, threads, rooms, task_privacy, store))
    serve, frame, response = events.Rounds._round, events._frame, events.StreamingResponse
    frames = [0, 0]

    def round_(self, jobs):
        began, used = time.monotonic_ns(), own()
        book = here.book = Account() if profiled else None
        try:
            return serve(self, jobs)
        finally:
            here.book = None
            used = own() - used
            sent = [len(job.future.result()[0]) for job in jobs if job.future.done() and not job.future.cancelled() and job.future.exception() is None]
            note(kind="round", name="round", at=began, end=time.monotonic_ns(), own=used, pages=len(jobs), given=sum(map(bool, sent)),
                 events=sum(sent), book=book and book.told())

    def framed(*words, **more):
        began = own()
        try:
            return frame(*words, **more)
        finally:
            frames[0] += own() - began
            frames[1] += 1

    async def pages(inner):
        used = [0]

        def add(spent):
            used[0] += spent
        try:
            while True:
                used[0], frames[:] = 0, (0, 0)
                try:
                    item = await Stepped(inner.__anext__(), add)
                except StopAsyncIteration:
                    return
                note(kind="page", name="page", at=time.monotonic_ns(), own=used[0], size=len(item))
                yield item
        finally:
            await inner.aclose()

    def streaming(content, *words, **more):
        return response(pages(content) if content.__qualname__.startswith("events.") else content, *words, **more)

    events.Rounds._round, events._frame, events.StreamingResponse = round_, framed, streaming
    if profiled:
        inner = events._frame

        def noted(*words, **more):
            before = frames[0]
            try:
                return inner(*words, **more)
            finally:
                note(kind="frame", name="frame", at=time.monotonic_ns(), own=frames[0] - before)
        events._frame = noted
    people(auth)


def people(auth):
    """Sign in the made-up people of pings.py as a browser session behind a sign-in service does. The hub under test has
    no such service, and gives one person besides its owner a secret. Theirs is that secret and their number."""
    known, secret = auth.Auth.identity_from_local_owner_token, os.environ["TICO_LOCAL_OWNER_TOKEN"]

    def signed_in(self, c, token):
        start, _, number = str(token or "").rpartition("-")
        if not (number.isdigit() and hmac.compare_digest(start, secret)):
            return known(self, c, token)
        email = f"person{number}@acme.example"
        row = c.execute("SELECT id FROM humans WHERE lower(email)=?", (email,)).fetchone()
        return row and auth.Identity("human:" + row["id"], "human", email=email, via_proxy=True, direct_human=True)

    auth.Auth.identity_from_local_owner_token = signed_in


def summed(notes, since, until, messages):
    """The live updates between two moments, in all and per message. Milliseconds of processor time."""
    inside_ = [one for one in notes if since <= one["at"] <= until]
    of = lambda kind: [one for one in inside_ if one["kind"] == kind]
    total = lambda rows, name="own": sum(one[name] for one in rows)
    rounds, sent, sends, claims = of("round"), of("page"), of("send"), [one for one in of("job") if one["name"] == "_claim"]
    found = dict(messages=messages, rounds=len(rounds), reads=total(rounds, "pages"), reads_with_news=total(rounds, "given"), events=total(rounds, "events"),
                 read_ms=total(rounds) / 1e6, read_wall_ms=sum(one["end"] - one["at"] for one in rounds) / 1e6, writes_to_pages=len(sent),
                 loop_ms=total(sent) / 1e6, sent_kb=total(sent, "size") / 1000, send_ms=total(sends) / 1e6, claims=len(claims), claims_ms=total(claims) / 1e6,
                 claims_given=sum("finalize_claim_prompt" in one["parts"] for one in claims), frame_ms=total(of("frame")) / 1e6)
    if any(one.get("book") for one in rounds):
        for name in ("spent", "calls", "asked"):
            sums = collections.Counter()
            for one in rounds:
                sums.update(one["book"][name])
            found[name] = {key: value / 1e6 if name == "spent" else value for key, value in sums.most_common()}
        statements = collections.defaultdict(lambda: [0, 0])
        for one in rounds:
            for text, (count, spent) in one["book"]["statements"].items():
                statements[text][0] += count
                statements[text][1] += spent / 1e6
        found["statements"] = dict(sorted(statements.items(), key=lambda pair: -pair[1][1])[:25])
        found["elsewhere"] = collections.Counter()
        for one in of("job"):
            for key, value in ((one.get("book") or {}).get("calls") or {}).items():
                if key in ("bot_levels", "readable_ids", "readable_sql"):
                    found["elsewhere"][one["name"] + ": " + key] += value
    return found
