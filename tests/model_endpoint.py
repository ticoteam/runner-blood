#!/usr/bin/python3
"""Inherited model requests, alone, in sequence and overlapping. Every frame and authorization value is synthetic."""
import base64
import hashlib
import json
import os
from pathlib import Path
import socket
import sys
from threading import Barrier, Semaphore
import time

sys.dont_write_bytecode = True
BAD = {"auth", "duplicate", "framing", "host", "path", "huge", "encoding"}
FAULTS = {"cut", "offline", "stale"}
GOOD = {"stream", "empty", "codex"}
PART = b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n2\r\nok\r\n"
END = b"0\r\n\r\n"
EMPTY = b"HTTP/1.1 204 No Content\r\n\r\n"
DENIED = (b"HTTP/1.1 401 Unauthorized\r\nTransfer-Encoding: chunked\r\n\r\n"
          b"1F\r\n{\"type\":\"authentication_error\"}\r\n")
PATHS = {"messages": "/v1/messages", "beta": "/v1/messages?beta=true", "count": "/v1/messages/count_tokens",
         "count_beta": "/v1/messages/count_tokens?beta=true", "responses": "/backend-api/codex/responses",
         "compact": "/backend-api/codex/responses/compact"}
# Codex rows from the pinned model_exit/tests.rs: method, path, host, declared
# length and one extra field. A None host means the fixture's own authority.
# Each refused row changes one part of an accepted row.
TURN = PATHS["responses"]
ACCEPTED = {
    "swaps_accepted": ("POST", TURN, None, 2, ""),
    "tracks_responses": ("POST", TURN, None, 0, ""),
    "tracks_compact": ("POST", PATHS["compact"], None, 0, ""),
}
REFUSED = {
    # model_exit_swaps_headers_and_streams_only_completed_responses
    "swaps_get": ("GET", TURN, None, 2, ""),
    "swaps_accounts": ("POST", "/backend-api/codex/accounts", None, 2, ""),
    "swaps_provider_host": ("POST", TURN, "chatgpt.com", 2, ""),
    "swaps_transfer": ("POST", TURN, None, 2, "Transfer-Encoding: chunked\r\n"),
    "swaps_encoding": ("POST", TURN, None, 2, "Content-Encoding: gzip\r\n"),
    "swaps_length": ("POST", TURN, None, 2, "Content-Length: 2\r\n"),
    # codex_exit_tracks_inference_and_compaction_but_refuses_all_other_requests
    "tracks_query": ("POST", TURN + "?other=true", None, 0, ""),
    "tracks_get": ("GET", TURN, None, 0, ""),
    "tracks_models": ("GET", "/backend-api/codex/models", None, 0, ""),
    "tracks_usage": ("GET", "/backend-api/wham/usage", None, 0, ""),
    "tracks_token": ("POST", "/oauth/token", None, 0, ""),
}
PINNED = ACCEPTED | REFUSED
CODEX = {"codex", *PINNED}
GOOD |= set(ACCEPTED)
BAD |= set(REFUSED)
# The fixture child reports an error after its last step, so the outcome shows
# the remaining transport result: a lost link yields, anything else fails.
# None marks a child that reports success.
SEQUENCES = {
    "count_refused": (False, ["count unavailable"]),
    "auth_retry": (False, ["count unavailable", "messages offline", "beta denied"]),
    "count_after_cut": (True, ["messages cut", "count_beta ok"]),
    "cut_recovered": (False, ["messages cut", "count_beta ok", "messages ok"]),
    "count_cut": (False, ["messages ok", "count cut"]),
    "count_redirect": (False, ["beta ok", "count_beta redirect"]),
    "refusal_after_failure": (True, ["messages offline", "messages auth"]),
    "cancelled": (False, ["beta cancel"]),
    "cancelled_retry": (True, ["messages offline", "beta cancel"]),
    "spent_ticket": (True, ["messages ok", "messages reused"]),
    "tool_pause": (None, ["messages ok", "count ok", "beta ok"]),
    "codex_sequence": (None, ["responses ok", "compact empty", "responses ok"]),
    # The first body is empty, as in the pinned accepted rows.
    "responses_offline": (True, ["responses offline"]),
    "compact_offline": (True, ["compact offline"]),
    "compact_failed": (True, ["responses ok", "compact offline"]),
    "compact_cut": (True, ["responses ok", "compact cut"]),
    "compact_recovered": (False, ["responses offline", "compact ok"]),
    "responses_recovered": (False, ["compact stale", "responses ok"]),
}
OVERLAP = (1, 2, 3)
WIRE = {"ok": PART + END, "empty": EMPTY, "denied": DENIED + END, "cut": PART, "cancel": PART}


def request(case, canonical=False):
    if case in PINNED:
        method, path, host, length, extra = PINNED[case]
        head = f"{method} {path} HTTP/1.1\r\nHost: "
        if canonical:
            head += f"chatgpt.com\r\nContent-Length: {length}\r\n"
        else:
            head += (f"{host or '127.0.0.1:123'}\r\nAuthorization: Bearer synthetic\r\n"
                     f"Content-Length: {length}\r\n{extra}")
        return (head + "\r\n").encode() + b"{}"[:length]
    codex = case == "codex"
    path = "/backend-api/codex/responses" if codex else "/v1/messages?beta=true"
    if case == "count":
        path = "/v1/messages/count_tokens"
    body = bytes(range(256)) * (513 if case == "stream" else 1)
    if canonical:
        host = "chatgpt.com" if codex else "api.anthropic.com"
        headers = "content-type: application/json\r\n"
        headers += "openai-beta: fake\r\n" if codex else "anthropic-version: fake\r\n"
    else:
        host = "127.0.0.1:123"
        headers = ("Cookie: omit\r\nX-Unrelated: omit\r\nAuthorization: Bearer synthetic\r\n"
                   "OpenAI-Beta: fake\r\nAnthropic-Version: fake\r\nContent-Type: application/json\r\n")
        headers += {"duplicate": "Host: 127.0.0.1:123\r\n", "framing": "Transfer-Encoding: chunked\r\n",
                    "encoding": "Content-Encoding: gzip\r\n"}.get(case, "")
        if case == "auth":
            headers = headers.replace("synthetic", "other-fixture")
        if case == "host":
            host = "other.invalid"
        if case == "path":
            path = "/not-allowed"
    length = 33554433 if case == "huge" else len(body)
    return (f"POST {path} HTTP/1.1\r\nHost: {host}\r\nContent-Length: {length}\r\n{headers}\r\n").encode() + body


def exchange(case):
    assert "TICO_FIXTURE_HOME" not in os.environ and "TICO_SYNTHETIC_BROWSER_FD" not in os.environ
    with socket.socket(fileno=int(os.environ["TICO_SYNTHETIC_MODEL_FD"])) as peer:
        peer.settimeout(10)
        wire = request(case)
        peer.sendall(wire[:10])
        peer.sendall(wire[10:])
        with peer.makefile("rb") as stream:
            reply = stream.read()
    if case in GOOD or case in ("cut", "count", "survived"):
        expected = EMPTY if case == "empty" else PART + (END if case in GOOD else b"")
        assert reply == expected
    else:
        status = 400 if case in BAD else 502
        head, body = reply.split(b"\r\n\r\n")
        assert head.startswith(f"HTTP/1.1 {status} ".encode())
        code = "bad_request" if case in BAD else case
        assert json.loads(body) == {"error": {"code": "model_exit_" + code}}
    Path("exchange-ok").touch()


def plan(name):
    return [step.split() for step in SEQUENCES[name][1]]


def message(kind, number, canonical=False, token="synthetic"):
    codex = kind in ("responses", "compact")
    # A different length and content on every step exposes leftover bytes.
    # Keep a refused request in one read, since its socket closes at once.
    large = number == 1 and token == "synthetic"
    body = bytes([65 + number]) * (70000 if large else number)
    if canonical:
        host = "chatgpt.com" if codex else "api.anthropic.com"
        headers = "content-type: application/json\r\n"
    else:
        host = "127.0.0.1:123"
        headers = f"Connection: keep-alive\r\nAuthorization: Bearer {token}\r\nContent-Type: application/json\r\n"
    return (f"POST {PATHS[kind]} HTTP/1.1\r\nHost: {host}\r\nContent-Length: {len(body)}\r\n"
            f"{headers}\r\n").encode() + body


def exchanges(name):
    with socket.socket(fileno=int(os.environ["TICO_SYNTHETIC_MODEL_FD"])) as peer:
        peer.settimeout(10)
        with peer.makefile("rb") as stream:
            for number, (kind, result) in enumerate(plan(name)):
                if name == "tool_pause" and number == 1:
                    time.sleep(11)
                peer.sendall(message(kind, number, token="other" if result == "auth" else "synthetic"))
                if result in WIRE:
                    expected = WIRE[result] + (b"truncated\r\n\r\n" if result == "cut" else b"")
                    assert stream.read(len(expected)) == expected, (name, number)
                    continue
                head = b""
                while not head.endswith(b"\r\n\r\n"):
                    line = stream.readline()
                    assert line, (name, number)
                    head += line
                fields = dict(line.split(b": ") for line in head.split(b"\r\n")[1:-2])
                status, link = (b"400", b"close") if result == "auth" else (b"502", b"keep-alive")
                code = {"auth": "bad_request", "reused": "unavailable"}.get(result, result)
                assert head.startswith(b"HTTP/1.1 " + status + b" ") and fields[b"Connection"] == link
                assert json.loads(stream.read(int(fields[b"Content-Length"]))) == {
                    "error": {"code": "model_exit_" + code}}, (name, number)
                if result == "auth":
                    assert stream.read() == b""
    Path("exchange-ok").touch()


def overlapping():
    """Send every request before reading any reply. Each has its own socket."""
    lanes = [socket.socket(fileno=int(fd)) for fd in os.environ["TICO_SYNTHETIC_MODEL_FD"].split(",")]
    assert len(lanes) == len(OVERLAP)
    for peer, number in zip(lanes, OVERLAP):
        peer.settimeout(15)
        peer.sendall(message("beta", number))
    # The last one is read first, so no lane waits for another.
    for peer in reversed(lanes):
        with peer, peer.makefile("rb") as stream:
            assert stream.read(len(WIRE["ok"])) == WIRE["ok"]
    Path("exchange-ok").touch()


def child():
    assert os.environ["TICO_SYNTHETIC"] == "1" and Path(".synthetic").is_file()
    case = Path("model-case").read_text()

    def send(**kw):
        print(json.dumps(kw), flush=True)

    if sys.argv[1] == "codex":
        thread, turn = "synthetic-thread", "synthetic-turn"
        for line in sys.stdin:
            row = json.loads(line)
            method = row["method"]
            if method == "initialized":
                continue
            if method == "turn/start":
                send(id=row["id"], result={"turn": {"id": turn}})
                send(method="turn/started", params={"threadId": thread, "turn": {"id": turn}})
                if case in SEQUENCES:
                    exchanges(case)
                    finished = SEQUENCES[case][0] is None
                else:
                    exchange(case)
                    finished = case in GOOD
                if not finished:
                    send(method="turn/completed", params={"threadId": thread, "turn": {
                        "id": turn, "status": "failed", "error": {"message": "fixture failure"}}})
                    break
                send(method="item/completed", params={"threadId": thread, "turnId": turn,
                     "item": {"type": "agentMessage", "id": "answer", "text": "done", "phase": "final_answer"}})
                send(method="turn/completed", params={"threadId": thread, "turn": {"id": turn, "status": "completed"}})
                break
            send(id=row["id"], result={"thread": {"id": thread}} if method == "thread/start" else {})
    else:
        assert sys.argv[1] == "claude-code"
        frame = json.loads(sys.stdin.readline())
        thread = sys.argv[sys.argv.index("--session-id") + 1]
        send(type="system", subtype="init", session_id=thread)
        send(type="user", uuid=frame["uuid"], message=frame["message"], session_id=thread, isReplay=True)
        if case == "offline":
            send(type="assistant", message={"id": "tool", "content": [
                dict(type="tool_use", id="action", name="Bash", input={"command": "true"})]})
            send(type="user", message={"content": [
                dict(type="tool_result", tool_use_id="action", content="fixture action complete")]})
        if case == "overlap":
            overlapping()
        elif case in SEQUENCES:
            exchanges(case)
        else:
            exchange(case)
        if case == "overlap" or case in GOOD or case == "survived" or SEQUENCES.get(case, (False,))[0] is None:
            send(type="assistant", message={"id": "reply", "content": [{"type": "text", "text": "done"}]})
            send(type="result", result="done", subtype="success", stop_reason="end_turn")
        else:
            send(type="result", subtype="error_during_execution", is_error=True, result="fixture failure")
    sys.stdin.read()


if Path(__file__).name == "fake-provider":
    child()
    sys.exit()

import integration  # noqa: E402
from browser_endpoint import binary, receive  # noqa: E402


def accept(peer, status):
    """Complete the upgrade with controls before the acknowledgement."""
    assert peer.headers.get("Authorization") is None
    peer.connection.settimeout(10)
    challenge = peer.headers["Sec-WebSocket-Key"] + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
    proof = base64.b64encode(hashlib.sha1(challenge.encode()).digest())
    peer.wfile.write(b"HTTP/1.1 101 Switching Protocols\r\nConnection: Upgrade\r\n"
                     b"Upgrade: websocket\r\nSec-WebSocket-Accept: " + proof + b"\r\n\r\n"
                     + b"\x89\x01p\x8a\x00" + bytes([129, len(status)]) + status)
    assert receive(peer) == (138, b"p")


def collect(peer):
    """Read masked binary frames through the empty final frame."""
    data = bytearray()
    while True:
        code, raw = peer.rfile.read(2)
        assert code == 130 and raw >= 128
        size = raw - 128
        if size >= 126:
            size = int.from_bytes(peer.rfile.read(8 if size == 127 else 2), "big")
        assert size <= 65536
        mask = peer.rfile.read(4)
        assert len(mask) == 4
        if not size:
            return data
        chunk = peer.rfile.read(size)
        assert len(chunk) == size
        data.extend(c ^ mask[i % 4] for i, c in enumerate(chunk))


def exercise(case):
    integration.FAKE = Path(__file__)
    with integration.fixture([case]) as hub:
        (hub.root / "model-case").write_text(case)
        path = hub.root / "runner.json"
        config = json.loads(path.read_text())
        config["synthetic"] = {"model_channel": case != "disabled"}
        path.write_text(json.dumps(config))
        runtime = "codex" if case in CODEX else "claude"
        original = hub.handle
        grants, opened, uploaded, starts = [], [], [], []
        goal = dict(id="g1", status="active", objective="Save the fixture receipt", updated_at="rev1")
        ticket = "a" * 64

        class Peer(integration.API):
            def do_GET(self):
                prefix = "/api/v2/runners/me/browser-exit/tunnels/fixture/ws"
                if not self.path.startswith(prefix):
                    return super().do_GET()
                assert self.path == prefix + "?ticket=" + ticket
                opened.append(case)
                accept(self, b'{"ok":true}' if case != "stale" else b'{"error":"model_exit_stale"}')
                if case == "stale":
                    return
                data = collect(self)
                assert data == request(case, True), "unexpected model wire bytes"
                uploaded.append(case)
                if case == "redirect":
                    text = b'{"error":"model_exit_redirect"}'
                    self.wfile.write(bytes([129, len(text)]) + text)
                elif case == "empty":
                    self.wfile.write(binary(EMPTY))
                else:
                    self.wfile.write(binary(PART) + (binary(END) if case in GOOD else b"\x88\x00"))

        def handle(route, data, key):
            if route == "attempts/a1/started":
                starts.append(case)
            if route == "attempts/a1/goal":
                return 200, {"goal": goal}
            if route == "runners/me/browser-exit/tunnels":
                assert key and "a1" in hub.starts and data == dict(kind="model", attempt_id="a1", generation=5)
                grants.append(case)
                if case == "offline":
                    return 503, {"code": "model_exit_offline"}
                return 200, dict(tunnel_id="fixture", ticket=ticket)
            status, reply = original(route, data, key)
            if route == "jobs/claim" and reply["attempt"]:
                plan = dict(id="plan", runtime=runtime, delivery="model_exit", exit_generation=5)
                if case == "offline":
                    plan.update(kind="claude_token", billing="subscription", source="agent", revision=1)
                    reply["attempt"]["chat_goal"] = goal
                if case == "unsafe":
                    plan["value"] = "refuse"
                harness = "codex" if runtime == "codex" else "claude-code"
                reply["attempt"].update(config=dict(harness=harness, runtime=runtime), subscriptions=[plan])
            return status, reply

        hub.RequestHandlerClass = Peer
        hub.handle = handle
        integration.run(hub)
        refused = case in ("disabled", "unsafe")
        assert (hub.root / "exchange-ok").exists() == (not refused), case
        grant = not refused and case not in BAD
        assert grants == ([case] if grant else []), case
        assert opened == ([case] if grant and case != "offline" else []), case
        assert uploaded == ([case] if grant and case not in ("offline", "stale") else []), case
        if case == "offline":
            assert starts == [case]
            events = list(hub.events["a1"].values())
            assert any(e["kind"] == "tool" and e["payload"].get("status") == "completed" for e in events)
            assert not any(e["kind"] == "goal" and e["payload"].get("status") == "stopped" for e in events)
        result = hub.completions["a1"]
        outcome = "interrupted" if case in FAULTS else "completed" if case in GOOD or case == "survived" else "failed"
        assert result["outcome"] == outcome and bool(result.get("yielded")) == (case in FAULTS), case
        notices = [e["payload"]["yielded"] for e in hub.events["a1"].values() if e["payload"].get("yielded")]
        assert notices == (["The plan exit connection was interrupted"] if case in FAULTS else []), case
        print("PASS managed model exchange", case, flush=True)


def sequence(name):
    steps = plan(name)
    lost = SEQUENCES[name][0]
    codex = steps[0][0] in ("responses", "compact")
    runtime, harness = ("codex", "codex") if codex else ("claude", "claude-code")
    integration.FAKE = Path(__file__)
    with integration.fixture([name]) as hub:
        (hub.root / "model-case").write_text(name)
        path = hub.root / "runner.json"
        config = json.loads(path.read_text())
        config["synthetic"] = {"model_channel": True}
        path.write_text(json.dumps(config))
        original = hub.handle
        grants, opened, uploaded, closed = [], [], [], []
        ended = Semaphore(0)

        def ticket(number):
            return f"{number + 1:064x}"

        class Peer(integration.API):
            def do_GET(self):
                prefix = "/api/v2/runners/me/browser-exit/tunnels/"
                if not self.path.startswith(prefix):
                    return super().do_GET()
                number = int(self.path[len(prefix):].split("/")[0].removeprefix("fixture-"))
                assert self.path == f"{prefix}fixture-{number}/ws?ticket={ticket(number)}"
                assert number == grants[-1] and number not in opened, "a grant opened twice or out of order"
                opened.append(number)
                kind, result = steps[number]
                accept(self, b'{"error":"model_exit_stale"}' if result == "stale" else b'{"ok":true}')
                if result != "stale":
                    assert collect(self) == message(kind, number, True), (name, number)
                    uploaded.append(number)
                    if result in WIRE:
                        self.wfile.write(binary(WIRE[result].removesuffix(END)))
                        if WIRE[result].endswith(END):
                            self.wfile.write(binary(END))
                        elif result == "cut":
                            self.wfile.write(b"\x88\x00")
                    else:
                        text = json.dumps({"error": "model_exit_" + result}).encode()
                        self.wfile.write(bytes([129, len(text)]) + text)
                # Every exchange must drop its tunnel, including a cancelled one.
                try:
                    assert self.rfile.read(1) == b""
                except ConnectionResetError:
                    pass
                closed.append(number)
                ended.release()

        def handle(route, data, key):
            if route == "runners/me/browser-exit/tunnels":
                assert key and "a1" in hub.starts and data == dict(kind="model", attempt_id="a1", generation=5)
                number = len(grants)
                grants.append(number)
                result = steps[number][1]
                if result == "offline":
                    return 503, {"code": "model_exit_offline"}
                return 200, dict(tunnel_id=f"fixture-{number}", ticket=ticket(0 if result == "reused" else number))
            status, reply = original(route, data, key)
            if route == "jobs/claim" and reply["attempt"]:
                reply["attempt"].update(config=dict(harness=harness, runtime=runtime), subscriptions=[
                    dict(id="plan", runtime=runtime, delivery="model_exit", exit_generation=5)])
            return status, reply

        hub.RequestHandlerClass = Peer
        hub.handle = handle
        integration.run(hub)
        assert (hub.root / "exchange-ok").exists(), name
        for _ in opened:
            assert ended.acquire(timeout=5), (name, "a tunnel stayed open")
        numbers = {result: [i for i, step in enumerate(steps) if step[1] == result] for _, result in steps}
        granted = [i for i in range(len(steps)) if i not in numbers.get("auth", [])]
        assert grants == granted, (name, "each accepted request needs its own grant", grants)
        reached = [i for i in granted if steps[i][1] not in ("offline", "reused")]
        assert opened == sorted(closed) == reached, (name, opened, closed)
        assert uploaded == [i for i in reached if steps[i][1] != "stale"], (name, uploaded)
        result = hub.completions["a1"]
        outcome = "completed" if lost is None else "interrupted" if lost else "failed"
        assert result["outcome"] == outcome and bool(result.get("yielded")) == bool(lost), (name, result)
        notices = [e["payload"]["yielded"] for e in hub.events["a1"].values() if e["payload"].get("yielded")]
        assert notices == (["The plan exit connection was interrupted"] if lost else []), name
        print("PASS sequential model exchanges", name, flush=True)


def overlap():
    """Three calls of one turn are open at the hub before any gets its reply."""
    integration.FAKE = Path(__file__)
    with integration.fixture(["overlap"]) as hub:
        (hub.root / "model-case").write_text("overlap")
        path = hub.root / "runner.json"
        config = json.loads(path.read_text())
        config["synthetic"] = {"model_channel": True, "model_lanes": len(OVERLAP)}
        path.write_text(json.dumps(config))
        original = hub.handle
        grants, uploaded = [], []
        together = Barrier(len(OVERLAP), timeout=10)
        ended = Semaphore(0)

        class Peer(integration.API):
            def do_GET(self):
                prefix = "/api/v2/runners/me/browser-exit/tunnels/"
                if not self.path.startswith(prefix):
                    return super().do_GET()
                number = int(self.path[len(prefix):].split("/")[0].removeprefix("fixture-"))
                assert self.path == f"{prefix}fixture-{number}/ws?ticket={number + 1:064x}"
                accept(self, b'{"ok":true}')
                data = collect(self)
                uploaded.extend(n for n in OVERLAP if data == message("beta", n, True))
                together.wait()
                self.wfile.write(binary(PART))
                self.wfile.write(binary(END))
                try:
                    assert self.rfile.read(1) == b""
                except ConnectionResetError:
                    pass
                ended.release()

        def handle(route, data, key):
            if route == "runners/me/browser-exit/tunnels":
                assert key and data == dict(kind="model", attempt_id="a1", generation=5)
                grants.append(key)
                number = len(grants) - 1
                return 200, dict(tunnel_id=f"fixture-{number}", ticket=f"{number + 1:064x}")
            status, reply = original(route, data, key)
            if route == "jobs/claim" and reply["attempt"]:
                reply["attempt"].update(config=dict(harness="claude-code", runtime="claude"), subscriptions=[
                    dict(id="plan", runtime="claude", delivery="model_exit", exit_generation=5)])
            return status, reply

        hub.RequestHandlerClass = Peer
        hub.handle = handle
        integration.run(hub)
        assert (hub.root / "exchange-ok").exists()
        for _ in OVERLAP:
            assert ended.acquire(timeout=5), "a tunnel stayed open"
        assert len(set(grants)) == len(grants) == len(OVERLAP) and sorted(uploaded) == list(OVERLAP), (grants, uploaded)
        assert hub.completions["a1"]["outcome"] == "completed", hub.completions
        print("PASS overlapping model exchanges", flush=True)


for scenario in ("stream", "empty", "codex", "cut", "count", "survived", "offline", "stale", "redirect",
                 *ACCEPTED, *sorted(BAD), "disabled", "unsafe"):
    exercise(scenario)
for scenario in SEQUENCES:
    sequence(scenario)
overlap()
