#!/usr/bin/env python3
"""One runner binary against the real Tico hub.

    TICO_SOURCE=... TICO_PYTHON=... tests/real_hub.py RUNNER [--reference] [--other RUNNER] [CASE...]

The hub is Tico's own server on a new database, for a made-up company, Acme. Nothing of
the hub is imitated here, so a wrong idea about the wire shows up as the hub's refusal
and not as a test that agrees with the runner. The provider is `fake-codex-hub`, whose
turns do what their prompt says. Every outcome is read from the hub: its API or its
database, never the runner's own word. `--other` adds the case where RUNNER dies in a
turn and the other binary takes over its state folder. `--reference` is for the Rust
runner: how soon it answers a person is printed, not judged."""
from datetime import datetime
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import traceback
from urllib.parse import quote

sys.dont_write_bytecode = True
from real_hub_server import Hub, Line, Refused, Viewer, eventually  # noqa: E402

HERE = Path(__file__).resolve().parent
SOURCE = Path(os.environ["TICO_SOURCE"]).resolve()
PYTHON = Path(os.environ["TICO_PYTHON"]).absolute()  # a venv's python is a link that must not be resolved
COUNTED = (600, 50, 400)  # one turn of the stand-in as the hub counts it: its 1000 input tokens less the cached ones
OPEN = ("queued", "leased", "running", "pending", "held")  # the hub's words for work that is not over
GOOD = ("completed", "done", "succeeded")
CASES = []


def case(function):
    CASES.append(function)
    return function


def git(*words, cwd):
    subprocess.run(["git", "-c", "user.name=Ana", "-c", "user.email=ana@acme.example", *words], cwd=cwd, check=True,
                   capture_output=True, env={"PATH": "/usr/bin:/bin", "HOME": str(cwd), "GIT_CONFIG_NOSYSTEM": "1"})


class Computer:
    """One enrolled computer: its home, its projects folder and the runner process on it."""

    def __init__(self, hub, root, runner, label):
        self.hub, self.root, self.runner, self.label = hub, Path(root), Path(runner), label
        self.home, self.projects, self.bin = self.root / "home", self.root / "projects", self.root / "bin"
        for folder in (self.home, self.projects, self.bin):
            folder.mkdir(parents=True)
        shutil.copy(HERE / "fake-codex-hub", self.bin / "codex")
        (self.bin / "tico-runner").symlink_to(self.runner)
        self.config, self.url = self.home / ".config/tico/runner.json", hub.url
        self.log, self.process, self.id = self.root / "runner.log", None, ""
        self.env = {
            "HOME": str(self.home), "PATH": f"{self.bin}:{PYTHON.parent}:/usr/bin:/bin", "USER": "acme", "LOGNAME": "acme",
            "LANG": "C.UTF-8", "TICO_ROOT": str(SOURCE), "TICO_RUNNER_PYTHON": str(PYTHON), "TICO_RUNNER_SELF_UPDATE": "0",
            "OPENAI_API_KEY": "fixture-openai-key",
        }

    def use(self, runner):
        """The same computer and state folder, with another program as its runner."""
        assert self.process is None
        self.runner = Path(runner)
        (self.bin / "tico-runner").unlink()
        (self.bin / "tico-runner").symlink_to(self.runner)

    def command(self, *words, config=None):
        return subprocess.run([self.runner, "--config", config or self.config, *words], env=self.env, cwd=self.home,
                              capture_output=True, text=True, timeout=60)

    def enrol_with(self, code, label=None, config=None):
        path = self.root / "code.json"
        path.write_text(json.dumps(dict(code=code)))
        return self.command("enroll", "--url", self.url, "--code-file", str(path), "--label", label or self.label,
                            "--projects", str(self.projects), config=config)

    def enrol(self):
        done = self.enrol_with(self.hub.call("POST", "enrollments", dict(operator="ana"))["code"])
        assert done.returncode == 0, done.stdout + done.stderr
        self.id = self.settings()["runner_id"]
        return self

    def settings(self):
        return json.loads(self.config.read_text())

    def start(self):
        assert self.process is None
        # Blood takes no work until its registration says so. Rust ignores the names it does not know.
        kept = self.settings()
        kept.update(claim_work=True, browser=False, clean_caches=False)
        self.config.write_text(json.dumps(kept))
        with self.log.open("ab") as log:
            self.process = subprocess.Popen([self.runner, "--config", self.config, "run"], env=self.env, cwd=self.home,
                                            stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
        return self

    def stop(self):
        """An ordinary stop, as a service manager asks for it."""
        self.process.send_signal(signal.SIGTERM)
        code = self.process.wait(60)
        self.process = None
        return code

    def kill(self):
        self.process.kill()
        self.process.wait(30)
        self.process = None

    def journal(self, what=None, name=None):
        path = self.root / "journal"
        lines = [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []
        return [row for row in lines if (what is None or row["what"] == what) and (name is None or row.get("name") == name)]

    def release(self, word):
        (self.root / f"release-{word}").touch()

    def folder(self, slug):
        folder = self.projects / f"bot-{slug}"
        folder.mkdir()
        (folder / "AGENTS.md").write_text(f"# {slug}\n\nYou help Acme.\n")
        git("init", "-q", "-b", "main", ".", cwd=folder)
        git("add", "-A", cwd=folder)
        git("commit", "-q", "-m", "Start", cwd=folder)
        return folder

    def bot(self, slug, origin=None, **more):
        """A new agent of Acme on this computer, with the checkout its operator would have made.
        With `origin`, its history is also in that bare repository, so another computer could fetch it."""
        folder = self.folder(slug)
        if origin:
            git("init", "-q", "--bare", "-b", "main", str(origin), cwd=folder)
            git("remote", "add", "origin", str(origin), cwd=folder)
            git("push", "-q", "-u", "origin", "main", cwd=folder)
        self.hub.call("POST", "bots", dict(slug=slug, display_name=slug.title(), status="active", runner_id=self.id,
                                           **{"harness": "codex", **more}))
        return Bot(self.hub, slug, self)

    def assistant(self):
        """The company has its Assistant from the start. Its owner puts it here and turns it on."""
        folder = self.folder("assistant")
        held = self.hub.rows("SELECT a.* FROM assignments a JOIN bots b ON b.id=a.bot WHERE b.slug='assistant'")
        if not held or held[0]["runner_id"] != self.id:
            self.hub.call("POST", "bots/assistant/assignment", dict(
                runner_id=self.id, expected_generation=held[0]["generation"] if held else 0))
        # The hub waits for the runner to report the folder.
        def on():
            try:
                return self.hub.call("POST", "assistant/turn-on", {})
            except Refused as refused:
                if "repository_missing" not in str(refused):
                    raise
        print("  assistant", eventually(on, 120, "the runner never reported the Assistant's folder"))
        return folder


class Bot:
    def __init__(self, hub, slug, computer):
        self.hub, self.slug, self.computer = hub, slug, computer

    def say(self, text):
        return self.hub.call("POST", "chat/" + self.slug, dict(text=text))["message"]

    def do(self, name, **steps):
        """Ask for a turn that does these steps. The answer is the message as the hub stored it."""
        return self.say(" ".join([f"acme-do {name}", *(f"{key}={quote(str(value), safe='')}" for key, value in steps.items())]))


def attempts(hub, message):
    """Every run of one message, oldest first. The job row names its message, whatever took it."""
    return hub.rows("SELECT a.* FROM attempts a JOIN jobs j ON j.id=a.job_id WHERE j.message_id=? ORDER BY a.generation, "
                    "a.started_at, a.id", message["id"])


def events(hub, attempt):
    return hub.rows("SELECT seq, kind, payload FROM attempt_events WHERE attempt_id=? ORDER BY seq", attempt["id"])


def in_order(hub, attempt):
    """The hub holds this run's events from one to the last, with none missing and none twice."""
    found = [row["seq"] for row in events(hub, attempt)]
    assert found == list(range(1, len(found) + 1)), (attempt["id"], found)
    assert attempt["last_seq"] in (None, len(found)), (attempt["last_seq"], len(found))
    return found


def answered(hub, message, seconds=60, cut_off=False):
    """Wait until the message's job is over, and return its runs. A run that was cut off leaves its job uncertain
    until the hub's next sweep gives it out again, so with `cut_off` that is not over either."""
    still = (*OPEN, "uncertain") if cut_off else OPEN
    def over():
        jobs = hub.rows("SELECT * FROM jobs WHERE message_id=?", message["id"])
        runs = attempts(hub, message)
        done = jobs and jobs[0]["state"] not in still and runs and all(run["state"] not in OPEN for run in runs)
        return runs if done else None
    return eventually(over, seconds, lambda: "not answered: " + json.dumps(dict(
        jobs=hub.rows("SELECT * FROM jobs WHERE message_id=?", message["id"]), runs=attempts(hub, message)), default=str))


def replies(hub, message, name):
    """Final answers for `name` in the conversation, as a person reads them."""
    page = hub.call("GET", f"conversations/{message['conversation_id']}/messages")["messages"]
    return [row["body"] for row in page if f"done {name}" in (row.get("body") or "") and "acme-do" not in row["body"]]


def one_answer(hub, message, name, text=None, seconds=60):
    """The usual good outcome: one run, one answer, whole events and the right count."""
    runs = answered(hub, message, seconds)
    assert len(runs) == 1, runs
    run = runs[0]
    assert run["state"] in GOOD, run
    in_order(hub, run)
    said = replies(hub, message, name)
    assert said == [text or f"done {name}"], (said, run["final_text"])
    used = (run["input_tokens"], run["output_tokens"], run["cached_tokens"])
    assert used == COUNTED, used
    return run


@case
def enrol_and_enrol_again(company):
    hub = company.hub
    computer = company.computer("enrol")
    code = hub.call("POST", "enrollments", dict(operator="ana"))["code"]
    done = computer.enrol_with(code)
    assert done.returncode == 0, done.stdout + done.stderr
    first = computer.settings()
    assert computer.config.stat().st_mode & 0o777 == 0o600
    # A registration in use is never written over.
    assert computer.enrol_with(code).returncode != 0 and computer.settings() == first
    # The answer to the first request was lost: the same code and label give the same computer.
    again = computer.enrol_with(code, config=computer.home / "again.json")
    assert again.returncode == 0, again.stdout + again.stderr
    assert json.loads((computer.home / "again.json").read_text())["runner_id"] == first["runner_id"]
    # A code is for one computer. Another label is another computer.
    other = computer.enrol_with(code, "Another computer", computer.home / "other.json")
    assert other.returncode != 0 and not (computer.home / "other.json").exists(), other.stdout + other.stderr
    # The latest answer holds the token the hub accepts.
    (computer.home / "again.json").replace(computer.config)
    computer.id = first["runner_id"]
    computer.start()
    seen = eventually(lambda: hub.rows("SELECT * FROM runner_states WHERE runner_id=? AND last_seen_at IS NOT NULL", computer.id),
                      30, "the hub never heard from the runner")[0]
    print("  reported", json.dumps({key: str(seen[key])[:300] for key in ("version", "capacity", "capabilities") if key in seen}))
    assert computer.stop() == 0
    # The person removes the registration and enrols the computer afresh.
    computer.config.unlink()
    computer.enrol()
    assert computer.id != first["runner_id"]
    computer.start()
    eventually(lambda: hub.rows("SELECT * FROM runner_states WHERE runner_id=? AND last_seen_at IS NOT NULL", computer.id),
               30, "the hub never heard from the runner after it enrolled again")
    bot = computer.bot("again")
    one_answer(hub, bot.do("again"), "again")


@case
def chat_turn(company):
    hub, computer = company.hub, company.computer("chat").enrol().start()
    bot = computer.bot("chat")
    message = bot.do("hello", stream=30, env="HUB_BOT")
    runs = answered(hub, message)
    who = computer.journal("done", "hello")[0]["reply"]
    run = one_answer(hub, message, "hello", who)
    kinds = [row["kind"] for row in events(hub, run)]
    print("  events", {kind: kinds.count(kind) for kind in sorted(set(kinds))}, "outcome", runs[0]["outcome"], who)
    started = computer.journal("start", "hello")
    assert len(started) == 1 and started[0]["servers"] == [], started
    assert started[0]["cwd"] == str(computer.projects / "bot-chat"), started[0]["cwd"]
    assert run["thread_id"] == started[0]["thread"], (run["thread_id"], started[0]["thread"])
    # What the person watched arrive is the text that was written, once and in order.
    streamed = "".join(json.loads(row["payload"]).get("text", "") for row in events(hub, run) if row["kind"] == "delta")
    if streamed:
        whole = "".join(f"piece {number}. " for number in range(30)) + who
        assert whole.startswith(streamed) or streamed == whole, streamed[-400:]


@case
def failed_turn(company):
    """A provider that fails is a failed run with its reason, not silence and not a second try that hides it."""
    hub, computer = company.hub, company.computer("fail").enrol().start()
    bot = computer.bot("fail")
    message = bot.do("fails", fail="the synthetic provider refused this")
    runs = answered(hub, message, 120)
    for run in runs:
        in_order(hub, run)
    print("  runs", [(run["state"], run["outcome"], (run["final_text"] or "")[:120]) for run in runs])
    assert runs[-1]["state"] == "failed" and not replies(hub, message, "fails"), runs
    told = json.dumps([[run, events(hub, run)] for run in runs], default=str)
    assert "synthetic provider refused" in told, told
    one_answer(hub, bot.do("better"), "better")


@case
def follow_up_and_resume(company):
    hub, computer = company.hub, company.computer("resume").enrol().start()
    bot = computer.bot("resume")
    first = one_answer(hub, bot.do("one"), "one")
    second = one_answer(hub, bot.do("two"), "two")
    assert first["thread_id"] == second["thread_id"], (first["thread_id"], second["thread_id"])
    assert computer.stop() == 0
    # The bot is asked something while its computer is off, and answers when it is back.
    message = bot.do("three")
    time.sleep(2)
    assert not attempts(hub, message)
    computer.start()
    third = one_answer(hub, message, "three")
    assert third["thread_id"] == first["thread_id"], (first["thread_id"], third["thread_id"])
    assert computer.journal("start", "three")[0]["resumed"] is True


@case
def tools_from_inside_a_turn(company):
    """Tico's own tools, called by the provider's shell, change the real hub as this bot and no one else.

    This hub lists no MCP tools for an agent it runs (its claim says `hub_mcp: false`) and gives it
    the same tools as the `tico` command, so the right number of MCP servers here is none."""
    hub, computer = company.hub, company.computer("tools").enrol().start()
    bot = computer.bot("tools")
    task = hub.call("POST", "tasks", dict(title="Count the anvils", owner="human:ana"))["task"]["id"]
    message = bot.do("tools", sh=f'tico task comment {task} "Forty two anvils"')
    one_answer(hub, message, "tools", "done tools sh=0")
    assert computer.journal("start", "tools")[0]["servers"] == []
    comments = hub.rows("SELECT sender_id, body FROM messages WHERE body='Forty two anvils'")
    assert len(comments) == 1 and comments[0]["sender_id"].startswith("bot:"), comments
    message = bot.do("shell", sh=f"tico task show {task}")
    one_answer(hub, message, "shell", "done shell sh=0")
    assert "Count the anvils" in computer.journal("sh", "shell")[0]["out"]


@case
def task_turn_with_a_worktree(company):
    hub, computer = company.hub, company.computer("task").enrol().start()
    computer.bot("task")
    # `tico task worktree` prefers a runner built inside the checkout. With none there it runs this turn's own.
    assert not (SOURCE / "runner-rs/target").exists()
    origin = computer.root / "origin"
    origin.mkdir()
    (origin / "README.md").write_text("Anvils\n")
    git("init", "-q", "-b", "main", ".", cwd=origin)
    git("add", "-A", cwd=origin)
    git("commit", "-q", "-m", "Start", cwd=origin)
    steps = quote(f'tico task worktree add file://{origin} --task "$HUB_TASK_ID"', safe="")
    task = hub.call("POST", "tasks", dict(title="Paint the anvil", owner="bot:task", message=f"acme-do paint sh={steps}"))["task"]
    run = eventually(lambda: hub.rows("SELECT * FROM attempts WHERE task_id=? AND finished_at IS NOT NULL", task["id"]), 90,
                     lambda: "the task never ran " + json.dumps(hub.rows("SELECT * FROM attempts WHERE task_id=?", task["id"]),
                                                                default=str))[0]
    in_order(hub, run)
    made = computer.journal("sh", "paint")
    assert made and made[0]["code"] == 0, made
    answer = json.loads(made[0]["out"])
    links = hub.rows("SELECT id, state, branch, path, computer_id FROM task_links WHERE task_id=? AND kind='worktree'", task["id"])
    print("  worktree", json.dumps(answer)[:600], json.dumps(links)[:600])
    assert links == [dict(id=answer["link_id"], state="present", branch=answer["branch"], path=answer["path"],
                          computer_id=computer.id)], links
    assert run["state"] in GOOD, run
    # The computer also keeps one checkout of its own under repos, which every task's worktree comes from.
    kept = [path for path in (computer.projects / "tasks").rglob("README.md") if (path.parent / ".git").exists()]
    assert len(kept) == 1, kept
    branch = subprocess.run(["git", "branch", "--show-current"], cwd=kept[0].parent, capture_output=True, text=True).stdout.strip()
    assert branch == answer["branch"] and branch != "main", branch
    assert kept[0].parent.resolve() == Path(answer["workspace_path"]).resolve(), kept


@case
def cancel_mid_turn(company):
    hub, computer = company.hub, company.computer("cancel").enrol().start()
    bot = computer.bot("cancel")
    message = bot.do("long", stream=5, hold="never")
    eventually(lambda: computer.journal("hold", "long"), 60, "the turn never started")
    run = attempts(hub, message)[0]
    began = time.monotonic()
    hub.call("POST", "bots/cancel/stop", dict(run_id=run["id"]))
    runs = answered(hub, message, 60)
    print("  stopped after %.1f s" % (time.monotonic() - began), [(row["state"], row["outcome"], row["result"]) for row in runs])
    assert len(runs) == 1 and runs[0]["state"] not in GOOD, runs
    in_order(hub, runs[0])
    assert computer.journal("interrupt") and computer.journal("stopped", "long"), computer.journal()[-5:]
    assert not replies(hub, message, "long")
    one_answer(hub, bot.do("after"), "after")


@case
def a_stop_shows_at_once(company):
    """The runner is 40 ms there and back from the hub. A stopped turn is over for the person who watches it as soon as its
    command is: the hub gathers what follows a first change for a quarter of a second, so the result must be the first."""
    hub, computer = company.hub, company.computer("prompt")
    line = Line(hub.port, .02)
    computer.url = line.url
    computer.enrol().start()
    bot = computer.bot("prompt")
    first = bot.do("prompt")
    one_answer(hub, first, "prompt")
    viewer, waits = Viewer(hub, first["conversation_id"]), dict(stopped=[], finished=[])
    try:
        for number in range(5):
            for how in waits:
                name = f"{how}{number}"
                message = bot.do(name, stream=3, command=name)
                eventually(lambda: computer.journal("hold", name), 60, "the command never began")
                run = attempts(hub, message)[0]
                time.sleep(1)
                if how == "stopped":
                    hub.call("POST", "bots/prompt/stop", dict(run_id=run["id"]))
                else:
                    computer.release(name)
                shown = eventually(lambda: viewer.ended(run, OPEN), 60, f"{name} was never shown as over")
                over = computer.journal("stopped" if how == "stopped" else "done", name)[0]["at"]
                waits[how].append(round((shown - over) * 1000))
                [run] = answered(hub, message)
                in_order(hub, run)
                assert (run["state"] in GOOD) == (how == "finished"), run
    finally:
        viewer.close()
        line.close()
        print("  ms from the model's end until the person sees the turn as over:", waits)
    assert sorted(waits["stopped"])[2] < 200, waits


@case
def hub_killed_mid_turn(company):
    hub, computer = company.hub, company.computer("outage").enrol().start()
    bot = computer.bot("outage")
    message = bot.do("outage", stream=20, hold="outage")
    eventually(lambda: computer.journal("hold", "outage"), 60, "the turn never started")
    # The hub dies with whatever it had, and the turn goes on and ends without it.
    hub.kill()
    computer.release("outage")
    eventually(lambda: computer.journal("done", "outage"), 60, "the turn did not end while the hub was away")
    time.sleep(8)
    assert computer.process.poll() is None, "the runner ended because its hub did"
    hub.start()
    one_answer(hub, message, "outage", seconds=120)
    assert len(computer.journal("start", "outage")) == 1
    one_answer(hub, bot.do("later"), "later")


@case
def hub_killed_and_back_before_the_turn_ends(company):
    hub, computer = company.hub, company.computer("blink").enrol().start()
    bot = computer.bot("blink")
    message = bot.do("blink", stream=20, hold="blink")
    eventually(lambda: computer.journal("hold", "blink"), 60, "the turn never started")
    hub.kill()
    time.sleep(3)
    hub.start()
    time.sleep(5)
    computer.release("blink")
    one_answer(hub, message, "blink", seconds=120)
    assert len(computer.journal("start", "blink")) == 1


@case
def runner_killed_mid_turn(company):
    hub, computer = company.hub, company.computer("crash").enrol().start()
    bot = computer.bot("crash")
    before = one_answer(hub, bot.do("before"), "before")
    message = bot.do("crash", stream=10, hold="crash")
    eventually(lambda: computer.journal("hold", "crash"), 60, "the turn never started")
    computer.kill()
    time.sleep(1)
    began = time.monotonic()
    computer.start()
    computer.release("crash")
    # A lease is 90 seconds. The hub then gives the message out again, and the person gets one answer.
    runs = answered(hub, message, 300, cut_off=True)
    print("  settled after %.1f s" % (time.monotonic() - began), [(run["state"], run["outcome"], run["result"]) for run in runs],
          "turns", len(computer.journal("start", "crash")))
    for run in runs:
        in_order(hub, run)
    good = [run for run in runs if run["state"] in GOOD]
    said = replies(hub, message, "crash")
    assert len(good) == 1 and len(said) == 1, (runs, said)
    assert not hub.rows("SELECT id FROM attempts WHERE bot_id=? AND state IN ('leased','running')", runs[0]["bot_id"])
    after = one_answer(hub, bot.do("after"), "after", seconds=120)
    print("  thread kept", after["thread_id"] == before["thread_id"])
    company.facts["crash"] = (len(runs), len(good))


@case
def revoked_runner(company):
    hub, computer = company.hub, company.computer("revoked").enrol().start()
    bot = computer.bot("revoked")
    one_answer(hub, bot.do("allowed"), "allowed")
    message = bot.do("late", hold="late")
    eventually(lambda: computer.journal("hold", "late"), 60, "the turn never started")
    hub.call("POST", f"computers/{computer.id}/revoke", dict(confirm_assigned=True))
    computer.release("late")
    time.sleep(5)
    heard = hub.rows("SELECT last_seen_at FROM runner_states WHERE runner_id=?", computer.id)
    second = bot.do("refused")
    time.sleep(12)
    print("  the runner", "is still running" if computer.process.poll() is None else f"ended with {computer.process.returncode}")
    print("  runs", [(run["state"], run["outcome"]) for run in attempts(hub, message)])
    assert not replies(hub, message, "late") and not attempts(hub, second) and not computer.journal("start", "refused")
    assert hub.rows("SELECT last_seen_at FROM runner_states WHERE runner_id=?", computer.id) == heard
    said = computer.log.read_text(errors="replace")
    assert computer.settings()["token"] not in said, "the runner printed its token"
    # A refused runner must not hammer the hub with a token that will never work again.
    calls = hub.log.read_text(errors="replace").count(" 401")
    time.sleep(10)
    print("  refused requests in ten seconds", hub.log.read_text(errors="replace").count(" 401") - calls)


@case
def two_runners_for_one_bot(company):
    """The bot moves between two running computers. Every message is taken once."""
    hub = company.hub
    left, right = company.computer("left").enrol().start(), company.computer("right").enrol()
    # The hub refuses to move a bot whose computer says that its history is nowhere else.
    bot = left.bot("moves", origin=company.root / "moves.git")
    shutil.copytree(left.projects / "bot-moves", right.projects / "bot-moves")
    right.start()
    known = one_answer(hub, bot.do("first"), "first")["bot_id"]
    def move(target):
        generation = hub.rows("SELECT generation FROM assignments WHERE bot=?", known)[0]["generation"]
        hub.call("POST", "bots/moves/assignment", dict(runner_id=target.id, expected_generation=generation))

    for number in range(4):
        name = f"move{number}"
        message = bot.do(name, stream=5)
        target = right if number % 2 == 0 else left
        busy = False
        try:
            move(target)
        except Refused as error:
            # The computer that the bot is on was quicker. The hub never moves a bot away from its running turn.
            assert error.status == 409 and '"busy"' in str(error), error
            busy = True
        runs = answered(hub, message, 200)
        good = [run for run in runs if run["state"] in GOOD]
        for run in runs:
            in_order(hub, run)
        print("  ", name, [(run["state"], run["outcome"], "left" if run["runner_id"] == left.id else "right") for run in runs])
        assert len(good) == 1 and len(replies(hub, message, name)) == 1, runs
        if busy:
            assert good[0]["runner_id"] != target.id, runs
            move(target)
    # The bot is on the left now. Moved while nothing runs, its next turn is on the right and nowhere else.
    move(right)
    assert one_answer(hub, bot.do("settled"), "settled")["runner_id"] == right.id
    assert {run["runner_id"] for run in hub.rows("SELECT runner_id FROM attempts WHERE bot_id=?", known)} == {
        left.id, right.id}


@case
def one_registration_in_two_places(company):
    """A restored disk image: the same registration runs twice. The hub gives each message to one of them."""
    hub = company.hub
    first = company.computer("twin").enrol()
    bot = first.bot("twin")
    second = company.computer("twin-copy")
    second.config.parent.mkdir(parents=True)
    second.config.write_text(json.dumps({**first.settings(), "projects_dir": str(second.projects)}))
    second.config.chmod(0o600)
    second.id = first.id
    shutil.copytree(first.projects / "bot-twin", second.projects / "bot-twin")
    first.start(), second.start()
    for number in range(6):
        message = bot.do(f"twin{number}")
        runs = answered(hub, message, 200)
        assert len([run for run in runs if run["state"] in GOOD]) == 1, runs
        assert len(replies(hub, message, f"twin{number}")) == 1
        assert len(first.journal("start", f"twin{number}")) + len(second.journal("start", f"twin{number}")) == len(runs), runs
    print("  turns here and there", len(first.journal("start")), len(second.journal("start")))


@case
def second_process_on_one_folder(company):
    """A state folder has one owner. A second runner on it says so and leaves the first alone."""
    hub, computer = company.hub, company.computer("lock").enrol().start()
    bot = computer.bot("lock")
    one_answer(hub, bot.do("locked"), "locked")
    done = subprocess.run([computer.runner, "--config", computer.config, "run"], env=computer.env, cwd=computer.home,
                          capture_output=True, text=True, timeout=40)
    assert done.returncode != 0, done.stdout + done.stderr
    one_answer(hub, bot.do("still"), "still")


def github(computer):
    """This company has no GitHub App, so the computer's own Git sign-in is used, which finds GitHub in a folder."""
    remotes = computer.root / "github"
    remotes.mkdir()
    (computer.home / ".gitconfig").write_text(
        f'[user]\nname = Acme\nemail = computer@acme.example\n[url "file://{remotes}/"]\ninsteadOf = https://github.com/\n')
    return remotes


def published(remotes, slug):
    """A bot's repository on GitHub. Its commits come from another computer, whose folder is the answer."""
    remote, folder = remotes / f"acme/bot-{slug}.git", remotes / f"elsewhere-{slug}"
    folder.mkdir()
    (folder / "AGENTS.md").write_text(f"# {slug}\n\nYou help Acme.\n")
    (folder / "knowledge").mkdir()
    (folder / "knowledge/plan.md").write_text("The plan\n")
    git("init", "-q", "-b", "main", ".", cwd=folder)
    git("add", "-A", cwd=folder)
    git("commit", "-q", "-m", "Start", cwd=folder)
    git("init", "-q", "--bare", "-b", "main", str(remote), cwd=folder)
    git("remote", "add", "origin", str(remote), cwd=folder)
    git("push", "-q", "-u", "origin", "main", cwd=folder)
    return remote, folder


def push(folder, name, text):
    (folder / name).parent.mkdir(parents=True, exist_ok=True)
    (folder / name).write_text(text)
    git("add", "-A", cwd=folder)
    git("commit", "-q", "-m", "From another computer", cwd=folder)
    git("push", "-q", "origin", "HEAD:main", cwd=folder)


def on_github(remote, name):
    done = subprocess.run(["git", "show", f"main:{name}"], cwd=remote, capture_output=True, text=True)
    return done.stdout if done.returncode == 0 else None


def problems(hub, computer):
    row = hub.rows("SELECT readiness FROM runner_states WHERE runner_id=?", computer.id)
    return json.dumps((json.loads(row[0]["readiness"] or "{}").get("bots") or {}) if row else {})


@case
def own_chat_with_the_assistant(company):
    """A person's own chat works in a copy that nobody else sees and that goes nowhere."""
    hub, computer = company.hub, company.computer("own").enrol().start()
    main = computer.assistant()
    (main / "draft.md").write_text("unsaved work of the bot\n")
    second = hub.call("POST", "assistant/threads", dict(title="Another"))
    second = second.get("id") or second["thread"]["id"]

    def own(name, thread=None, **steps):
        text = " ".join([f"acme-do {name}", *(f"{key}={quote(value, safe='')}" for key, value in steps.items())])
        message = hub.call("POST", "assistant/messages", dict(text=text, **(dict(thread=thread) if thread else {})))["message"]
        one_answer(hub, message, name, f"done {name}" + " sh=0" * len(steps))
        return computer.journal("start", name)[0]["cwd"], computer.journal("sh", name)

    mark = "written in the private copy"
    look = f"ls; echo remotes:$(git remote); echo '{mark}' > left.md; echo '{mark}' >> AGENTS.md"
    first, said = own("first", sh=look)
    assert first != str(main) and "AGENTS.md" in said[0]["out"] and "remotes:\n" in said[0]["out"], (first, said)
    assert "draft.md" not in said[0]["out"], said
    # A runner may bring the shared folder's own instructions up to date meanwhile, so only the chat's line counts.
    assert mark not in (main / "AGENTS.md").read_text() and not (main / "left.md").exists()
    other, said = own("other", second, sh=look)
    assert other != first and "left.md" not in said[0]["out"], (first, other, said)
    again, said = own("again", sh=look)
    assert again == first and "left.md" not in said[0]["out"], (again, said)
    assert (main / "draft.md").read_text() == "unsaved work of the bot\n"


@case
def bot_new_to_the_computer(company):
    """Its repository is cloned from GitHub. Until then the hub knows why it takes no work."""
    hub, computer = company.hub, company.computer("fresh").enrol()
    remotes = github(computer)
    (remotes / "acme").mkdir()
    computer.start()
    hub.call("POST", "bots", dict(slug="fresh", display_name="Fresh", status="active", harness="codex",
                                  runner_id=computer.id, repo="acme/bot-fresh"))
    message = Bot(hub, "fresh", computer).do("fresh", sh="head -n 3 AGENTS.md")
    eventually(lambda: "ould not clone acme/bot-fresh" in problems(hub, computer), 90,
               lambda: "the hub was not told: " + problems(hub, computer))
    print("  told", problems(hub, computer)[:600])
    assert not attempts(hub, message) and not (computer.projects / "bot-fresh").exists()
    published(remotes, "fresh")
    one_answer(hub, message, "fresh", "done fresh sh=0", seconds=420)
    assert computer.journal("start", "fresh")[0]["cwd"] == str(computer.projects / "bot-fresh")
    assert "You help Acme" in computer.journal("sh", "fresh")[0]["out"]
    assert sorted(path.name for path in computer.projects.iterdir()) == ["bot-fresh"]


@case
def a_turn_with_a_slow_remote(company):
    """How soon a turn begins when every fetch takes 300 ms longer: printed for both runners, from the hub's claim to
    the provider's start. What another computer pushed is there for the second turn after it at the latest."""
    hub, computer = company.hub, company.computer("slow").enrol()
    remotes = github(computer)
    (remotes / "acme").mkdir()
    remote, elsewhere = published(remotes, "slow")
    folder = computer.projects / "bot-slow"
    git("clone", "-q", str(remote), str(folder), cwd=remotes)
    git("remote", "set-url", "origin", "https://github.com/acme/bot-slow.git", cwd=folder)
    pack, fetches = remotes / "slow-upload-pack", remotes / "fetches"
    pack.write_text(f"#!/bin/sh\necho >> '{fetches}'\nsleep 0.3\nexec git-upload-pack \"$@\"\n")
    pack.chmod(0o755)
    git("config", "remote.origin.uploadpack", str(pack), cwd=folder)
    computer.start()
    hub.call("POST", "bots", dict(slug="slow", display_name="Slow", status="active", harness="codex",
                                  runner_id=computer.id, repo="acme/bot-slow"))
    bot, waits = Bot(hub, "slow", computer), []
    for number in range(8):
        if number == 2:
            # The Rust runner has committed and pushed its own section of AGENTS.md by now.
            git("pull", "-q", "origin", "main", cwd=elsewhere)
            push(elsewhere, "knowledge/new.md", "forty two\n")
        said = time.time()
        run = one_answer(hub, bot.do(f"slow{number}", sh="cat knowledge/new.md || true"), f"slow{number}",
                         f"done slow{number} sh=0", seconds=120)
        began = computer.journal("start", f"slow{number}")[0]["at"]
        waits.append((round(began - datetime.fromisoformat(run["created_at"]).timestamp(), 3), round(began - said, 3)))
        time.sleep(3)
    print("  seconds to the provider's start, from the claim and from the message:", waits)
    claim, message = (sorted(column[1:])[len(column) // 2 - 1] for column in zip(*waits))
    print(f"  median after the first {claim:.3f} from the claim and {message:.3f} from the message, "
          f"fetches {len(fetches.read_text().splitlines())}")
    assert "forty two" in computer.journal("sh", "slow3")[0]["out"]


@case
def folder_before_and_after_a_turn(company):
    hub, computer = company.hub, company.computer("sync").enrol()
    remotes = github(computer)
    (remotes / "acme").mkdir()

    def ready(slug, **more):
        remote, elsewhere = published(remotes, slug)
        folder = computer.projects / f"bot-{slug}"
        git("clone", "-q", str(remote), str(folder), cwd=remotes)
        git("remote", "set-url", "origin", f"https://github.com/acme/bot-{slug}.git", cwd=folder)
        return remote, elsewhere, folder, lambda: hub.call("POST", "bots", dict(
            slug=slug, display_name=slug.title(), status="active", harness="codex", runner_id=computer.id,
            repo=f"acme/bot-{slug}", **more)) and Bot(hub, slug, computer)

    commit = "git add -A memory && git commit -qm Learned"
    # Unsaved work: nothing is pulled over it, and it is not committed for the bot. The file is not AGENTS.md, because
    # Rust keeps a section of its own in that one and commits it.
    remote, elsewhere, folder, add = ready("dirty")
    (folder / "knowledge/plan.md").write_text("Half a sentence\n")
    push(elsewhere, "knowledge/plan.md", "From elsewhere\n")
    computer.start()
    one_answer(hub, add().do("dirty", sh="true"), "dirty", "done dirty sh=0", seconds=120)
    time.sleep(5)
    assert (folder / "knowledge/plan.md").read_text() == "Half a sentence\n"
    assert on_github(remote, "knowledge/plan.md") == "From elsewhere\n"

    # Histories that went apart in one file: each side keeps its own until the bot joins them.
    remote, elsewhere, folder, add = ready("apart")
    push(elsewhere, "memory/state.md", "theirs\n")
    (folder / "memory").mkdir()
    (folder / "memory/state.md").write_text("ours\n")
    git("add", "-A", cwd=folder)
    git("commit", "-q", "-m", "Ours", cwd=folder)
    one_answer(hub, add().do("apart", sh="git status --porcelain"), "apart", "done apart sh=0", seconds=120)
    time.sleep(5)
    assert (folder / "memory/state.md").read_text() == "ours\n" and on_github(remote, "memory/state.md") == "theirs\n"
    assert not (folder / ".git/rebase-merge").exists() and computer.journal("sh", "apart")[0]["out"] == ""

    # A secret the turn was given goes to no remote.
    remote, elsewhere, folder, add = ready("secret")
    secret, bot = "fixture-9f31c7d2ab", add()
    key = hub.call("POST", "credentials", dict(name="Acme key", kind="api_key", env="ACME_KEY", secret=secret))
    print("  key", {name: value for name, value in key.items() if name in ("id", "credential")})
    hub.call("POST", f"credentials/{key['id']}/grants", dict(subject="bot:secret"))
    message = bot.do("secret", sh=f'mkdir -p memory && echo "$ACME_KEY" > memory/a.md && {commit}')
    runs = answered(hub, message, 120)
    assert len(runs) == 1 and runs[0]["state"] in GOOD and computer.journal("sh", "secret")[0]["code"] == 0, runs
    # The file is the proof that the turn had the key. A runner that masks the file on the disk keeps it from GitHub too.
    time.sleep(8)
    print("  secret here", (folder / "memory/a.md").read_text() == secret + "\n", "on GitHub", on_github(remote, "memory/a.md"))
    kept = subprocess.run(["git", "log", "--all", "-p"], cwd=folder, capture_output=True, text=True, check=True).stdout
    assert secret in kept, "the turn never had its key"
    sent = subprocess.run(["git", "log", "--all", "-p"], cwd=remote, capture_output=True, text=True, check=True).stdout
    assert secret not in sent, "a commit with the turn's key was pushed"

    # The usual way: the turn sees the newest files, and what it learned is on GitHub after it.
    remote, elsewhere, folder, add = ready("usual")
    push(elsewhere, "knowledge/new.md", "forty two\n")
    message = add().do("usual", sh=f"cat knowledge/new.md && mkdir -p memory && echo learned > memory/a.md && {commit}")
    one_answer(hub, message, "usual", "done usual sh=0", seconds=120)
    assert "forty two" in computer.journal("sh", "usual")[0]["out"]
    eventually(lambda: on_github(remote, "memory/a.md") == "learned\n", 60, "what the bot learned never reached GitHub")

    # A folder that people's branches share puts its own commits on top of theirs.
    remote, elsewhere, folder, add = ready("shared", shared=True)
    push(elsewhere, "memory/theirs.md", "theirs\n")
    (folder / "memory").mkdir()
    (folder / "memory/ours.md").write_text("ours\n")
    git("add", "-A", cwd=folder)
    git("commit", "-q", "-m", "Ours", cwd=folder)
    one_answer(hub, add().do("shared", sh="cat memory/ours.md memory/theirs.md"), "shared", "done shared sh=0", seconds=120)
    eventually(lambda: on_github(remote, "memory/ours.md") == "ours\n", 60, "the shared folder's commit never reached GitHub")
    assert on_github(remote, "memory/theirs.md") == "theirs\n"


@case
def several_turns_of_one_bot(company):
    """Each task has a worktree of its own, and the bot's own folder still has one turn at a time."""
    hub, computer = company.hub, company.computer("many").enrol().start()
    bot = computer.bot("many", origin=company.root / "many.git")
    main = str(computer.projects / "bot-many")

    def task(name):
        steps = f"sh={quote(f'mkdir -p memory && echo {name} > memory/{name}.md', safe='')} hold=both"
        return hub.call("POST", "tasks", dict(title=f"Task {name}", owner="bot:many", message=f"acme-do {name} {steps}"))["task"]

    one, two = task("one"), task("two")
    eventually(lambda: computer.journal("hold", "one") and computer.journal("hold", "two"), 120,
               "the two tasks did not run side by side")
    folders = [computer.journal("start", name)[0]["cwd"] for name in ("one", "two")]
    print("  folders", folders)
    assert len({*folders, main}) == 3, folders
    # A person's word in the chat waits for neither of them. A second one goes into the first one's turn, whose answer
    # holds both.
    first = bot.do("first", hold="chat")
    eventually(lambda: computer.journal("hold", "first"), 90, "the chat waited for the tasks")
    assert computer.journal("start", "first")[0]["cwd"] == main
    bot.do("second")
    time.sleep(5)
    assert not computer.journal("start", "second"), "two turns were in the bot's own folder at once"
    computer.release("chat")
    runs = answered(hub, first, 120)
    assert len(runs) == 1 and runs[0]["state"] in GOOD, runs
    in_order(hub, runs[0])
    assert replies(hub, first, "first") == ["done first\n\ndone second"], (runs[0]["final_text"], replies(hub, first, "second"))
    assert computer.journal("start", "second")[0]["cwd"] == main
    assert len(hub.rows("SELECT id FROM attempts WHERE bot_id=? AND task_id IS NULL", runs[0]["bot_id"])) == 1
    computer.release("both")
    for row in (one, two):
        run = eventually(lambda: hub.rows("SELECT * FROM attempts WHERE task_id=? AND finished_at IS NOT NULL", row["id"]), 90,
                         "a task never ended")[0]
        assert run["state"] in GOOD, run
        in_order(hub, run)
    # Both wrote to the bot's memory, and both are kept.
    for name in ("one", "two"):
        eventually(lambda: on_github(company.root / "many.git", f"memory/{name}.md") == f"{name}\n", 60,
                   f"what task {name} learned never reached the remote")
    assert not (Path(main) / ".git/index.lock").exists()


@case
def a_person_asks_a_quiet_computer(company):
    """A sign-in and a credential import begin at once though the computer asks for neither while its stream is up.

    The stand-in knows no `login`, so the sign-in fails as soon as it has begun. That is all this case needs."""
    hub, computer = company.hub, company.computer("asks").enrol().start()
    bot = computer.bot("asks")
    known = one_answer(hub, bot.do("settled"), "settled")["bot_id"]
    secrets = computer.projects / "secrets"
    secrets.mkdir(mode=0o700, exist_ok=True)
    # The hub names the bot by its id, and so does the file.
    own = secrets / f"{known}.env"
    own.write_text("ANVIL_KEY=forty-two-anvils\n")
    own.chmod(0o600)

    def began():
        return [row["at"] for row in computer.journal("unknown") if row["argv"][:1] == ["login"]]

    def sign_in(limit):
        before, asked = len(began()), time.time()
        path = f"computers/{computer.id}/logins"
        login = hub.call("POST", path, dict(runtime="codex"))["id"]
        eventually(lambda: len(began()) > before, 60, lambda: "never began: " + json.dumps(hub.call("GET", f"{path}/{login}")))
        took = began()[before] - asked
        eventually(lambda: hub.call("GET", f"{path}/{login}")["state"] == "failed", 60, "the sign-in never ended")
        print("  the sign-in began after %.2f s" % took)
        assert company.reference or took < limit, took

    def bring_in(limit):
        asked = time.time()
        made = hub.call("POST", "credential-imports", dict(bot="asks", env="ANVIL_KEY", name="Anvils"))["id"]
        posted, slow = time.time() - asked, []
        def look():
            at = time.time()
            row = hub.call("GET", "credential-imports/" + made)
            slow.append(time.time() - at)
            return row["state"] != "requested" and row
        done = eventually(look, 60, "the import never ended")
        print("  PROBE post %.2f s, slowest answer %.2f s of %d, created %s, done %s" % (posted, max(slow), len(slow), done["created_at"], done["updated_at"]))
        took = time.time() - asked
        print("  the import took %.2f s" % took, done["state"], done["message"])
        assert done["state"] == "done" and (company.reference or took < limit), (done, took)

    # Past the first round of questions after a connection, only a hint is this quick.
    time.sleep(45)
    for _ in range(2):
        sign_in(1.5)
        bring_in(1.5)
        time.sleep(7)
    # The hub goes away and comes back, and is asked at once.
    hub.kill()
    time.sleep(3)
    hub.start()
    sign_in(20)
    bring_in(20)


def handed_over_after_a_kill(company):
    """The first binary dies in a turn, and the other one finds what it left."""
    hub, computer = company.hub, company.computer("hand-crash").enrol().start()
    bot = computer.bot("heir")
    one_answer(hub, bot.do("before"), "before")
    message = bot.do("cut", stream=10, hold="cut")
    eventually(lambda: computer.journal("hold", "cut"), 60, "the turn never started")
    computer.kill()
    computer.use(company.other)
    computer.start()
    computer.release("cut")
    runs = answered(hub, message, 300, cut_off=True)
    for run in runs:
        in_order(hub, run)
    good = [run for run in runs if run["state"] in GOOD]
    print("  runs", [(run["state"], run["outcome"], run["result"]) for run in runs])
    assert len(good) == 1 and len(replies(hub, message, "cut")) == 1, runs
    one_answer(hub, bot.do("after"), "after", seconds=120)


class Company:
    def __init__(self, root, runner, other, reference):
        self.root, self.runner, self.other, self.reference = Path(root), runner, other, reference
        self.hub, self.computers, self.facts = Hub(self.root / "hub", SOURCE, PYTHON), [], {}
        self.hub.start()
        providers = self.hub.call("GET", "providers")
        self.hub.call("PUT", "providers", dict(enabled=["openai"], runtime="", model="",
                                               expected_revision=providers.get("revision", 0)))

    def computer(self, label):
        made = Computer(self.hub, self.root / label, self.runner, label)
        self.computers.append(made)
        return made

    def explain(self, mark):
        """What happened, for whoever reads the failure. All of it is synthetic."""
        for computer in self.computers:
            print(f"--- {computer.label}: provider journal")
            for row in computer.journal()[-12:]:
                print("   ", json.dumps(row)[:1500])
            print(f"--- {computer.label}: runner log")
            print("\n".join(line[:600] for line in (computer.log.read_text(errors="replace") if computer.log.exists() else "")
                            .splitlines()[-40:]))
        print("--- hub: runs")
        for row in self.hub.rows("SELECT * FROM attempts ORDER BY rowid DESC LIMIT 4"):
            print("   ", json.dumps({key: value for key, value in row.items() if value not in (None, "", 0)}, default=str)[:1500])
        print("--- hub: log since the case began")
        lines = self.hub.log.read_text(errors="replace")[mark:].splitlines()
        told = [line for line in lines if " 200" not in line and " 204" not in line]
        print("\n".join(line[:400] for line in told[-50:]))

    def close_computers(self):
        for computer in self.computers:
            if computer.process is not None:
                try:
                    computer.stop()
                except subprocess.TimeoutExpired:
                    computer.kill()
        self.computers = []


def main():
    words, other = sys.argv[1:], None
    reference = "--reference" in words
    if reference:
        words.remove("--reference")
    if "--other" in words:
        at = words.index("--other")
        other = Path(words[at + 1]).resolve()
        del words[at:at + 2]
    runner, wanted = Path(words[0]).resolve(), words[1:]
    cases = [*CASES, handed_over_after_a_kill] if other else CASES
    failed = []
    with tempfile.TemporaryDirectory(prefix="acme-", dir=os.environ.get("RUNNER_TEMP")) as root:
        company = Company(root, runner, other, reference)
        try:
            for function in cases:
                if wanted and function.__name__ not in wanted:
                    continue
                began, mark = time.monotonic(), company.hub.log.stat().st_size
                print("::group::" + function.__name__, flush=True)
                try:
                    function(company)
                    print("ok %.1f s" % (time.monotonic() - began))
                except Exception:
                    failed.append(function.__name__)
                    traceback.print_exc(file=sys.stdout)
                    if company.hub.process is None:
                        company.hub.start()
                    company.explain(mark)
                finally:
                    company.close_computers()
                    print("::endgroup::", flush=True)
                    print(("FAILED " if failed and failed[-1] == function.__name__ else "ok     ") + function.__name__, flush=True)
        finally:
            company.hub.stop()
    if failed:
        print("::error::failed: " + ", ".join(failed))
        sys.exit(1)
    print("PASS")


if __name__ == "__main__":
    main()
