"""The hub stand-in: one plain HTTP server on loopback, the same for every runner.

It hands out turns, keeps what arrives and when, and judges nothing while a
runner is being measured. `check` reads the record afterwards. The answers have
the shapes recorded in Tico's contracts/runner/fixtures."""
from collections import Counter
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import itertools
import json
import math
import struct
import sys
import threading
import time

RUNNER, TOKEN, KEY = "bench-runner", "bench-runner-token", "bench-openrouter-key"
WIDTH = 13
LONG_AGO = "2026-01-01T00:00:00.000000Z"
now = time.monotonic_ns


def settings(bot):
    return dict(name=bot, runtime="pi", harness="pi", model="kimi-k3", status="active", repo_access_mode="own",
                max_run_minutes=1440)


def attempt(aid, bot, folder):
    """One person's message, in a conversation of its own."""
    talk = f"talk-{aid}-{bot}"
    message = dict(id=f"message-{aid}", conversation_id=talk, kind="say", body=f"bench-turn {aid} dir={folder}",
                   from_actor="human:ana", sender_id="human:ana", to_actor=f"bot:{bot}", recipient_id=f"bot:{bot}",
                   refs=dict(rule="person_message"), seq=1, public=0, restricted=0, revision=0,
                   created=LONG_AGO, created_at=LONG_AGO)
    room = dict(id=talk, kind="chat", scope="personal", room_key=bot, root_id=talk, path=f"/{talk}/",
                audience_class="private", owner_id="human:ana", owner_actor="human:ana",
                participants=["human:ana", f"bot:{bot}"], subject=f"Chat with {bot}", last_seq=1, created_at=LONG_AGO)
    return dict(id=aid, bot=bot, job_id=f"job-{aid}", token=f"turn-{aid}", lane="main", generation=1,
                session_epoch=0, session_fence=0, bot_session_epoch=0, lease_seconds=120,
                start_reserved=True, start_reservation_seconds=180, credential_vault=True, hub_mcp=False,
                local_model_keys_only=True, principal="human:ana", config=settings(bot), conversation=room,
                history=[message], message=message, notes=[], worktrees=[], task=None, recovery=None, routine=None,
                task_context=dict(meetings=[], pages=[]), mailbox_levels={}, onboarding="", deferred="")


class Hub(ThreadingHTTPServer):
    request_queue_size = 256
    daemon_threads = True

    def __init__(self, bots):
        super().__init__(("127.0.0.1", 0), Handler)
        self.bots, self.url = bots, f"http://127.0.0.1:{self.server_port}"
        self.lock, self.changed = threading.Lock(), threading.Condition()
        self.waiting, self.turns, self.errors = [], {}, []
        self.pushed, self.over = [], False
        self.beats, self.claims, self.streams = [], [], 0
        self.ready_bots, self.newest = {}, {}
        self.routes, self.served = Counter(), []
        threading.Thread(target=self.serve_forever, args=(.05,), daemon=True).start()

    def handle_error(self, request, address):
        # A runner that was killed leaves connections half used. That is no fault.
        error = sys.exc_info()[1]
        if not isinstance(error, OSError):
            self.errors.append(repr(error))

    def reported(self, bot):
        return (self.ready_bots.get(bot) or {}).get("ready") is True

    def offer(self, turns):
        """Queue turns and say so on the event stream, as the hub does."""
        with self.lock:
            self.waiting += turns
        with self.changed:
            self.pushed.append((now(), [turn["bot"] for turn in turns]))
            self.changed.notify_all()

    def close(self):
        with self.changed:
            self.over = True
            self.changed.notify_all()
        self.shutdown()
        self.server_close()

    def answer(self, path, query, body, token, key, seen):
        """A status and a body. The caller holds the lock."""
        if token.startswith("turn-"):
            if path == "credential-runtime":
                return 200, dict(credentials=[dict(id=1, name="OpenRouter", env="OPENROUTER_API_KEY", value=KEY)])
            return 404, dict(detail="Not found")
        if path == "jobs/claim":
            self.claims.append(seen)
            # Like the real hub, it gives out no turn of a bot that this
            # computer has not yet reported ready (readiness_unknown). What a
            # computer reported before a restart still counts.
            if not self.waiting or not self.reported(self.waiting[0]["bot"]):
                return 200, dict(attempt=None)
            given = self.waiting.pop(0)
            self.turns[given["id"]] = dict(bot=given["bot"], asked=seen, claimed=now(), events=[], uploads=0, again=0,
                                           last=0, started=0, completed=0, completion=None, asks=[])
            self.newest[given["bot"]] = given["id"]
            return 200, dict(attempt=given)
        if path == "runners/heartbeat":
            self.beats.append(seen)
            held = [turn["bot"] for turn in self.waiting if not self.reported(turn["bot"])]
            self.ready_bots = (body.get("readiness") or {}).get("bots") or self.ready_bots
            freed = [bot for bot in held if self.reported(bot)]
            if freed:
                with self.changed:
                    self.pushed.append((now(), freed))
                    self.changed.notify_all()
            return 200, dict(turns_at_once=64, start_places=True, browser_exit=False, browser_exit_bots=[],
                             performance=True, runtime_credential_source=True, subscription_accounts=True,
                             subscription_usage_models=True, subscription_usage_sources=True, worktree_actions=[],
                             worktree_record_stamp=True, server_time=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
        if path == "runners/assignments":
            return 200, [] if "burst" in query else [
                dict(bot=bot, runner_id=RUNNER, generation=1, config=settings(bot)) for bot in self.bots]
        if path == "runner-credential-grants":
            return 200, dict(bots={bot: ["OPENROUTER_API_KEY"] for bot in self.bots})
        fixed = {"config": {}, "runners/eligible": [], "runners/me/repositories": [], "runners/me/worktrees": [],
                 "runners/desired": dict(version="0.5.4", features={}), "runners/performance": {},
                 "runners/idle-load": {}, "runners/importers": [], "github/token": dict(configured=False),
                 "runner-logins": dict(logins=[]), "runner-credential-imports": dict(imports=[]),
                 "runner-subscription-refreshes": dict(refreshes=[]), "runner-credential-migration": dict(bots=[])}
        if path in fixed:
            return 200, fixed[path]
        parts = path.split("/")
        if parts[0] != "attempts" or len(parts) < 3 or parts[1] not in self.turns:
            return 404, dict(detail="Not found")
        turn, action = self.turns[parts[1]], "/".join(parts[2:])
        if action == "events":
            rows, first = body["events"], body["events"][0]["seq"]
            assert key == f"events:{parts[1]}:{first}:{rows[-1]['seq']}", "an upload under the wrong key"
            assert first <= turn["last"] + 1, "a gap between uploads"
            assert [row["seq"] for row in rows] == list(range(first, first + len(rows))), "a gap inside an upload"
            turn["uploads"] += 1
            new = [row for row in rows if row["seq"] > turn["last"]]
            turn["again"] += len(rows) - len(new)
            turn["events"] += [(seen, row["kind"], row["payload"]) for row in new]
            turn["last"] = max(turn["last"], rows[-1]["seq"])
            return 200, dict(ack_seq=turn["last"], historical=False)
        if action == "complete":
            if not turn["completed"]:
                turn["completed"], turn["completion"] = seen, body
            return 200, dict(attempt_id=parts[1], outcome=body.get("outcome"))
        if action == "started":
            turn["started"] = turn["started"] or seen
            return 200, dict(started=True)
        known = {"start-place": dict(reserved=True, start_until=LONG_AGO), "renew": dict(lease_seconds=120),
                 "inputs": dict(messages=[], stop=False), "goal": {}, "skills": dict(skills=[]),
                 "diagnostics": {}, "thread": {}, "skills/receipt": {}}
        return (200, known[action]) if action in known else (404, dict(detail="Not found"))


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    disable_nagle_algorithm = True
    timeout = 300

    def log_message(self, *args):
        pass

    def do_GET(self):
        raw = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        seen, hub = now(), self.server
        path, _, query = self.path.partition("?")
        if path == "/ping":
            return self.say(200, {})
        assert path.startswith("/api/v2/"), path
        path = path[8:]
        if path == "runners/me/events":
            return self.stream(query)
        body = json.loads(raw) if raw else {}
        if "wait=" in query:
            # A command poll is held open and ends empty.
            end = time.monotonic() + min(25, int(query.partition("wait=")[2].partition("&")[0] or 0))
            with hub.changed:
                while not hub.over and time.monotonic() < end:
                    hub.changed.wait(max(0, end - time.monotonic()))
            hub.routes[path + " 200"] += 1
            return self.say(200, dict(commands=[]))
        token = self.headers.get("Authorization", "").removeprefix("Bearer ")
        route = "/".join("ID" if i == 1 and path.startswith("attempts/") else part
                         for i, part in enumerate(path.split("/")))
        with hub.lock:
            try:
                status, reply = hub.answer(path, query, body, token, self.headers.get("Idempotency-Key"), seen)
            except Exception as error:
                hub.errors.append(f"{path}: {error!r}")
                raise
            hub.routes[f"{route} {status}"] += 1
            # Whose turn a request serves. A GitHub token is asked for by bot.
            about = (path.split("/")[1] if route.startswith("attempts/") else token.removeprefix("turn-")
                     if token.startswith("turn-") else hub.newest.get(body.get("bot")) if path == "github/token" else None)
            turn = hub.turns.get(about)
        self.say(status, reply)
        ended = now()
        hub.served.append((seen, ended - seen))
        if turn and route != "attempts/ID/events":
            turn["asks"].append((route, seen, ended))

    do_POST = do_GET
    do_PUT = do_GET

    def say(self, status, reply):
        data = json.dumps(reply, separators=(",", ":")).encode()
        head = f"HTTP/1.1 {status} OK\r\nContent-Type: application/json\r\nContent-Length: {len(data)}\r\n\r\n"
        self.wfile.write(head.encode() + data)

    def stream(self, query):
        """Events as they happen, and a comment line while there are none."""
        hub = self.server
        self.close_connection = True
        self.wfile.write(b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\n"
                         b"Cache-Control: no-cache\r\nConnection: close\r\n\r\n")
        after = query.partition("after=")[2].partition("&")[0]
        with hub.changed:
            hub.streams += 1
            head = len(hub.pushed)
        sent = min(head, int(after)) if after.isdigit() else head
        ready = json.dumps(dict(after=sent, release="", seq=head))
        self.wfile.write(f"event: ready\ndata: {ready}\n\n".encode())
        while True:
            with hub.changed:
                if not hub.over and len(hub.pushed) == sent:
                    hub.changed.wait(15)
                if hub.over:
                    return
                fresh = hub.pushed[sent:]
            lines = ""
            for _, bots in fresh:
                sent += 1
                lines += f"id: {sent}\nevent: runner\ndata: {json.dumps(dict(bots=bots, kind='work', seq=sent))}\n\n"
            self.wfile.write((lines or ": keep-alive\n\n").encode())


def rank(values, percent):
    """The nearest-rank percentile."""
    return sorted(values)[max(0, math.ceil(len(values) * percent / 100) - 1)]


def pieces(aid, count):
    return [f"{aid:<6}/{i:05d}." for i in range(count)]


ADMISSION = ("github/token", "attempts/ID/start-place")


def admission(asks, begin, end):
    """How many token and start-place requests a turn made between two moments, and how many milliseconds passed
    with one of them open and no other request of that turn: the wait that is theirs alone."""
    inside = [(route in ADMISSION, max(a, begin), min(b, end)) for route, a, b in asks if a < end and b > begin]
    edges, alone = sorted({edge for _, a, b in inside for edge in (a, b)}), 0
    for a, b in itertools.pairwise(edges):
        open_now = [mine for mine, start, stop in inside if start <= a and stop >= b]
        if open_now and all(open_now):
            alone += b - a
    return sum(mine for mine, _, _ in inside), alone / 1e6


def check(aid, turn, path, plan):
    """Everything the provider wrote arrived once, in order, and the turn ended with its answer. Then: when."""
    fragments, interval, every = plan
    raw = path.read_bytes()
    stamps = struct.unpack(f"{len(raw) // 8}q", raw)
    entered, prompted, began, last, blocked, cpu = stamps[:6]
    tools = (fragments - 1) // every if every else 0
    sent, controls = stamps[6:6 + fragments], stamps[6 + fragments:]
    assert len(controls) == 2 * tools, "the stand-in's own record is short"
    text, arrived, seen_tools = "", [], []
    for at, kind, payload in turn["events"]:
        if kind == "delta":
            text += payload["text"]
            arrived += [at] * (len(text) // WIDTH - len(arrived))
        elif kind == "tool":
            seen_tools.append((at, len(text), payload["name"], payload["phase"]))
    want = pieces(aid, fragments)
    assert text == "".join(want), f"{aid}: the streamed text differs from what was written"
    expected = [((step + 1) * every * WIDTH, f"read_{step}", f"tool_execution_{phase}")
                for step in range(tools) for phase in ("start", "end")]
    assert [row[1:] for row in seen_tools] == expected, f"{aid}: a tool event is missing or out of place"
    answer, done = "".join(want[tools * every:] if every else want), turn["completion"]
    assert done["outcome"] == "completed", f"{aid}: ended {done['outcome']}: {str(done)[:600]}"
    assert done["text"] == answer, f"{aid}: the answer is not the last message"
    assert done["last_seq"] == turn["last"] and turn["started"], f"{aid}: completed before its last event"
    due = [began + i * interval + (interval * 3 // 4 if every and i and i % every == 0 else 0) for i in range(fragments)]

    def ms(ends, starts):
        return [(end - start) / 1e6 for start, end in zip(starts, ends, strict=True)]

    delays = ms(arrived, sent) + ms([row[0] for row in seen_tools], controls)
    assert min(delays) >= 0, f"{aid}: something arrived before it was written"
    asked, alone = admission(turn["asks"], turn["claimed"], entered)
    return dict(spawn=(entered - turn["claimed"]) / 1e6, asked=asked,
                spawn_alone=(entered - turn["claimed"]) / 1e6 - alone, prompt=(prompted - turn["claimed"]) / 1e6,
                first=delays[0], text=delays[:fragments], tool=delays[fragments:],
                ending=(turn["completed"] - last) / 1e6, late=ms(sent, due), blocked=blocked / 1e6,
                began=began, last=last, provider_cpu=cpu / 1e6, uploads=turn["uploads"], again=turn["again"])


def ping(port):
    """A bystander: how long the hub takes to answer a request that asks for nothing."""
    link, times, stop = http.client.HTTPConnection("127.0.0.1", port, timeout=30), [], threading.Event()
    threading.Thread(target=lambda: (sys.stdin.read(), stop.set()), daemon=True).start()
    while not stop.wait(.05):
        begin = now()
        link.request("GET", "/ping")
        link.getresponse().read()
        times.append((begin, (now() - begin) / 1e6))
    print(json.dumps(times))


if __name__ == "__main__":
    ping(int(sys.argv[1]))
