#!/usr/bin/env python3
"""What a runner does around its turns, against the real Tico hub.

    TICO_SOURCE=... TICO_PYTHON=... tests/real_jobs.py RUNNER [CASE...]

The company, the computers and the provider are those of `real_hub.py`."""
import base64
import contextlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import inspect
import io
import json
import os
from pathlib import Path
import pwd
import sqlite3
import subprocess
import sys
import tarfile
import threading
import time
import urllib.error
from urllib.parse import quote
import urllib.request

sys.dont_write_bytecode = True
import real_hub  # noqa: E402
from real_hub import answered, attempts, case, events, in_order, one_answer, replies  # noqa: E402
from real_hub_server import Refused, eventually  # noqa: E402

real_hub.CASES.clear()
LONGEST = 200_000  # characters the hub takes in one reply
CUT = "\n\n(This reply was too long to post whole. The rest is in the run's own log.)"


def packed(**files):
    held = io.BytesIO()
    with tarfile.open(fileobj=held, mode="w:gz") as tar:
        for name, text in files.items():
            entry = tarfile.TarInfo(name.replace("__", "."))
            entry.size = len(text.encode())
            tar.addfile(entry, io.BytesIO(text.encode()))
    return base64.b64encode(held.getvalue()).decode()


def unpacked(text):
    with tarfile.open(fileobj=io.BytesIO(base64.b64decode(text))) as tar:
        return {entry.name.removeprefix("./"): tar.extractfile(entry).read().decode() for entry in tar if entry.isfile()}


def processes(words):
    """The commands on this computer that hold these words, without this search."""
    found = []
    for folder in Path("/proc").iterdir():
        if folder.name.isdigit() and int(folder.name) != os.getpid():
            try:
                line = (folder / "cmdline").read_bytes().replace(b"\0", b" ").decode(errors="replace")
            except OSError:
                continue
            if words in line:
                found.append(line[:200])
    return found


class Job:
    """One command that Ana asks to run on a computer of the Pool."""

    def __init__(self, hub, command, **asked):
        self.hub = hub
        self.id = hub.call("POST", "compute/jobs", dict(command=command, **{"memory_gb": .25, "disk_gb": .1, **asked}))["id"]

    def row(self):
        return self.hub.rows("SELECT * FROM compute_jobs WHERE id=?", self.id)[0]

    def log(self):
        return self.hub.call("GET", "compute/jobs/" + self.id)["log"]

    def runs(self, seconds=90):
        return eventually(lambda: self.row()["started_at"], seconds, lambda: f"it did not start: {self.row()}")

    def ended(self, state, seconds=120):
        row = eventually(lambda: self.row()["ended_at"] and self.row(), seconds, lambda: f"it did not end: {self.row()}")
        print("  job", row["name"], "->", row["state"], row["exit_code"], row["reason"])
        assert row["state"] == state, (row, self.log())
        return row


@case
def readings_and_jobs_of_the_pool(company):
    """The hub sees how busy the computer is, and by that gives it commands to run. One case, because the hub takes a
    computer that left for online for two minutes and could give it the next job."""
    hub, computer = company.hub, company.computer("pool").enrol().start()
    print("  waiting for the first readings")
    seen = eventually(lambda: hub.rows("SELECT * FROM runner_load_samples WHERE runner_id=?", computer.id), 150,
                      "the hub was told no readings")[0]
    point = hub.rows("SELECT * FROM perf_points WHERE runner_id=? AND disk_total>0", computer.id)[0]
    total = int(Path("/proc/meminfo").read_text().split()[1]) * 1024
    assert seen["mem_total"] == total and total * .02 < seen["mem_used"] < total and 0 <= seen["cpu_pct"] <= 100, seen
    assert 0 < point["disk_free"] < point["disk_total"], point
    named = [row["key"] for row in hub.rows("SELECT * FROM perf_usage WHERE runner_id=? AND kind='proc'", computer.id)]
    print("  busiest", named)
    assert named

    hub.call("POST", "pools", dict(name="Default", slug="default"))
    hub.call("POST", "pools/default/members", dict(runner_id=computer.id))
    # Files in, files out, the log and the exit code. A command can have many lines.
    good = Job(hub, "read word < in.txt\necho \"read $word\"\nprintf '%s' \"$word\" | tr a-z A-Z > \"$OUT/up.txt\"\nenv > \"$OUT/env.txt\"",
               name="good", files_base64=packed(in__txt="acme\n"))
    bad = Job(hub, "echo before; exit 3", name="bad")
    late = Job(hub, "sleep 3171", name="late", hours=.001)
    good.ended("done")
    assert good.row()["exit_code"] == 0 and good.log().strip() == "read acme", (good.row(), good.log())
    out = unpacked(hub.call("GET", f"compute/jobs/{good.id}/output")["output_base64"])
    assert out["up.txt"] == "ACME", out
    token = computer.settings()["token"]
    assert token not in out["env.txt"] and "fixture-openai-key" not in out["env.txt"], "a job was given a key"
    assert bad.ended("failed")["exit_code"] == 3 and bad.log().strip() == "before", bad.log()
    assert "limit" in late.ended("failed")["reason"], late.row()

    large = Job(hub, "exec python3 -c \"import time; held = b'x' * (900 << 20); time.sleep(3172)\"", name="large")
    stopped = Job(hub, "sleep 3173 & echo started; wait", name="stopped")
    stopped.runs()
    eventually(lambda: processes("sleep 3173"), 30, "the command did not begin")
    hub.call("POST", f"compute/jobs/{stopped.id}/stop", {})
    stopped.ended("stopped")
    assert "memory" in large.ended("failed")["reason"], large.row()
    eventually(lambda: not processes("sleep 317"), 20, lambda: processes("sleep 317"))

    # The runner is killed under two commands. One may run again and finds what it left. The other may not.
    once = Job(hub, "echo began; sleep 3174", name="once")
    again = Job(hub, "if [ -e mark ]; then echo again; exit 0; fi; touch mark; sleep 3175", name="again", restartable=True)
    once.runs(), again.runs()
    eventually(lambda: processes("sleep 3174") and processes("sleep 3175"), 30, "the commands did not begin")
    computer.kill()
    computer.start()
    assert "unknown outcome" in once.ended("failed", 180)["reason"], once.row()
    again.ended("done", 240)
    assert again.log().strip() == "again" and again.row()["starts"] == 2, (again.row(), again.log())
    eventually(lambda: not processes("sleep 317"), 20, lambda: processes("sleep 317"))

    def left():
        return [str(path) for name in ("jobs", "compute-jobs") for folder in computer.home.rglob(name)
                if folder.is_dir() for path in folder.iterdir()]
    eventually(lambda: not left(), 60, left)
    assert token not in computer.log.read_text(errors="replace")
    bot = computer.bot("pool")
    one_answer(hub, bot.do("after"), "after")


@case
def a_reply_longer_than_the_hub_takes(company):
    """The person reads its beginning, and a note that the rest is missing."""
    hub, computer = company.hub, company.computer("long").enrol().start()
    bot = computer.bot("long")
    message = bot.do("long", long=250_000)
    runs = answered(hub, message, 120)
    assert len(runs) == 1 and runs[0]["state"] in real_hub.GOOD, [(run["state"], run["outcome"]) for run in runs]
    in_order(hub, runs[0])
    said = replies(hub, message, "long")
    assert len(said) == 1 and len(said[0]) == LONGEST, [len(text) for text in said]
    assert said[0] == ("done long " + "\u00e9" * 250_000)[:LONGEST - len(CUT)] + CUT, said[0][-200:]
    one_answer(hub, bot.do("next"), "next")


@case
def an_event_larger_than_the_hub_takes(company):
    """Three million characters in one message on the way do not cost the turn its answer."""
    hub, computer = company.hub, company.computer("wide").enrol().start()
    bot = computer.bot("wide")
    length = 3_000_000
    message = bot.do("wide", note=length)
    # one_answer also checks contiguous sequence numbers and the exact conversation reply.
    run = one_answer(hub, message, "wide", seconds=120)
    rows = events(hub, run)
    sizes = [len(row["payload"]) for row in rows]
    print("  largest event kept", max(sizes))
    assert max(sizes) > 100_000, sizes
    note, answer = [json.loads(row["payload"]) for row in rows if row["kind"] == "message"]
    assert note.get("progress") is True and note["final"] is False
    assert answer["final"] is True and answer["text"] == "done wide"
    text = note["text"]
    marker = "\n\n(Cut here: this was too large to send whole.)"
    prefix = text.removesuffix(marker)
    assert 100_000 < len(prefix) <= length, len(prefix)
    assert prefix == "n" * len(prefix), prefix[:80]
    assert text.endswith(marker) == (len(prefix) < length), text[-80:]
    one_answer(hub, bot.do("next"), "next")


@case
def what_went_wrong_in_a_run(company):
    """The hub keeps a provider's error output and the calls that failed, apart from the run's events."""
    hub, computer = company.hub, company.computer("wrong").enrol().start()
    bot = computer.bot("wrong")

    def kept(run, ready):
        def held():
            rows = hub.rows("SELECT stderr_tail, failed_tools FROM attempt_diagnostics WHERE attempt_id=?", run["id"])
            return dict(stderr_tail=rows[0]["stderr_tail"] or "", failed_tools=json.loads(rows[0]["failed_tools"] or "[]")) if rows else {}
        def look():
            found = held()
            return found if found and ready(found) else None
        return eventually(look, 90, lambda: f"the hub keeps of the run only {held()}")

    # The old runner drops what a kept process says in the last second of a turn, so there each turn goes on for two.
    pieces = 100 if company.reference else 1
    run = one_answer(hub, bot.do("wrong", complain="the disk is nearly full", shown="echo no such plan >&2; exit 4", stream=pieces), "wrong")
    found = kept(run, lambda row: row["failed_tools"] and row["stderr_tail"])
    assert "the disk is nearly full" in found["stderr_tail"], found["stderr_tail"]
    call, = found["failed_tools"]
    assert call["exit_code"] == 4 and call["tool"] == "shell", call
    assert "exit 4" in call["command"] and "no such plan" in call["output_tail"], call
    assert not any("the disk is nearly full" in row["payload"] for row in events(hub, run))

    # The next turn of a kept process starts with an empty page. The old runner repeats the earlier turn's lines.
    run = one_answer(hub, bot.do("clean", complain="one more thing", stream=pieces), "clean")
    found = kept(run, lambda row: row["stderr_tail"])
    assert "one more thing" in found["stderr_tail"], found["stderr_tail"]
    assert company.reference or "nearly full" not in found["stderr_tail"], found["stderr_tail"]

    # A process that ends says why on its way out.
    message = bot.do("gone", complain="the engine stopped", die="7")
    run = eventually(lambda: next((row for row in attempts(hub, message) if row["state"] not in ("leased", "running")), None),
                     120, "the run whose process ended")
    assert run["state"] not in real_hub.GOOD, run["state"]
    found = kept(run, lambda row: row["stderr_tail"])
    assert "the engine stopped" in found["stderr_tail"], found["stderr_tail"]


# Fills memory until the kernel says that nine tenths of it are in use, and holds it until its input closes.
FILL = """
import sys
def share():
    seen = {line.split(':')[0]: int(line.split()[1]) for line in open('/proc/meminfo')}
    return 1 - seen['MemAvailable'] / seen['MemTotal']
kept = []
while share() < .9:
    kept.append(b'x' * (32 << 20))
print(round(share() * 100), flush=True)
sys.stdin.read()
"""


@case
def full_memory_holds_a_new_turn(company):
    """A computer that is out of memory says so and starts nothing. It starts the turn when there is room again."""
    hub, computer = company.hub, company.computer("full").enrol().start()
    bot = computer.bot("full")
    one_answer(hub, bot.do("before"), "before")
    # The first thing the kernel would end is the filler, not the hub or the runner.
    filler = subprocess.Popen(["choom", "-n", "1000", "--", sys.executable, "-c", FILL], stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, text=True)
    try:
        print("  memory in use", filler.stdout.readline().strip(), "%")
        message = bot.do("waits")

        def reason():
            found = hub.rows("SELECT p.wait_reason FROM start_places p JOIN attempts a ON a.id=p.attempt_id "
                             "JOIN jobs j ON j.id=a.job_id WHERE j.message_id=?", message["id"])
            return found and found[0]["wait_reason"].startswith("computer busy: memory ") and found[0]["wait_reason"]
        print("  the hub was told:", eventually(reason, 60, lambda: f"no word on the wait {attempts(hub, message)}"))
        time.sleep(10)
        assert not computer.journal("start", "waits"), "a turn started with no memory left"
        assert filler.poll() is None, "the filler ended early"
    finally:
        filler.kill()
        filler.wait()
    began = time.monotonic()
    one_answer(hub, message, "waits", seconds=120)
    print("  answered %.1f s after there was room" % (time.monotonic() - began))


# Stands in for the Python of the installation. The real programs would talk to a vendor.
SIDE_PYTHON = """#!{python}
import json, os, signal, sys, time
from pathlib import Path
root, name = Path({root!r}), sys.argv[-1]
def note(what):
    with open(root / "side", "a") as out:
        out.write(json.dumps([name, what, sys.argv[1:-1], os.environ.get("TICO_SIDE_JOBS"), os.getcwd()]) + chr(10))
def stop(*_):
    note("stop")
    sys.exit(0)
if sys.argv[1:3] != ["-m", "runner_support"] or name not in ("importers", "close-calls"):
    os.execv({python!r}, [{python!r}, *sys.argv[1:]])
signal.signal(signal.SIGTERM, stop)
note("start")
print("side job says", name, flush=True)
while not (root / ("crash-" + name)).exists():
    time.sleep(.05)
(root / ("crash-" + name)).unlink()
sys.exit(7)
"""


@case
def importers_run_where_the_hub_wants_them(company):
    """In Tico's own image the runner looks after the meeting importers and the Close import."""
    hub, computer = company.hub, company.computer("side").enrol()
    python = computer.root / "side-bin" / "python"
    python.parent.mkdir()
    python.write_text(SIDE_PYTHON.format(python=str(real_hub.PYTHON), root=str(computer.root)))
    python.chmod(0o755)
    computer.env.update(TICO_RUNNER_PYTHON=str(python), TICO_SIDE_JOBS="1", TICO_SIDE_JOBS_POLL="1")
    secrets = computer.projects / "secrets"
    secrets.mkdir(mode=0o700)
    (secrets / "close-calls.env").write_text("# acme\nCLOSE_API_KEY='fixture'\n")

    def notes(name, what):
        path = computer.root / "side"
        return [row for row in map(json.loads, path.read_text().splitlines()) if row[:2] == [name, what]] if path.exists() else []

    def zoom():
        return next(row for row in hub.call("GET", "meeting-importers")["importers"] if row["source"] == "zoom")

    computer.start()
    began = eventually(lambda: notes("close-calls", "start"), 60, "the Close import did not start")[0]
    assert began[2] == ["-m", "runner_support", "--config", str(computer.config)], began
    assert began[3] is None and began[4] == str(real_hub.runner_root(computer.runner)), began
    assert not notes("importers", "start"), "an importer runs that nobody asked for"
    hub.call("POST", "meeting-importers/zoom", dict(enabled=True, runner_id=computer.id))
    eventually(lambda: notes("importers", "start"), 30, "the importers did not start")
    # A crash shows in Settings, and the program is started again after its wait.
    (computer.root / "crash-importers").touch()
    eventually(lambda: zoom()["error_code"] == "sync_error", 30, zoom)
    print("  Settings says", zoom()["status"], "-", zoom()["error"])
    eventually(lambda: len(notes("importers", "start")) == 2, 40, "the importers did not start again")
    hub.call("POST", "meeting-importers/zoom", dict(enabled=False))
    eventually(lambda: notes("importers", "stop"), 30, "the importers run on after they were turned off")
    assert "side job says" in computer.log.read_text(errors="replace"), "what a side job says is not in the log"
    assert len(notes("close-calls", "start")) == 1 and not notes("close-calls", "stop")
    assert computer.stop() == 0
    assert notes("close-calls", "stop"), "the Close import was not asked to stop"
    assert not processes("side-bin/python"), processes("side-bin/python")


# Stands in for Claude Code. It notes what it was given and answers as its print mode does.
CLAUDE = """#!{python}
import json, os, sys, time
from pathlib import Path
root = Path({root!r})
if "-p" not in sys.argv:
    print("2.9.9 (Claude Code)")
    sys.exit(0)
given = sys.stdin.read()
with open(root / "prompts", "a") as out:
    out.write(json.dumps(dict(args=sys.argv[1:], env=dict(os.environ), given=given)) + chr(10))
while (root / "hold").exists():
    time.sleep(.05)
print(json.dumps(dict(type="result", subtype="success", is_error=False, result=json.dumps(dict(ask={ask!r})))))
"""


@case
def an_inbox_summary_on_the_persons_own_plan(company):
    """Ana's Inbox is summed up by Claude on her own computer, with her own plan and nothing else of the computer's."""
    hub, computer = company.hub, company.computer("sums").enrol()
    ask, plan = "Say whether forty two anvils are enough.", "sk-ant-oat01-" + "fixture" * 6
    claude = computer.bin / "claude"
    claude.write_text(CLAUDE.format(python=sys.executable, root=str(computer.root), ask=ask))
    claude.chmod(0o755)
    computer.env["ANTHROPIC_API_KEY"] = "fixture-ambient-key"
    computer.start()
    bot = computer.bot("sums")
    hub.call("POST", "model-subscriptions", dict(kind="claude_token", name="Ana's plan", secret=plan))
    one_answer(hub, bot.do("first"), "first")
    hub.call("PUT", "inbox/rules", dict(rewrite=dict(enabled=True, model="claude-haiku-5-5", pool="claude-plan")))

    def prompts():
        path = computer.root / "prompts"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def summed(name):
        # A person's open Inbox asks. The answer is kept for the next time. It also holds what the other cases left there.
        hub.call("GET", "inbox")
        kept = hub.rows("SELECT * FROM inbox_rewrites WHERE person_id='human:ana' AND ask=? ORDER BY rewritten_at", ask)
        return kept and [row for row in prompts() if f"done {name}" in row["given"]] and kept

    def left():
        """Files of this computer that hold the plan's token."""
        return [str(path) for top in (computer.home, computer.projects) for path in top.rglob("*")
                if path.is_file() and not path.is_symlink() and plan.encode() in path.read_bytes()]

    began = time.monotonic()
    first = eventually(lambda: summed("first"), 90, lambda: f"no summary, prompts {len(prompts())}")
    print("  summed up after %.1f s" % (time.monotonic() - began))
    seen = next(row for row in prompts() if "done first" in row["given"])
    assert seen["env"]["CLAUDE_CODE_OAUTH_TOKEN"] == plan and plan not in json.dumps(seen["args"])
    foreign = {"ANTHROPIC_API_KEY", "OPENAI_API_KEY", "HUB_TOKEN"} & set(seen["env"])
    assert not foreign and seen["env"]["HOME"] != str(computer.home), (foreign, seen["env"]["HOME"])
    assert computer.settings()["token"] not in json.dumps(seen)
    eventually(lambda: not left(), 20, left)

    # The runner is killed in the middle of one. Nothing of it stays, and the next one is answered.
    (computer.root / "hold").touch()
    one_answer(hub, bot.do("second"), "second")
    count = len(prompts())
    eventually(lambda: hub.call("GET", "inbox") and len(prompts()) > count, 90, "no second prompt")
    computer.kill()
    (computer.root / "hold").unlink()
    computer.start()
    one_answer(hub, bot.do("third"), "third")
    def newer():
        kept = summed("third")
        return kept and kept[-1]["rewritten_at"] > first[-1]["rewritten_at"]
    eventually(newer, 120, lambda: f"no summary after the crash, prompts {len(prompts())}")
    eventually(lambda: not left(), 20, left)
    assert plan not in computer.log.read_text(errors="replace")
    hub.call("PUT", "inbox/rules", dict(rewrite=dict(enabled=False)))


# Claude Code whose Bash tool starts a command in the background and leaves it. The command ends when it is told to.
WAITING_CLAUDE = """#!{python}
import json, os, re, subprocess, sys
from pathlib import Path
root, words = Path({root!r}), sys.argv[1:]
if "--input-format" not in words:
    print(json.dumps(dict(loggedIn=True, authMethod="claude.ai")) if "auth" in words else "2.1.296 (Claude Code)")
    sys.exit(0)
session = words[words.index("--session-id" if "--session-id" in words else "--resume") + 1]
def send(**row):
    print(json.dumps(row), flush=True)
def answer(text):
    send(type="assistant", session_id=session, message=dict(id="m" + str(os.getpid()), model="claude-opus-5-6",
         content=[dict(type="text", text=text)]))
    send(type="result", subtype="success", session_id=session, is_error=False, num_turns=1, stop_reason="end_turn", result=text,
         usage=dict(input_tokens=2, output_tokens=1))
for line in sys.stdin:
    frame = json.loads(line)
    if frame["type"] == "control_request":
        send(type="control_response", response=dict(subtype="success", request_id=frame["request_id"], response=dict()))
    if frame["type"] != "user":
        continue
    given = json.dumps(frame["message"])
    # The agent's own token, or the file that holds it.
    token = os.environ.get("HUB_TOKEN", "")
    if token.startswith("tico-file:"):
        token = Path(token.removeprefix("tico-file:")).read_text().strip()
    asked = ([("", "told")] if "have ended" in given else re.findall("acme-claude ([a-z]+) ([a-z]+)", given))[-1]
    with open(root / "prompts", "a") as out:
        out.write(json.dumps(dict(name=asked[1], given=given, token=token)) + chr(10))
    send(type="system", subtype="init", session_id=session)
    send(type="user", uuid=frame.get("uuid"), isReplay=True, session_id=session, message=frame["message"])
    if asked[0] == "leave":
        name = asked[1]
        (root / "tasks").mkdir(exist_ok=True)
        command = "echo checks began; while [ ! -e " + str(root / ("release-" + name)) + " ]; do sleep .1; done; echo two checks failed, token $ACME_SEEN; exit 3"
        send(type="assistant", session_id=session, message=dict(id="call", model="claude-opus-5-6", content=[dict(type="tool_use",
             id="toolu_" + name, name="Bash", input=dict(command=command, description="Acme checks " + name, run_in_background=True))]))
        with open(root / "tasks" / (name + ".output"), "wb") as out:
            shell = subprocess.Popen(["/bin/sh", "-c", command], stdin=subprocess.DEVNULL, stdout=out, stderr=out, start_new_session=True,
                                     env=dict(os.environ, ACME_SEEN=token))
        # Nobody waits for this one, so it ends with the turn.
        subprocess.Popen(["sleep", "3181"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        (root / ("pid-" + name)).write_text(str(shell.pid))
        send(type="user", session_id=session, message=dict(role="user", content=[dict(type="tool_result", tool_use_id="toolu_" + name, content="Running in the background")]))
        send(type="system", subtype="background_tasks_changed", session_id=session, tasks=[dict(task_id=name, tool_use_id="toolu_" + name,
             task_type="local_bash", description="Acme checks " + name)])
    answer("done " + asked[1])
"""


@case
def commands_that_outlive_their_turn(company):
    """A turn that only waits for a command it started ends with its answer. The command runs on, also when the runner
    is killed, and its end wakes the agent once."""
    hub, computer = company.hub, company.computer("outlive").enrol()
    claude = computer.bin / "claude"
    claude.write_text(WAITING_CLAUDE.format(python=sys.executable, root=str(computer.root)))
    claude.chmod(0o755)
    computer.env["ANTHROPIC_API_KEY"] = "fixture-anthropic-key"
    providers = hub.call("GET", "providers")
    hub.call("PUT", "providers", dict(enabled=["openai", "anthropic"], runtime="", model="",
                                      expected_revision=providers.get("revision", 0)))
    computer.start()
    bot = computer.bot("outlive", harness="claude", model="claude-opus-5-6")
    # The hub takes this setting from an agent's own file and has no request for it. Five minutes is the usual wait.
    hub.stop()
    with contextlib.closing(sqlite3.connect(hub.data / "hub.sqlite")) as store, store:
        done = store.execute("UPDATE bot_settings SET extra=json_set(extra,'$.background_wait_s',3) "
                             "WHERE bot_id=(SELECT id FROM bots WHERE slug='outlive')")
        assert done.rowcount == 1
    hub.start()

    def prompts():
        path = computer.root / "prompts"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def alive(name):
        return Path("/proc", (computer.root / f"pid-{name}").read_text()).exists()

    def left(name):
        began = time.monotonic()
        run, = answered(hub, bot.say(f"acme-claude leave {name}"), 90)
        print("  the turn ended after %.1f s" % (time.monotonic() - began), run["state"], run["final_text"])
        assert run["state"] in real_hub.GOOD and run["final_text"] == f"done {name}", run
        in_order(hub, run)
        note, = [json.loads(row["payload"]) for row in events(hub, run) if "background_wait" in row["payload"]]
        assert note["background_wait"]["kept"] == 1 and note["background_wait"]["commands"] == 1, note
        eventually(lambda: not processes("sleep 3181"), 20, lambda: processes("sleep 3181"))
        assert alive(name), "the command ended with its turn"
        return run

    def told(run, name, seconds=60):
        """What the agent is told when the command has ended."""
        (computer.root / f"release-{name}").touch()
        eventually(lambda: hub.rows("SELECT * FROM events WHERE action='attempt.background-done' AND target=?", run["id"]),
                   seconds, "the hub was not told that the command ended")
        def woken():
            return [row["given"] for row in prompts() if "have ended" in row["given"] and f"Acme checks {name}" in row["given"]]
        eventually(woken, 90, lambda: [row["given"][-600:] for row in prompts()])
        assert run["id"] and len(woken()) == 1, woken()
        return woken()[0]

    first = left("one")
    # The next turn hears that the command still runs, so it does not start it again.
    answered(hub, bot.say("acme-claude say between"), 90)
    seen = next(row for row in prompts() if row["name"] == "between")["given"]
    assert "Acme checks one" in seen and "Do not start them again" in seen, seen[-1500:]
    said = told(first, "one")
    assert "exit 3" in said and "two checks failed" in said, said[-1500:]
    tokens = {row["token"] for row in prompts()} - {""}
    assert tokens, "the stand-in never saw a token"
    assert "two checks failed, token" in said and not any(token in said for token in tokens), "the agent's token is in what the command said"

    second = left("two")
    computer.kill()
    computer.start()
    time.sleep(5)
    assert alive("two"), "the next runner ended a command it was to watch"
    said = told(second, "two", 90)
    print("  after a restart:", said[said.index("have ended"):][:700])
    assert not any(row["token"] and row["token"] in said for row in prompts()), "the agent's token is in what the command said"
    for name in ("one", "two"):
        assert not alive(name)


# Codex with a login that can be made and dropped. It notes which folder each question was about.
SIGNED = """#!{python}
import json, os, sys
from pathlib import Path
root, words = Path({root!r}), [word for word in sys.argv[1:] if word in ("login", "logout", "status")]
if not words:
    os.execv(root / "bin/codex-acme", [str(root / "bin/codex-acme"), *sys.argv[1:]])
home = Path(os.environ.get("CODEX_HOME") or Path(os.environ["HOME"]) / ".codex")
with open(root / "logins", "a") as out:
    out.write(json.dumps([words, str(home)]) + chr(10))
if words == ["login"]:
    (home / "signed-in").touch()
elif words == ["logout"]:
    (home / "signed-in").unlink()
elif not (home / "signed-in").exists():
    print("Not logged in")
    sys.exit(1)
else:
    print("Logged in using ChatGPT")
"""


@case
def a_computer_with_a_login_folder_of_its_own(company):
    """A person gives the runner logins of its own. Its turns, its report and a sign-out use them, never the person's."""
    hub, computer = company.hub, company.computer("apart").enrol()
    computer.env.pop("OPENAI_API_KEY")
    (computer.bin / "codex").rename(computer.bin / "codex-acme")
    (computer.bin / "codex").write_text(SIGNED.format(python=sys.executable, root=str(computer.root)))
    (computer.bin / "codex").chmod(0o755)
    persons = computer.home / ".codex/signed-in"
    persons.parent.mkdir()
    persons.touch()
    (computer.home / ".gitconfig").write_text("[user]\n\tname = Ana\n")

    def said(*words, code=0):
        done = computer.command("profile", *words)
        assert done.returncode == code, (words, done.returncode, done.stdout, done.stderr)
        return done.stdout

    before = computer.settings()
    said("login", "team", "codex", code=2)
    added = json.loads(said("add", "team"))
    folder = Path(added["dir"])
    assert added["default_profile"] == "team" and folder.samefile(computer.config.parent / "profiles/team"), added
    assert folder.stat().st_mode & 0o77 == 0 and (folder / "claude/.gitconfig").read_text().endswith("Ana\n")
    said("add", "spare")
    said("login", "spare", "codex", code=2)
    listed = json.loads(said("list"))
    assert listed["default_profile"] == "team" and set(listed["profiles"]) == {"team", "spare"}, listed
    kept = computer.settings()
    assert {name: kept[name] for name in before} == before, "another setting of the registration changed"
    assert not (folder / "codex/signed-in").exists()
    said("login", "team", "codex")
    assert (folder / "codex/signed-in").exists()

    computer.start()
    bot = computer.bot("apart")
    message = bot.do("first", env="CODEX_HOME")
    answered(hub, message)
    reply = computer.journal("done", "first")[0]["reply"]
    assert str(folder / "codex") in reply, reply
    one_answer(hub, message, "first", reply)
    # A sign-out from Settings leaves the person's own login alone.
    hub.call("POST", f"computers/{computer.id}/logouts", dict(runtime="codex"))
    eventually(lambda: not (folder / "codex/signed-in").exists(), 60, "the computer is still signed in")
    assert persons.exists(), "the person's own login was removed"
    asked = {home for _, home in map(json.loads, (computer.root / "logins").read_text().splitlines())}
    assert str(folder / "codex") in asked and str(persons.parent) not in asked, asked


# What a bot leaves in its folders: work files, and files no one should ever find in Tico.
LEFT = """set -e
mkdir -p reports/deep artifacts notes
echo Forty-two > reports/q3.md
echo a,b > "artifacts/two words é.csv"
echo {} > reports/deep/kit.json
echo plain > notes/mine.md
echo key > reports/api_keys.csv
ln -s ../AGENTS.md reports/link.md
printf '#!/bin/sh\\n' > reports/tool
echo outside > notes/twice.md
ln notes/twice.md reports/twice.md
: > reports/empty.md
case "$HUB_TOKEN" in
  tico-file:*) cat "${HUB_TOKEN#tico-file:}" > reports/held.txt ;;
  *) printf %s "$HUB_TOKEN" > reports/held.txt ;;
esac
sha256sum reports/held.txt
"""


@case
def a_bots_files_after_its_turn(company):
    """Reports and artifacts show in Tico as the bot's files, each with the time it was written. Keys, programs, links
    and anything that holds a secret stay on the computer. What a crash or an outage held up arrives once."""
    hub, computer = company.hub, company.computer("files").enrol().start()
    bot = computer.bot("files", origin=computer.root / "files.git")
    folder = computer.projects / "bot-files"
    (folder / "reports").mkdir()
    (folder / "reports" / "old.md").write_text("Forty one\n")
    real_hub.git("add", "-A", cwd=folder)
    subprocess.run(["git", "-c", "user.name=Ana", "-c", "user.email=ana@acme.example", "commit", "-q", "-m", "Report"], cwd=folder,
                   check=True, env=dict(PATH="/usr/bin:/bin", HOME=str(folder), GIT_CONFIG_NOSYSTEM="1",
                                        GIT_AUTHOR_DATE="2026-03-01T12:00:00Z", GIT_COMMITTER_DATE="2026-03-01T12:00:00Z"))
    real_hub.git("push", "-q", cwd=folder)

    def listed(slug="files"):
        rows = hub.rows("SELECT v.repo_path, v.name, v.version, v.digest, v.commit_sha, f.state, f.first_activity_at FROM bot_file_versions v "
                        "JOIN bot_files f ON f.id=v.file_id JOIN bots b ON b.id=f.bot_id WHERE b.slug=? ORDER BY v.repo_path, v.version", slug)
        return {(row["repo_path"], row["version"]): row for row in rows}

    one_answer(hub, bot.do("left", sh=LEFT), "left", "done left sh=0")
    wanted = {"reports/old.md", "reports/q3.md", "reports/deep/kit.json", "artifacts/two words é.csv"}
    eventually(lambda: wanted <= {path for path, _ in listed()}, 60, lambda: sorted(listed()))
    print("  listed", sorted(listed()))
    time.sleep(5)
    seen = listed()
    old = seen["reports/old.md", 1]
    print("  the old report", old)
    assert old["first_activity_at"].startswith("2026-03-01T12:00:00") and old["commit_sha"], old
    assert seen["artifacts/two words é.csv", 1]["name"] == "two words é.csv"
    held = computer.journal("sh", "left")[0]["out"].split()[0]
    assert held not in {row["digest"] for row in seen.values()}, "a file with the turn's key was published"
    assert {path for path, _ in seen} - {"reports/held.txt"} == wanted, sorted(seen)

    # A changed file is a new version of the same one. Nothing else is sent again.
    one_answer(hub, bot.do("edit", sh="echo Forty-three > reports/q3.md"), "edit", "done edit sh=0")
    eventually(lambda: ("reports/q3.md", 2) in listed(), 60, lambda: sorted(listed()))
    assert {key for key in listed() if key[1] > 1} == {("reports/q3.md", 2)}, sorted(listed())

    # The hub goes away between the files of one turn, and the rest arrive without another turn.
    many = "for n in $(seq 1 20); do head -c 2000000 /dev/urandom > artifacts/%s-$n.bin; done"
    def arrived(word):
        return [key for key in listed() if key[0].startswith(f"artifacts/{word}-")]
    one_answer(hub, bot.do("many", sh=many % "outage"), "many", "done many sh=0")
    eventually(lambda: arrived("outage"), 60, "none of the files arrived")
    hub.kill()
    time.sleep(3)
    hub.start()
    print("  before and after the outage", len(arrived("outage")), end=" ")
    eventually(lambda: len(arrived("outage")) == 20, 200, lambda: sorted(arrived("outage")))
    print(len(arrived("outage")))

    # The runner is killed between them. A file it had not noted yet goes with the next turn.
    one_answer(hub, bot.do("more", sh=many % "crash"), "more", "done more sh=0")
    computer.kill()
    print("  before the crash", len(arrived("crash")))
    computer.start()
    one_answer(hub, bot.do("last"), "last")
    eventually(lambda: len(arrived("crash")) == 20, 200, lambda: sorted(arrived("crash")))
    assert not [key for key in listed() if key[1] > 1 and key[0] != "reports/q3.md"], sorted(listed())
    assert all(row["state"] == "ready" for row in listed().values()), listed()

    # The bot's own description names other folders.
    other = computer.bot("folders")
    (computer.projects / "bot-folders" / "bot.yaml").write_text("files:\n  publish:  # what people see\n    - out\n")
    one_answer(hub, other.do("folders", sh="mkdir out reports; echo a > out/a.md; echo b > reports/b.md"), "folders", "done folders sh=0")
    eventually(lambda: ("out/a.md", 1) in listed("folders"), 60, lambda: sorted(listed("folders")))
    time.sleep(3)
    assert set(listed("folders")) == {("out/a.md", 1)}, sorted(listed("folders"))
    log = computer.log.read_text(errors="replace")
    assert log.count("not publishing reports/api_keys.csv") == 1, "a refusal is said once"


@case
def a_finished_tasks_files(company):
    """A task that its own turn finishes loses its worktree, but only after the files in it are in Tico."""
    hub, computer = company.hub, company.computer("finish").enrol().start()
    computer.bot("finish", origin=computer.root / "finish.git")
    made = ("mkdir -p reports && for n in $(seq 1 8); do head -c 2000000 /dev/urandom > reports/r-$n.bin; done && git add -A reports && "
            "git -c user.name=Acme -c user.email=acme@acme.example commit -qm Reports && "
            "version=$(tico task show \"$HUB_TASK_ID\" | grep -oE 'version [0-9]+' | head -n 1 | cut -d' ' -f2) && "
            "tico task done \"$HUB_TASK_ID\" -m Written --version \"$version\"")
    task = hub.call("POST", "tasks", dict(title="Write the reports", owner="bot:finish",
                                          message=f"acme-do finish sh={quote(made, safe='')}"))["task"]
    run = eventually(lambda: hub.rows("SELECT * FROM attempts WHERE task_id=? AND finished_at IS NOT NULL", task["id"]), 120,
                     "the task never ran")[0]
    assert run["state"] in real_hub.GOOD, run
    step, = computer.journal("sh", "finish")
    assert step["code"] == 0, step
    start, = computer.journal("start", "finish")
    place = Path(start["cwd"])
    print("  worked in", place.relative_to(computer.root))
    assert place != computer.projects / "bot-finish", "the task had no worktree"
    eventually(lambda: not place.exists(), 120, lambda: "the worktree of a finished task stayed\n" + computer.log.read_text(errors="replace")[-2000:])
    rows = hub.rows("SELECT v.repo_path, f.state FROM bot_file_versions v JOIN bot_files f ON f.id=v.file_id JOIN bots b ON b.id=f.bot_id "
                    "WHERE b.slug='finish'")
    assert sorted((row["repo_path"], row["state"]) for row in rows) == [(f"reports/r-{n}.bin", "ready") for n in range(1, 9)], rows


@case
def a_computer_that_sleeps_without_work(company):
    """The runner ends by itself once nothing is left to do, and only then. Its supervisor tells that end from the
    others by the exit code."""
    hub, computer = company.hub, company.computer("sleeper").enrol()
    computer.env.update(TICO_IDLE_EXIT_SECS="8", TICO_RESTART_EXIT_CODE="75")
    computer.start()
    bot = computer.bot("sleeper")

    def asleep(seconds):
        code = computer.process.wait(seconds)
        computer.process = None
        return code

    held = bot.do("held", hold="held")
    eventually(lambda: computer.journal("hold", "held"), 60, "the turn did not start")
    time.sleep(14)
    assert computer.process.poll() is None, "the runner left in the middle of a turn"
    computer.release("held")
    one_answer(hub, held, "held")
    began = time.monotonic()
    assert asleep(120) == 0
    print("  asleep %.1f s after the last turn" % (time.monotonic() - began))
    assert "no work for TICO_IDLE_EXIT_SECS" in computer.log.read_text(errors="replace")

    # Woken for the next turn. While the hub is away there may be work, so it stays.
    computer.start()
    one_answer(hub, bot.do("woken"), "woken")
    hub.kill()
    time.sleep(20)
    assert computer.process.poll() is None, "the runner left while its hub was away"
    hub.start()
    assert asleep(180) == 0

    # An ordinary stop is no sleep.
    computer.start()
    one_answer(hub, bot.do("again"), "again")
    assert computer.stop() == 75


MARK = Path("/etc/tico/cloud-machine.json")


def marked(user, cleanup):
    """Only an administrator can say that this is a cloud machine."""
    from real_os import hosted
    hosted()
    # Only a successful, exclusive mkdir gives this test ownership.
    subprocess.run(["sudo", "-n", "mkdir", "-m", "755", str(MARK.parent)], check=True)
    cleanup.callback(subprocess.run, ["sudo", "-n", "rmdir", str(MARK.parent)], check=True)
    cleanup.callback(subprocess.run, ["sudo", "-n", "rm", "-f", str(MARK)], check=True)
    subprocess.run(["sudo", "-n", "tee", str(MARK)], input=json.dumps(dict(user=user)), text=True, check=True, stdout=subprocess.DEVNULL)
    subprocess.run(["sudo", "-n", "chmod", "644", str(MARK)], check=True)


class Gateway:
    """The service that runs Tico's own models. It notes who calls."""

    def __init__(self, key):
        self.calls, owner = [], self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def reply(self, body):
                known = self.headers.get("Authorization") == "Bearer " + key
                data = json.dumps(body if known else dict(error=dict(code="unknown_key", message="Unknown gateway key."))).encode()
                self.send_response(200 if known else 401)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                self.reply(dict(status="active", month="2026-12", cap_usd=100, spent_usd=1, used=.01, warning=False, cap_reached=False))

            def do_POST(self):
                given = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()
                owner.calls.append(dict(path=self.path, key=self.headers.get("Authorization"), given=given))
                self.reply(dict(choices=[dict(message=dict(role="assistant", content="Forty-two"))]))

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}/v1/gateway"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def turns(self):
        """The calls of turns, which send no messages (`model_call`). The hub also asks this service things of its own."""
        return [call for call in self.calls if json.loads(call["given"] or "{}").get("messages") == []]


def model_call(url, token):
    """What a turn does for an answer of its model. The status, or why there was none."""
    request = urllib.request.Request(url + "/chat/completions", b'{"model":"tico-medium-1.0","messages":[]}',
                                     {"Authorization": "Bearer " + token, "Content-Type": "application/json"})
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=20) as answer:
            return answer.status
    except urllib.error.HTTPError as error:
        return error.code
    except OSError as error:
        return type(error).__name__


# Stands in for Pi: one model call for each prompt, through the address and the key it was given.
PI = """#!{python}
import json, os, re, sys, time
import urllib.error, urllib.request
from pathlib import Path
{call}
root = Path({root!r})
if "--mode" not in sys.argv:
    print("0.80.1")
    sys.exit(0)
def send(**row):
    print(json.dumps(row), flush=True)
for line in sys.stdin:
    frame = json.loads(line)
    send(type="response", id=frame.get("id"), command=frame["type"], success=True, data=dict())
    if frame["type"] != "prompt":
        continue
    name = re.findall("acme-pi ([a-z]+)", frame["message"])[-1]
    said = model_call(os.environ["TICOAI_GATEWAY_URL"], os.environ["TICOAI_GATEWAY_KEY"])
    with open(root / "prompts", "a") as out:
        out.write(json.dumps(dict(name=name, said=said, args=sys.argv[1:], env=dict(os.environ), given=frame["message"])) + chr(10))
    while name.startswith("held") and not (root / "release-pi").exists():
        time.sleep(.05)
    send(type="message_end", message=dict(role="assistant", content=[dict(type="text", text="done %s with %s" % (name, said))],
                                          usage=dict(input=10, output=4, totalTokens=14)))
    send(type="agent_end")
    send(type="agent_settled")
"""


@case
def tico_models_on_a_cloud_machine(company):
    """A cloud machine of one company runs Tico's own models. The company's key stays with its runner: a turn gets an
    address and a token that end with it. A computer without the mark is not given such a turn."""
    hub, computer, key = company.hub, company.computer("cloud").enrol(), "tgw-synthetic-fixture-key-0042"
    gateway = Gateway(key)
    pi = computer.bin / "pi"
    pi.write_text(PI.format(python=sys.executable, call=inspect.getsource(model_call), root=str(computer.root)))
    pi.chmod(0o755)
    # The old runner would put real programs in the place of the ones here.
    computer.env["npm_config_registry"] = "http://127.0.0.1:9"

    def prompts(name):
        path = computer.root / "prompts"
        return [row for row in map(json.loads, path.read_text().splitlines()) if row["name"] == name] if path.exists() else []

    def done(message, name, **more):
        runs = answered(hub, message, 180, **more)
        assert runs[-1]["state"] in real_hub.GOOD and f"done {name} with 200" in (runs[-1]["final_text"] or ""), runs
        return runs

    def holds_key():
        return [str(path) for path in computer.root.rglob("*")
                if path.is_file() and not path.is_symlink() and key.encode() in path.read_bytes()]

    before = hub.call("GET", "providers/gateway")
    hub.call("PUT", "providers/gateway", dict(key=key, url=gateway.url, expected_revision=before.get("revision", 0)))
    with contextlib.ExitStack() as cleanup:
        cleanup.callback(gateway.server.shutdown)
        marked(pwd.getpwuid(os.geteuid()).pw_name, cleanup)
        computer.start()
        bot = computer.bot("cloud")

        def chosen():
            revision = hub.rows("SELECT revision FROM bot_config WHERE bot=(SELECT id FROM bots WHERE slug='cloud')")[0]["revision"]
            try:
                return hub.call("POST", "bots/cloud/model", dict(model="tico-medium-1.0", expected_revision=revision))
            except Refused as error:
                chosen.why = str(error)
        print("  chosen:", eventually(chosen, 90, lambda: chosen.why)["readiness"])

        assert len(done(bot.say("acme-pi first"), "first")) == 1
        seen = prompts("first")[0]
        url, token = seen["env"]["TICOAI_GATEWAY_URL"], seen["env"]["TICOAI_GATEWAY_KEY"]
        assert url.startswith("http://127.0.0.1:") and key not in json.dumps(seen), url
        assert [call["key"] for call in gateway.turns()] == ["Bearer " + key], gateway.calls
        assert "cloud machine" in seen["given"], "the turn is not told what computer it is on"

        # The token is good for as long as its turn, and dies with the runner.
        held = bot.say("acme-pi held")
        seen = eventually(lambda: prompts("held"), 60, "the second turn did not start")[0]
        url, token = seen["env"]["TICOAI_GATEWAY_URL"], seen["env"]["TICOAI_GATEWAY_KEY"]
        assert model_call(url, token) == 200 and model_call(url, "another-token") != 200
        computer.kill()
        eventually(lambda: model_call(url, token) != 200, 20, "the token outlived its runner")
        (computer.root / "release-pi").touch()
        computer.start()
        done(held, "held", cut_off=True)
        done(bot.say("acme-pi last"), "last")
        seen = prompts("last")[-1]
        assert computer.stop() == 0
        assert model_call(seen["env"]["TICOAI_GATEWAY_URL"], seen["env"]["TICOAI_GATEWAY_KEY"]) != 200, "the token outlived its turn"
        assert not holds_key(), holds_key()

        # The same computer without its mark is an ordinary one.
        subprocess.run(["sudo", "-n", "rm", str(MARK)], check=True)
        computer.start()
        count = len(gateway.turns())
        eventually(lambda: not json.loads(hub.rows("SELECT readiness FROM runner_states WHERE runner_id=?", computer.id)[0]["readiness"]).get("trust"), 60,
                   "the hub still takes it for a cloud machine")
        bot.say("acme-pi never")
        time.sleep(15)
        print("  calls of the hub itself:", [(call["path"], call["given"][:200]) for call in gateway.calls if call not in gateway.turns()])
        assert not prompts("never") and len(gateway.turns()) == count, ("a Tico model ran on an ordinary computer", gateway.turns()[count:])
        assert not holds_key(), holds_key()


if __name__ == "__main__":
    real_hub.main()
