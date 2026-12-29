"""A stand-in for the pi command, for tests/real_os*.py.

It speaks pi's line protocol and does what the message asks: [[do:NAME]] runs
the shell script do/NAME of the test's folder and answers with its output.
[[do:NAME;exit]] also ends the command once it has answered. A script called
hang-* never answers, and then not even the end of its input stops this."""
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys

ROOT = Path(sys.argv[0]).absolute().parent.parent


def send(**row):
    print(json.dumps(row), flush=True)


def work(message):
    asked = re.findall(r"\[\[do:([a-z0-9-]+)(;exit)?\]\]", message)
    if not asked:
        return "nothing to do", False
    name, leave = asked[-1]
    if name.startswith("hang-"):
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
    done = subprocess.run(["/bin/bash", str(ROOT / "do" / name)], capture_output=True, text=True, stdin=subprocess.DEVNULL)
    with (ROOT / "journal" / name).open("a") as log:
        log.write(json.dumps(dict(code=done.returncode, out=done.stdout, err=done.stderr[-4000:])) + "\n")
    return f"{name} ended with {done.returncode}.", bool(leave)


if sys.argv[1:] == ["--version"]:
    print("0.80.1")
    raise SystemExit
os.umask(0o022)
for line in sys.stdin:
    frame = json.loads(line)
    send(type="response", id=frame.get("id"), success=True, command=frame["type"])
    if frame["type"] == "abort":
        send(type="agent_settled", aborted=True)
    if frame["type"] != "prompt":
        continue
    text, leave = work(frame["message"])
    send(type="message_update", assistantMessageEvent={"type": "text_delta", "delta": text})
    send(type="message_end", message={"role": "assistant", "content": [{"type": "text", "text": text}],
                                      "usage": {"input": 10, "output": 4, "totalTokens": 14}})
    send(type="agent_settled")
    if leave:
        break
