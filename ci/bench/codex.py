"""A stand-in for `codex app-server` that plays script.py on the machine's own steady clock.

Usage: codex.py HOME [the words a runner gives codex]. It calls no model. Every line is written at a moment fixed
beforehand, counted from when the turn was asked for. The moment of each write goes to HOME/turns/NAME.json, on the
clock the client and the relay use."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parent))
import script  # noqa: E402

HOME = Path(sys.argv[1])
USAGE = dict(inputTokens=1000, cachedInputTokens=400, outputTokens=50, totalTokens=1050)
WRITING = threading.Lock()
HOLD = 60  # seconds a tool runs that is there to be stopped
BURNERS = 2 * len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else 2


def send(message, junk=None):
    """One line, after one of junk if there is any."""
    line = (json.dumps(message) + "\n").encode()
    with WRITING:
        if junk is not None:
            sys.stdout.buffer.write(junk + b"\n")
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
        plan = script.parts(work, name) if work else []
        # The client cuts the road at a moment of this turn's own clock.
        (HOME / f"turns/{name}.asked").write_text(str(asked))
        stamps, here, tools, first_asked = [], dict(threadId=thread, turnId=turn), [], asked
        # This turn may die with its runner, so what it wrote is noted as it goes. A line for each time it was asked.
        log = (HOME / f"turns/{name}.log").open("a", buffering=1) if work in ("steady", *script.JUNK) else None
        if log:
            log.write(f"asked {asked}\n")
        for at, what, detail in plan:
            wait = asked / 1e9 + at / 1000 - time.monotonic()
            if wait > 0 and stop.wait(wait) or stop.is_set():
                self.end(thread, turn, name, "interrupted", first_asked, stamps, tools)
                return
            if what in ("hold", "burn"):
                # A command that does real work until something ends it: a sleeper to be stopped, or a build that wants
                # every processor twice.
                command = ["/bin/sleep", "600"] if what == "hold" else ["/bin/sh", "-c", "while :; do :; done"]
                tools = [subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL)
                         for _ in range(1 if what == "hold" else BURNERS)]
                item = dict(type="commandExecution", id=f"c0-{turn}", command="ls -l folder-0", cwd=cwd, status="inProgress")
                stamps.append((what, time.monotonic_ns()))
                send(dict(method="item/started", params=dict(here, item=item)))
                part = HOME / f"turns/{name}.part"
                part.write_text(" ".join(str(tool.pid) for tool in tools))
                part.rename(HOME / f"turns/{name}.tools")
                begin, end = time.monotonic(), HOME / f"turns/{name}.release"
                while not stop.wait(.02) and not end.exists() and (what == "burn" or time.monotonic() < begin + HOLD):
                    pass
                asked += time.monotonic_ns() - stamps[-1][1]  # the rest of the turn comes that much later
                if not stop.is_set():
                    tools = self.kill(tools)
                continue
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
                number, size = detail
                item = dict(type="commandExecution", id=f"c{number}-{turn}", command=f"ls -l folder-{number}", cwd=cwd)
                item |= dict(status="inProgress") if what == "tool" else dict(
                    status="completed", exitCode=0, aggregatedOutput=script.result(number, size))
                message = dict(method="item/started" if what == "tool" else "item/completed", params=dict(here, item=item))
            stamps.append((what, time.monotonic_ns()))
            # Every fifth line of a turn with junk comes after a bad one.
            count, junk = len(stamps), script.JUNK.get(work)
            send(message, junk[count // 5 % len(junk)] if junk and count % 5 == 0 else None)
            if log and what == "piece":
                log.write(f"{detail[1][:4]} {stamps[-1][1]}\n")
        # Codex counts a thread's tokens from its beginning, whoever started its process.
        ledger = self.threads / thread
        before = json.loads(ledger.read_text() or "{}")
        total = {key: before.get(key, 0) + count for key, count in USAGE.items()}
        ledger.write_text(json.dumps(total))
        send(dict(method="thread/tokenUsage/updated", params=dict(here, tokenUsage=dict(total=total, last=USAGE))))
        self.end(thread, turn, name, "completed", first_asked, stamps, tools)

    @staticmethod
    def kill(tools):
        for tool in tools:
            tool.kill()
            tool.wait()
        return []

    def end(self, thread, turn, name, status, asked, stamps, tools):
        """Like Codex, a turn that is interrupted first ends the commands it runs."""
        self.stops.pop(turn, None)
        self.kill(tools)
        ended = time.monotonic_ns()
        send(dict(method="turn/completed", params=dict(threadId=thread, turn=dict(id=turn, status=status))))
        part = HOME / f"turns/{name}.part"
        part.write_text(json.dumps(dict(asked=asked, stamps=stamps, ended=ended, process=os.getpid(), status=status)))
        part.rename(HOME / f"turns/{name}.json")

    def steer(self, number, params, at):
        """A message for a running turn. Codex answers, and then shows the message as part of the turn: only that
        proves that the model has it."""
        turn, words = params.get("expectedTurnId"), " ".join(part.get("text", "") for part in params.get("input", []))
        if turn not in self.stops:
            send(dict(id=number, error=dict(code=-32600, message="no active turn to steer")))
            return
        for name, _ in script.ASK.findall(words)[-1:]:
            with (HOME / f"turns/{name}.steered").open("a") as file:
                file.write(f"{at}\n")
        send(dict(id=number, result=dict(turnId=turn)))
        item = dict(type="userMessage", id=f"u{at}", clientId=params.get("clientUserMessageId"), content=params.get("input", []))
        for method in ("item/started", "item/completed"):
            send(dict(method=method, params=dict(threadId=params.get("threadId"), turnId=turn, item=item)))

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
            if method == "turn/steer":
                self.steer(message["id"], params, asked)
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
