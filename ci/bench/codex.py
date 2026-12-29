"""A stand-in for `codex app-server` that plays script.py on the machine's own steady clock.

Usage: codex.py HOME [the words a runner gives codex]. It calls no model. Every line is written at a moment fixed
beforehand, counted from when the turn was asked for. The moment of each write goes to HOME/turns/NAME.json, on the
clock the client and the relay use."""
import json
import os
from pathlib import Path
import re
import shutil
import sys
import threading
import time
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parent))
import script  # noqa: E402

HOME = Path(sys.argv[1])
USAGE = dict(inputTokens=1000, cachedInputTokens=400, outputTokens=50, totalTokens=1050)
WRITING = threading.Lock()


def send(message):
    line = (json.dumps(message) + "\n").encode()
    with WRITING:
        sys.stdout.buffer.write(line)
        sys.stdout.buffer.flush()


class Server:
    def __init__(self):
        self.stops = {}
        self.threads = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex") / "bench-threads"
        self.threads.mkdir(parents=True, exist_ok=True)

    def play(self, thread, turn, text, cwd, asked):
        stop, name, work = self.stops[turn], "unknown", ""
        if found := script.ASK.findall(text):
            name, work = found[-1]
        # The client cuts the road at a moment of this turn's own clock.
        (HOME / f"turns/{name}.asked").write_text(str(asked))
        stamps, here = [], dict(threadId=thread, turnId=turn)
        for at, what, detail in script.parts(work) if work else []:
            wait = asked / 1e9 + at / 1000 - time.monotonic()
            if wait > 0 and stop.wait(wait) or stop.is_set():
                send(dict(method="turn/completed", params=dict(threadId=thread, turn=dict(id=turn, status="interrupted"))))
                return
            if what == "picture":
                (Path(cwd) / "artifacts").mkdir(exist_ok=True)
                shutil.copyfile(HOME / f"pictures/{name}.png", Path(cwd) / f"artifacts/{name}.png")
                continue
            if what == "piece":
                message = dict(method="item/agentMessage/delta", params=dict(
                    here, itemId=f"m{detail[0]}-{turn}", delta=detail[1]))
            elif what == "said":
                message = dict(method="item/completed", params=dict(here, item=dict(
                    type="agentMessage", id=f"m{detail[0]}-{turn}", text=detail[1], phase=detail[2])))
            else:
                item = dict(type="commandExecution", id=f"c{detail}-{turn}", command=f"ls -l folder-{detail}", cwd=cwd)
                item |= dict(status="inProgress") if what == "tool" else dict(
                    status="completed", exitCode=0, aggregatedOutput=script.result(detail))
                message = dict(method="item/started" if what == "tool" else "item/completed", params=dict(here, item=item))
            stamps.append((what, time.monotonic_ns()))
            send(message)
        # Codex counts a thread's tokens from its beginning, whoever started its process.
        ledger = self.threads / thread
        before = json.loads(ledger.read_text() or "{}")
        total = {key: before.get(key, 0) + count for key, count in USAGE.items()}
        ledger.write_text(json.dumps(total))
        send(dict(method="thread/tokenUsage/updated", params=dict(here, tokenUsage=dict(total=total, last=USAGE))))
        ended = time.monotonic_ns()
        send(dict(method="turn/completed", params=dict(threadId=thread, turn=dict(id=turn, status="completed"))))
        part = HOME / f"turns/{name}.part"
        part.write_text(json.dumps(dict(asked=asked, stamps=stamps, ended=ended, process=os.getpid())))
        part.rename(HOME / f"turns/{name}.json")

    def answer(self, method, params):
        thread = str(params.get("threadId") or "")
        if method in ("thread/start", "thread/fork"):
            thread = str(uuid.uuid4())
            (self.threads / thread).write_text("{}")
            return dict(thread=dict(id=thread))
        if method == "thread/resume":
            if not re.fullmatch(r"[0-9a-f-]{36}", thread) or not (self.threads / thread).exists():
                raise LookupError("no rollout found for thread id " + thread)
            return dict(thread=dict(id=thread))
        if method == "turn/steer":
            return dict(turnId=params.get("expectedTurnId"))
        if method == "turn/interrupt":
            if stop := self.stops.get(params.get("turnId")):
                stop.set()
        if method == "thread/goal/clear":
            return dict(cleared=True)
        if method == "thread/backgroundTerminals/list":
            return dict(data=[])
        return {}

    def serve(self):
        for line in sys.stdin.buffer:
            asked = time.monotonic_ns()
            message = json.loads(line)
            if message.get("id") is None or "method" not in message:
                continue
            method, params = message["method"], message.get("params") or {}
            if method == "turn/start":
                turn, thread = str(uuid.uuid4()), str(params.get("threadId") or "")
                self.stops[turn] = threading.Event()
                text = " ".join(part.get("text", "") for part in params.get("input", []))
                send(dict(id=message["id"], result=dict(turn=dict(id=turn))))
                send(dict(method="turn/started", params=dict(threadId=thread, turn=dict(id=turn))))
                threading.Thread(target=self.play, args=(thread, turn, text, params.get("cwd") or os.getcwd(), asked),
                                 daemon=True).start()
                continue
            try:
                send(dict(id=message["id"], result=self.answer(method, params)))
            except LookupError as error:
                send(dict(id=message["id"], error=dict(code=-32600, message=str(error))))


words = sys.argv[2:]
if "--version" in words:
    print("codex-cli 99.0.0")
elif words[:2] == ["login", "status"]:
    print("Logged in using an API key")
elif "app-server" in words:
    Server().serve()
else:
    sys.exit(2)
