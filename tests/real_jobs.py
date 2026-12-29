#!/usr/bin/env python3
"""What a runner does around its turns, against the real Tico hub.

    TICO_SOURCE=... TICO_PYTHON=... tests/real_jobs.py RUNNER [CASE...]

The company, the computers and the provider are those of `real_hub.py`."""
import base64
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import time

sys.dont_write_bytecode = True
import real_hub  # noqa: E402
from real_hub import answered, attempts, case, events, in_order, one_answer, replies  # noqa: E402
from real_hub_server import eventually  # noqa: E402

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
    message = bot.do("wide", note=3_000_000)
    run = one_answer(hub, message, "wide", seconds=120)
    sizes = [len(row["payload"]) for row in events(hub, run)]
    print("  largest event kept", max(sizes))
    assert max(sizes) > 100_000, sizes
    one_answer(hub, bot.do("next"), "next")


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
    assert began[3] is None and began[4] == str(real_hub.SOURCE), began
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

    def summed(count):
        # A person's open Inbox asks. The answer is kept for the next time.
        hub.call("GET", "inbox")
        kept = hub.rows("SELECT * FROM inbox_rewrites WHERE person_id='human:ana' AND ask=?", ask)
        return len(prompts()) >= count and kept

    def left():
        """Files of this computer that hold the plan's token."""
        return [str(path) for top in (computer.home, computer.projects) for path in top.rglob("*")
                if path.is_file() and not path.is_symlink() and plan.encode() in path.read_bytes()]

    began = time.monotonic()
    first = eventually(lambda: summed(1), 90, lambda: f"no summary, prompts {len(prompts())}")
    print("  summed up after %.1f s" % (time.monotonic() - began))
    seen = prompts()[0]
    assert "done first" in seen["given"], seen["given"]
    assert seen["env"]["CLAUDE_CODE_OAUTH_TOKEN"] == plan and plan not in json.dumps(seen["args"])
    foreign = {"ANTHROPIC_API_KEY", "OPENAI_API_KEY", "HUB_AGENT_TOKEN"} & set(seen["env"])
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
        kept = summed(count + 2)
        return kept and any(row["rewritten_at"] > first[0]["rewritten_at"] for row in kept)
    eventually(newer, 120, lambda: f"no summary after the crash, prompts {len(prompts())}")
    eventually(lambda: not left(), 20, left)
    assert plan not in computer.log.read_text(errors="replace")
    hub.call("PUT", "inbox/rules", dict(rewrite=dict(enabled=False)))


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


if __name__ == "__main__":
    real_hub.main()
