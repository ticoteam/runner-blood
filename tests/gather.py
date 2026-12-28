#!/usr/bin/python3
"""Text gathering on real pipes, SQLite and a loopback hub. Usage: gather.py <runner>

The managed runner drives a disposable Pi peer. The peer watches the committed
rows itself, so each measurement starts at a pipe write and ends at a commit.
Upper time bounds apply to the best of several rounds, because a hosted worker
can stall any one of them. Lower bounds apply to every round. The log contains
only counts, sizes and milliseconds, never output text.

This does not touch the frozen pacing benchmark, which has no provider pipe.
"""
from contextlib import closing
import fcntl
import json
import os
from pathlib import Path
import re
import sqlite3
import statistics
import struct
import subprocess
import sys
import termios
import threading
import time

sys.dont_write_bytecode = True
CAP = 16 * 1024
WINDOW = 50
EARLY = 45      # The window, less clock rounding.
PROMPT = 40     # Less than one window, so a gathered row cannot pass.
LATE = 150      # One window plus a commit on a busy worker.
ROUNDS = 6
FIRST, LONE, HELD, LAST = "λ-first ", "lone ", "held ", "last"
PIECES = ["é0 ", "漢1 ", "🙂2 ", "p3 "]
STREAM = [f"s{i}λ " for i in range(30)]
# Two exact fits that a character count would get wrong, one byte too many on
# either side of them, then a single fragment that is already over the limit.
LARGE = ["λ" * 8191, "λ", "λ", "a" * 16382, "λ", "z" * 20000, "!"]
LARGE_ROWS = [LARGE[0] + LARGE[1], LARGE[2] + LARGE[3], *LARGE[4:]]
SPOKEN = [f"v{i} " for i in range(9)]


class Peer:
    def __init__(self):
        self.db = sqlite3.connect(Path("runner.sqlite").resolve().as_uri() + "?mode=ro",
                                  uri=True, isolation_level=None, timeout=2)
        self.aid = ""

    def note(self, label, value):
        with open("gather-times", "a", encoding="ascii") as log:
            print(json.dumps([self.aid, label, value]), file=log)

    def send(self, *frames):
        """Write all frames at once. Return the time just before the write."""
        raw = "".join(json.dumps(f, ensure_ascii=False) + "\n" for f in frames).encode()
        at = time.monotonic()
        sys.stdout.buffer.write(raw)
        sys.stdout.buffer.flush()
        return at

    def wait(self, check, label):
        deadline = time.monotonic() + 8
        while not check():
            assert time.monotonic() < deadline, label
            time.sleep(0.0005)
        return time.monotonic()

    def taken(self):
        """Return once the runner has read the pipe, so the next write is another read."""
        if sys.platform != "linux":
            time.sleep(0.006)
            return

        def empty():
            return struct.unpack("i", fcntl.ioctl(1, termios.FIONREAD, b"\0" * 4))[0] == 0
        self.wait(empty, "runner did not read the pipe")

    def rows(self, kind):
        return [json.loads(row[0]) for row in self.db.execute(
            "SELECT payload FROM events WHERE attempt_id=? AND kind=? ORDER BY seq", (self.aid, kind))]

    def stored(self, text):
        """Wait until exactly this attempt's text is committed."""
        return self.wait(lambda: "".join(r["text"] for r in self.rows("delta")) == text, "text was not committed")


def words(text):
    return dict(type="message_update", assistantMessageEvent=dict(type="text_delta", delta=text))


def finish(text="done"):
    return (dict(type="message_end", message=dict(role="assistant", content=[dict(type="text", text=text)])),
            dict(type="agent_end"), dict(type="agent_settled"))


def paced(peer):
    text = FIRST + LONE
    sent = peer.send(words(LONE))
    peer.note("lone", (peer.stored(text) - sent) * 1000)

    start = None
    for piece in PIECES:
        sent = peer.send(words(piece))
        start = start or sent
        peer.taken()
    peer.note("span", (sent - start) * 1000)
    text += "".join(PIECES)
    peer.note("joined", (peer.stored(text) - start) * 1000)

    # The tool follows in another read, well within the text's window.
    start = peer.send(words(HELD))
    peer.taken()
    sent = peer.send(dict(type="tool_execution_start", toolName="read"))
    peer.note("tool_at", sent)
    stored = peer.wait(lambda: peer.rows("tool"), "tool was not committed")
    peer.note("control", (stored - start) * 1000)
    text += HELD
    assert "".join(r["text"] for r in peer.rows("delta")) == text, "a tool passed the text before it"
    peer.send(dict(type="tool_execution_end", toolName="read"))
    peer.wait(lambda: len(peer.rows("tool")) == 2, "tool end was not committed")

    # Never pause for a whole window. A window that restarts on each fragment
    # would hold all of this until the end.
    times = []
    for piece in STREAM:
        times.append(peer.send(words(piece)))
        time.sleep(0.01)
    peer.note("stream", times)
    peer.send(words(LAST), *finish())


def pi():
    assert sys.argv[1:4] == ["pi", "--mode", "rpc"]
    peer = Peer()
    peer.note("spawn", os.getpid())
    for line in sys.stdin:
        row = json.loads(line)
        assert row["type"] == "prompt", "unexpected Pi operation"
        # Prompts are named gather-<case>-<number of the attempt>.
        (case, number), = set(re.findall(r"gather-([a-z]+)-(\d+)", row["message"]))
        peer.aid = "a" + number
        peer.send(dict(type="response", id=row["id"], command="prompt", success=True), dict(type="agent_start"))
        if case == "burst":
            sent = peer.send(*map(words, PIECES))
            peer.note("burst", (peer.stored("".join(PIECES)) - sent) * 1000)
            peer.send(*finish())
            continue
        sent = peer.send(words(FIRST))
        peer.taken()
        read = time.monotonic()
        committed = peer.stored(FIRST)
        peer.note("first", (committed - sent) * 1000)
        peer.note("pipe", (read - sent) * 1000)
        if case == "pace":
            paced(peer)
        elif case == "large":
            peer.send(*map(words, LARGE))
            peer.stored(FIRST + "".join(LARGE))
            peer.send(*finish())
        elif case == "settle":
            peer.send(words(LAST), dict(type="agent_settled"))
        elif case == "exit":
            peer.send(words(LAST))
            os._exit(3)
        else:
            assert case == "kill"
            # Acknowledge the first row, so the held batch starts after it.
            peer.wait(lambda: peer.db.execute("SELECT ack FROM attempts WHERE id=?", (peer.aid,)).fetchone()[0] >=
                      peer.db.execute("SELECT max(seq) FROM events WHERE attempt_id=?", (peer.aid,)).fetchone()[0],
                      "first text was not acknowledged")
            peer.send(*map(words, PIECES))
            # Remain active. The runner's death closes stdin.


def voice():
    peer = Peer()
    peer.aid = "a1"

    def chunk(text):
        return dict(type="stream_event", event=dict(type="content_block_delta",
                                                    delta=dict(type="text_delta", text=text)))

    def end(text):
        usage = dict(input_tokens=4, output_tokens=1)
        return (dict(type="assistant", message=dict(id=text, usage=usage, content=[dict(type="text", text=text)])),
                dict(type="result", subtype="success", result=text, stop_reason="end_turn", usage=usage))

    for line in sys.stdin:
        row = json.loads(line)
        assert row["type"] == "user", "unexpected Claude operation"
        if "Participant utterance:" not in row["message"]["content"][0]["text"]:
            peer.send(dict(type="system", subtype="init", session_id="synthetic-call"), chunk("ready"), *end("ready"))
            continue
        said = ""
        for piece in SPOKEN[:6]:
            sent = peer.send(chunk(piece))
            said += piece
            peer.note("voice", (peer.stored(said) - sent) * 1000)
        # One read brings three fragments. Each still gets its own row.
        peer.send(*map(chunk, SPOKEN[6:]))
        peer.stored("".join(SPOKEN))
        peer.send(*end("spoken"))


if Path(__file__).name == "fake-provider":
    assert os.environ["TICO_SYNTHETIC"] == "1" and Path(".synthetic").is_file()
    pi() if sys.argv[1] == "pi" else voice()
    sys.exit(0)

import integration  # noqa: E402

integration.FAKE = Path(__file__)


def notes(hub, label):
    rows = [json.loads(line) for line in (hub.root / "gather-times").read_text().splitlines()]
    return {aid: value for aid, name, value in rows if name == label}


def saved(hub, aid):
    with closing(sqlite3.connect((hub.root / "runner.sqlite").as_uri() + "?mode=ro", uri=True)) as db:
        rows = db.execute("SELECT seq,kind,payload FROM events WHERE attempt_id=? ORDER BY seq", (aid,)).fetchall()
        phase, ack = db.execute("SELECT phase,ack FROM attempts WHERE id=?", (aid,)).fetchone()
    return [dict(seq=s, kind=k, payload=json.loads(p)) for s, k, p in rows], phase, ack


def delivered(hub, aid):
    """The hub must hold exactly the committed rows, in order, all acknowledged."""
    rows, phase, ack = saved(hub, aid)
    assert [r["seq"] for r in rows] == list(range(1, len(rows) + 1)), "sequence has a gap"
    received = hub.events[aid]
    # Compare without letting an assertion print either side.
    same = [received[seq] for seq in sorted(received)] == rows
    assert same, "hub and SQLite rows differ"
    assert (phase, ack) == ("synced", len(rows)), "rows were not all acknowledged"
    return rows


def texts(rows):
    return [r["payload"]["text"] for r in rows if r["kind"] == "delta"]


def figures(values):
    return dict(best=round(min(values), 2), median=round(statistics.median(values), 2), worst=round(max(values), 2))


def timing():
    prompts = [f"gather-pace-{i}" for i in range(1, ROUNDS + 1)]
    with integration.fixture(prompts, mode="resume") as hub:
        original = hub.handle
        arrived = {}

        def handle(path, data, key):
            if path.endswith("/events"):
                aid = path.split("/")[1]
                for row in data["events"]:
                    if row["kind"] == "tool":
                        arrived.setdefault(aid, time.monotonic())
            return original(path, data, key)

        hub.handle = handle
        integration.run(hub)
        assert len(hub.completions) == ROUNDS
        measured = {name: notes(hub, name) for name in ("first", "pipe", "lone", "span", "joined", "control", "tool_at", "stream")}
        middle, stream_rows, spans = [], [], []
        for i in range(1, ROUNDS + 1):
            aid = f"a{i}"
            result = hub.completions[aid]
            assert result["outcome"] == "completed" and result["text"] == "done", "round result"
            rows = delivered(hub, aid)
            tools = [n for n, r in enumerate(rows) if r["kind"] == "tool"]
            assert len(tools) == 2 and tools[1] == tools[0] + 1, "tool rows"
            before, after = texts(rows[:tools[0]]), texts(rows[tools[1]:])
            # The peer waited for a commit after each of these.
            ends = before[0] == FIRST and before[1] == LONE and before[-1] == HELD
            assert ends, "separate output was joined"
            exact = "".join(before[2:-1]) == "".join(PIECES) and "".join(after) == "".join(STREAM) + LAST
            assert exact, "text was lost or reordered"
            assert rows[tools[0] - 1]["kind"] == "delta", "text did not directly precede its control"
            assert max(len(t.encode()) for t in before + after) <= CAP
            middle.append(len(before) - 3)

            # Map every row back to the times its fragments were written.
            stamps, sizes, at = measured["stream"][aid], [], 0
            boundaries, length = {}, 0
            for n, piece in enumerate(STREAM):
                boundaries[length] = n
                length += len(piece)
            for text in after:
                if at in boundaries:
                    left = boundaries[at]
                    inside = [n for start, n in boundaries.items() if at <= start < at + len(text)]
                    sizes.append((stamps[inside[-1]] - stamps[left]) * 1000)
                else:
                    assert at == length, "a row split a fragment"
                at += len(text)
            elapsed = (stamps[-1] - stamps[0]) * 1000
            # Every row before the last holds a complete window. A stalled
            # peer lengthens elapsed as well, so this holds in each round.
            assert 2 <= len(after) <= elapsed / EARLY + 3, ("stream rows", len(after), round(elapsed))
            stream_rows.append(len(after))
            spans += sizes[:-1]
        delay = {name: figures(list(measured[name].values())) for name in ("first", "pipe", "lone", "span", "joined", "control")}
        hub_ms = figures([(arrived[aid] - at) * 1000 for aid, at in measured["tool_at"].items()])
        samples = [{field: round(measured[field][f"a{i}"], 3) for field in ("first", "pipe", "lone", "joined", "control")}
                   for i in range(1, ROUNDS + 1)]
        print("gather per round ms", json.dumps(samples))
        print("gather timing ms", json.dumps(dict(delay, tool_at_hub=hub_ms, stream_span=figures(spans)), sort_keys=True))
        print("gather rows", json.dumps(dict(pieces=len(PIECES), piece_rows=middle, fragments=len(STREAM) + 1,
                                             stream_rows=stream_rows)), flush=True)
        assert delay["first"]["best"] < PROMPT, "first text waited"
        assert delay["control"]["best"] < PROMPT, "a control waited for the text window"
        assert delay["lone"]["best"] < LATE, "a lone fragment waited too long"
        assert min(measured["lone"].values()) >= EARLY, "a later fragment did not wait"
        assert delay["joined"]["best"] < LATE, "joined text waited too long"
        # Each fragment was a separate read. Joining them requires the wait.
        assert middle.count(1) >= ROUNDS // 2, ("separate reads were not joined", middle)
        assert statistics.median(spans) < LATE, "the window restarted on later text"
        # Upload pacing is a separate clock. A control still bypasses it.
        assert hub_ms["best"] < LATE, "a control waited in the upload queue"
        print("PASS managed Pi first text, separate reads, bounded window and control order", flush=True)


def burst():
    with integration.fixture([f"gather-burst-{i}" for i in range(1, 4)], mode="resume") as hub:
        integration.run(hub)
        for aid in ("a1", "a2", "a3"):
            assert hub.completions[aid]["outcome"] == "completed"
            assert texts(delivered(hub, aid)) == ["".join(PIECES)], "first read was split"
        observed = figures(list(notes(hub, "burst").values()))
        print("gather first batch ms", json.dumps(observed), flush=True)
        assert observed["best"] < PROMPT, "already available text waited for another read"


def boundary():
    rounds = 3
    with integration.fixture([f"gather-large-{i}" for i in range(1, rounds + 1)], mode="resume") as hub:
        integration.run(hub)
        exact = 0
        for i in range(1, rounds + 1):
            assert hub.completions[f"a{i}"]["outcome"] == "completed"
            found = texts(delivered(hub, f"a{i}"))
            same = "".join(found) == FIRST + "".join(LARGE)
            assert same, "large text changed"
            # A fragment that is itself over the limit is kept whole.
            whole = all(len(t.encode()) <= CAP or t == LARGE[5] for t in found)
            assert whole, "a joined row is over the limit"
            exact += found == [FIRST, *LARGE_ROWS]
            print("gather boundary bytes", [len(t.encode()) for t in found], flush=True)
        assert exact >= 2, ("boundary rounds", exact)
        print("PASS 16384 UTF-8 byte rows, one byte over and an oversized fragment", flush=True)


def endings():
    with integration.fixture(["gather-settle-1", "gather-exit-2"], mode="resume") as hub:
        integration.run(hub)
        assert [hub.completions[a]["outcome"] for a in ("a1", "a2")] == ["completed", "failed"]
        for aid in ("a1", "a2"):
            same = "".join(texts(delivered(hub, aid))) == FIRST + LAST
            assert same, "pending text was lost at the end of " + aid
        print("PASS pending text survives settlement and process exit", flush=True)


def spoken():
    with integration.fixture(["brief\n\nwarmup"]) as hub:
        original = hub.handle
        asked = False

        def handle(path, data, key):
            nonlocal asked
            if path.startswith("attempts/a1/inputs?voice="):
                if any(r["kind"] == "message" and r["payload"].get("final") for r in list(hub.events["a1"].values())):
                    return 200, {"call_voice": {"closed": True}}
                asked |= path.endswith("=ready")
                state = {"closed": False}
                if asked:
                    state["turn"] = {"id": "q0", "notes": "synthetic-notes", "text": "speak"}
                return 200, {"messages": [], "call_voice": state}
            status, body = original(path, data, key)
            if path == "jobs/claim" and body["attempt"]:
                attempt = body["attempt"]
                attempt.update(bot="fixture", config={"harness": "claude-code"}, job_id="meeting",
                               run_header="synthetic-header")
                attempt["message"].update(sender_id="keeper", refs={"live_meeting": {"voice_call": "call"}})
            return status, body

        hub.handle = handle
        integration.run(hub)
        assert hub.completions["a1"]["outcome"] == "completed"
        rows = delivered(hub, "a1")
        same = texts(rows) == SPOKEN
        assert same, "spoken fragments were joined or changed"
        assert all(r["payload"]["voice_turn"] == "q0" for r in rows if r["kind"] == "delta")
        lines = map(json.loads, (hub.root / "gather-times").read_text().splitlines())
        # The first fragment never waits in any mode. Measure the later ones.
        delays = [value for _, label, value in lines if label == "voice"][1:]
        assert len(delays) == 5
        print("gather voice ms", json.dumps(figures(delays)), "rows", len(texts(rows)), flush=True)
        assert min(delays) < PROMPT, "spoken text waited"
        print("PASS voice fragments keep their own rows without a wait", flush=True)


def killed():
    with integration.fixture(["gather-kill-1"], mode="resume") as hub:
        original = hub.handle
        held = []

        def handle(path, data, key):
            answer = original(path, data, key)
            if path == "attempts/a1/events" and not held and PIECES[0] in "".join(texts(data["events"])):
                # The hub has these rows, but the runner never learns that.
                held.append((key, data))
                hub.joined.set()
                hub.release.wait(15)
                return 503, {"code": "busy"}
            return answer

        hub.joined = threading.Event()
        hub.handle = handle
        with subprocess.Popen([integration.RUNNER, "run"], **hub.options) as child:
            try:
                assert hub.joined.wait(10), "joined text was not uploaded"
                before, phase, ack = saved(hub, "a1")
                assert child.poll() is None and not hub.completions
            finally:
                child.kill()
                child.wait()
                hub.release.set()
        key, data = held[0]
        batch = data["events"]
        assert phase == "running" and ack == batch[0]["seq"] - 1, ("receipt before the kill", phase, ack)
        same = texts(before) == [FIRST, "".join(PIECES)] and before[ack:] == batch
        assert same, "the uploaded batch was not the committed joined row"
        assert saved(hub, "a1") == (before, "running", ack), "the kill changed committed rows"

        integration.run(hub)
        rows = delivered(hub, "a1")
        assert rows[:len(before)] == before, "recovery changed committed rows"
        same = texts(rows) == [FIRST, "".join(PIECES)]
        assert same, "recovery repeated or lost text"
        # The fixture also requires every repeated key to carry equal data.
        assert hub.posts["a1"].count(key) == 2, "recovery did not replay the held batch"
        assert hub.completions["a1"]["outcome"] == "interrupted"
        assert hub.claims == len(hub.starts) == 1
        spawns = [line for line in (hub.root / "gather-times").read_text().splitlines() if '"spawn"' in line]
        assert len(spawns) == 1, "recovery ran the turn again"
        print("gather recovery", json.dumps(dict(rows=len(rows), acked=ack, replayed=len(batch))))
        print("PASS SIGKILL after a joined commit and an unacknowledged batch", flush=True)


failures = []
for check in (timing, burst, boundary, endings, spoken, killed):
    try:
        check()
    except Exception:
        import traceback
        traceback.print_exc()
        failures.append(check.__name__)
if failures:
    raise SystemExit("Failed scenarios " + ", ".join(failures))
