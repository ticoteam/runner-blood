#!/usr/bin/python3
"""Stream capture privacy and capacity. Every marker here is synthetic.

The fixture copies this same file to serve as the managed child, so that both
sides share the exact frames. Failures never print a frame."""
import base64
import json
from pathlib import Path
import sys
import time
import urllib.parse

MARKERS = ("synthetic-private", 'fixture-"-private')
MASK = "[redacted]"
BIG = 400_000
FLOOD = 20
STEER = "continue " + MARKERS[0]


def forms(value):
    yield value
    yield json.dumps(value)[1:-1]
    yield json.dumps(json.dumps(value)[1:-1])[1:-1]
    yield urllib.parse.quote(value, safe="")
    yield base64.b64encode(value.encode()).decode().rstrip("=")
    yield "".join(f"\\u{ord(c):04x}" for c in value)
    yield "".join(f"\\u{ord(c):04X}" for c in value)


ALL = list(dict.fromkeys(form for value in MARKERS for form in forms(value)))
PROMPT = "privacy λ\n" + " | ".join(ALL) + '\nkeep "this" line'
CLEAN = "privacy λ\n" + " | ".join([MASK] * len(ALL)) + '\nkeep "this" line'
# Raw lines from the child and the exact frames expected in the capture.
UUID = "12345678-0000-4000-8000-123456789012"
INCOMING = [
    (json.dumps(dict(type="fixture_note", nested=[dict(text=PROMPT, session=UUID)], count=3, ok=None)),
     dict(type="fixture_note", nested=[dict(text=CLEAN, session=UUID)], count=3, ok=None)),
    # The marker is present only after decoding.
    ('{"type":"fixture_escape","text":"a \\u0073ynthetic-privat\\u0065 b"}',
     dict(type="fixture_escape", text=f"a {MASK} b")),
    (json.dumps({"type": "fixture_key", MARKERS[1]: "value", "headers": {"x": "y"}, "inputTokens": 7}),
     {"type": "fixture_key", MASK: "value", "headers": MASK, "inputTokens": 7}),
    ("not json " + " ".join(ALL), "not json " + " ".join([MASK] * len(ALL))),
]


def child():
    import os
    assert os.environ["TICO_SYNTHETIC"] == "1"

    def emit(**frame):
        print(json.dumps(frame), flush=True)

    def finish():
        emit(type="message_end", message=dict(role="assistant", content=[dict(type="text", text="done")]))
        emit(type="agent_settled")

    for line in sys.stdin:
        frame = json.loads(line)
        if frame["type"] == "abort":
            emit(type="agent_settled", aborted=True)
            return
        emit(type="response", id=frame["id"], success=True, command=frame["type"])
        if frame["type"] == "clear_queue":
            continue
        if frame["message"] == "flood":
            for i in range(FLOOD):
                emit(type="fixture_big", index=i, text="x" * BIG)
            emit(type="fixture_small", text="later " + MARKERS[1])
            Path("flooded").touch()
            continue
        # Masking is for the capture alone. The harness gets the real input.
        assert frame["message"] in (PROMPT, STEER)
        if frame["message"] == PROMPT:
            for raw, _ in INCOMING:
                print(raw, flush=True)
                print("   ", flush=True)
        finish()


if sys.argv[1:4] == ["pi", "--mode", "rpc"]:
    child()
    sys.exit()

sys.dont_write_bytecode = True
import integration  # noqa: E402

integration.FAKE = Path(__file__)
parse = integration.API.parse_request


def parse_request(self):
    # curl waits for this before a large body. HTTP/1.0 mode does not send it.
    if not parse(self):
        return False
    if self.headers.get("Expect", "").lower() == "100-continue":
        self.wfile.write(b"HTTP/1.1 100 Continue\r\n\r\n")
    return True


integration.API.parse_request = parse_request


def captured(prompt):
    streams = []
    with integration.fixture([prompt]) as hub:
        normal = hub.handle

        def handle(path, data, key):
            if path == "attempts/a1/capture":
                assert key == "capture:a1" and not hub.completions
                streams.append(data)
                return 200, {}
            if path == "attempts/a1/inputs" and prompt == "flood":
                ready = (hub.root / "flooded").exists()
                return 200, {"messages": [{"id": "m1", "body": STEER}] if ready else []}
            status, body = normal(path, data, key)
            if path == "jobs/claim" and body["attempt"]:
                body["attempt"]["config"]["capture_stream"] = "on"
            return status, body

        hub.handle = handle
        started = time.monotonic()
        integration.run(hub)
        elapsed = (time.monotonic() - started) * 1000
        assert hub.completions["a1"]["outcome"] == "completed"
        assert hub.completions["a1"]["text"] == "done"
    assert len(streams) == 1, "expected one capture upload"
    stream = streams[0]
    assert set(stream) == {"provider", "frames", "truncated", "dropped_bytes"}
    assert stream["provider"] == "pi"
    leaked = sum(form in stream["frames"] for form in ALL)
    assert leaked == 0, f"{leaked} marker forms survived"
    rows = [json.loads(line) for line in stream["frames"].splitlines()]
    leaked = sum(value in json.dumps(rows, ensure_ascii=False) for value in ("synthetic-private", "-private"))
    assert leaked == 0, "a decoded marker survived"
    assert rows[0]["dir"] == "start" and rows[0]["provider"] == "pi"
    times = [row["ms"] for row in rows]
    assert times == sorted(times) and 0 <= times[0] and times[-1] <= elapsed
    return stream, rows


def privacy():
    stream, rows = captured(PROMPT)
    assert stream["truncated"] is False and stream["dropped_bytes"] == 0
    assert {row["dir"] for row in rows} == {"start", "out", "in"}
    sent = [row["frame"] for row in rows if row["dir"] == "out"]
    assert sent[0]["type"] == "prompt" and sent[0]["message"] == CLEAN, "outgoing frame changed"
    received = [row["frame"] for row in rows if row["dir"] == "in"]
    assert received[0]["type"] == "response"
    for i, (_, expected) in enumerate(INCOMING, 1):
        assert received[i] == expected, f"incoming frame {i} changed"
    # Blank lines add no rows, so the reply follows immediately.
    assert received[len(INCOMING) + 1]["type"] == "message_end"
    assert received[-1]["type"] == "agent_settled"


def capacity():
    stream, rows = captured("flood")
    size = len(stream["frames"].encode())
    assert 12 * BIG < size <= 5_100_000, size
    big = [row["frame"] for row in rows if row["dir"] == "in" and row["frame"]["type"] == "fixture_big"]
    assert [frame["index"] for frame in big] == list(range(12))
    assert all(frame["text"] == "x" * BIG for frame in big), "a frame below the cap was altered"
    skipped = [i for i, row in enumerate(rows) if row["dir"] == "skipped"]
    assert len(skipped) == FLOOD - 12, len(skipped)
    assert all(rows[i]["bytes"] > BIG for i in skipped)
    assert stream["truncated"] is True
    assert stream["dropped_bytes"] == sum(rows[i]["bytes"] for i in skipped)
    # Both directions resume after the cap, still masked.
    later = rows[skipped[-1] + 1:]
    assert not any(row["dir"] == "skipped" for row in later)
    received = [row["frame"] for row in later if row["dir"] == "in"]
    assert dict(type="fixture_small", text="later " + MASK) in received
    assert received[-1]["type"] == "agent_settled", "the ending was lost"
    sent = [row["frame"] for row in later if row["dir"] == "out"]
    assert any(frame.get("message") == "continue " + MASK for frame in sent), "no steer after the cap"


for scenario in (privacy, capacity):
    scenario()
    print("PASS capture", scenario.__name__, flush=True)
