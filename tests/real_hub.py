#!/usr/bin/env python3
"""One runner binary against the real Tico hub.

    TICO_SOURCE=... TICO_PYTHON=... tests/real_hub.py RUNNER [--reference] [--other RUNNER] [CASE...]

The hub is Tico's own server on a new database, for a made-up company, Acme. Nothing of
the hub is imitated here, so a wrong idea about the wire shows up as the hub's refusal
and not as a test that agrees with the runner. The provider is `fake-codex-hub`, whose
turns do what their prompt says. Every outcome is read from the hub: its API or its
database, never the runner's own word. `--other` adds the case where RUNNER dies in a
turn and the other binary takes over its state folder. `--reference` is for the Rust
runner: how soon it answers a person is printed, not judged, and its known defects, listed
below, have to show."""
from datetime import datetime
import contextlib
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from urllib.parse import quote

sys.dont_write_bytecode = True
from real_hub_server import Hub, Line, Refused, Viewer, eventually  # noqa: E402

HERE = Path(__file__).resolve().parent
SOURCE = Path(os.environ["TICO_SOURCE"]).resolve()
PYTHON = Path(os.environ["TICO_PYTHON"]).absolute()  # a venv's python is a link that must not be resolved
COUNTED = (600, 50, 400)  # one turn of the stand-in as the hub counts it: its 1000 input tokens less the cached ones
CLAUDE = dict(harness="claude", model="claude-opus-5-6")  # what makes an agent one of Claude's
OPEN = ("queued", "leased", "running", "pending", "held")  # the hub's words for work that is not over
GOOD = ("completed", "done", "succeeded")
CASES = []
OLD_DEFAULT = "the worktree starts from the branch that was the default before"
NOT_HANDED_ON = "the hub did not hand the checkout on to the new computer"
FORGOTTEN = "what a watcher found before its runner was killed never reached the hub"
LEAKED = "a commit that had to stay on its computer is on the origin"
UNSEEN = "a commit that nobody looked at has a copy"
# What the Rust runner of the pinned Tico source gets wrong: a case's name and how its failure begins. With `--reference`
# such a case has to fail for exactly this reason: any other failure is one, and so is a pass, which says the entry here
# is out of date.
RUST_DEFECTS = {"watcher_cut_off_by_a_crash": FORGOTTEN}


def case(function):
    CASES.append(function)
    return function


def git(*words, cwd):
    subprocess.run(["git", "-c", "user.name=Ana", "-c", "user.email=ana@acme.example", *words], cwd=cwd, check=True,
                   capture_output=True, env={"PATH": "/usr/bin:/bin", "HOME": str(cwd), "GIT_CONFIG_NOSYSTEM": "1"})


def runner_root(binary):
    """Use the matching checkout for an older Rust binary in parity-hub."""
    return Path(binary).parent if Path(binary).name == "runner" and (Path(binary).parent / "runner-rs/Cargo.toml").is_file() else SOURCE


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
            "LANG": "C.UTF-8", "TICO_ROOT": str(runner_root(self.runner)), "TICO_RUNNER_PYTHON": str(PYTHON), "TICO_RUNNER_SELF_UPDATE": "0",
            "OPENAI_API_KEY": "fixture-openai-key",
        }

    def use(self, runner):
        """The same computer and state folder, with another program as its runner."""
        assert self.process is None
        self.runner = Path(runner)
        self.env["TICO_ROOT"] = str(runner_root(self.runner))
        (self.bin / "tico-runner").unlink()
        (self.bin / "tico-runner").symlink_to(self.runner)
        if self.runner == getattr(self, "migration_candidate", None):
            check = self.command("doctor", "--check-migration")
            assert check.returncode == 0, check.stderr
            assert json.loads(check.stdout) == {"credential_migration": "clear"}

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

    def start(self, browser=False):
        assert self.process is None
        # Blood takes no work until its registration says so. Rust ignores the names it does not know.
        kept = self.settings()
        if getattr(self, "native_enrollment", False):
            assert "claim_work" not in kept, "a parity case must start from unmodified enrollment"
        else:
            kept["claim_work"] = True
        kept.update(browser=browser, clean_caches=False)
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
        # The last line may be half written.
        lines = [json.loads(line) for line in path.read_text().split("\n")[:-1]] if path.exists() else []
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


def result(run):
    """What the runner sent with the end of this run, as the hub kept it."""
    return json.loads(run["result"] or "{}")


def ended(hub, message, seconds=60):
    """The first run of a message once it is over, though its job may wait for another."""
    return eventually(lambda: [run for run in attempts(hub, message)[:1] if run["state"] not in OPEN], seconds,
                      lambda: "still running " + json.dumps(attempts(hub, message), default=str))[0]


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
    computer = company.computer("chat").enrol()
    computer.native_enrollment = getattr(company, "native_enrollment", False)
    hub, computer = company.hub, computer.start()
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
    # How the time was spent, and that the session is a new one.
    told = result(run)
    print("  result", json.dumps({key: told.get(key) for key in ("session", "timings")}))
    assert told["session"]["kind"] == "new" and told["timings"]["phases"], told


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
def refused_credentials_end(company):
    """A hub that refuses a turn's credentials for good gets the turn back unstarted, with its own words for why. It
    waits longer before each new try, and the same reason three times ends it, so it does not go round for ever."""
    hub, computer = company.hub, company.computer("refused").enrol().start()
    bot = computer.bot("refused")
    one_answer(hub, bot.do("before"), "before")
    key = hub.call("POST", "credentials", dict(name="Acme project", kind="api_key", env="ACME_KEY", secret="acme42"))["id"]
    hub.call("POST", f"credentials/{key}/grants", dict(subject="bot:refused"))
    # The hub gives a sign-in to no turn. One that is kept as the id of a tool behind its proxy is refused each time.
    now = hub.rows("SELECT created_at FROM credentials WHERE id=?", key)[0]["created_at"]
    hub.change("INSERT INTO tools(id,name,delivery,created_by,created_at,updated_at) VALUES('acme-tool','Acme','proxy','human:ana',?,?)", now, now)
    hub.change("UPDATE credentials SET kind='oauth', env='ACME_PROJECT_ID', tool_id='acme-tool' WHERE id=?", key)
    message = bot.do("locked")
    runs = sorted(answered(hub, message, 240), key=lambda run: run["created_at"])
    told = [[json.loads(row["payload"]).get("runner_error") for row in events(hub, run) if row["kind"] == "diagnostic"] for run in runs]
    print("  runs", [(run["state"], run["started_at"], (run["final_text"] or "")[:200]) for run in runs], told)
    assert len(runs) == 3 and not any(run["started_at"] for run in runs), runs
    assert all(any("never shown" in (why or "") for why in said) for said in told), told
    assert [run["state"] for run in runs] == ["expired", "expired", "failed"] and "couldn't start" in runs[-1]["final_text"], runs
    assert not computer.journal("start", "locked")
    # Once the hub gives the credentials again, the next message is answered.
    hub.change("UPDATE credentials SET kind='api_key' WHERE id=?", key)
    one_answer(hub, bot.do("after"), "after")


@case
def follow_up_and_resume(company):
    hub, computer = company.hub, company.computer("resume").enrol().start()
    bot = computer.bot("resume")
    first = one_answer(hub, bot.do("one"), "one")
    second = one_answer(hub, bot.do("two"), "two")
    assert first["thread_id"] == second["thread_id"], (first["thread_id"], second["thread_id"])
    assert result(second)["session"]["kind"] == "resumed", result(second)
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
def spent_plan(company):
    """The hub learns when a spent plan is back, so it can wait for that and not guess.

    The hub waits at most 30 minutes, whatever it is told, and stores the end of its own wait. So the plan
    here is back sooner than that: a runner that names no time, or a wrong one, leaves half an hour."""
    hub, computer = company.hub, company.computer("spent").enrol().start()
    bot = computer.bot("spent")
    back = time.time() + 1200
    run = ended(hub, bot.do("spent", limit=1200))
    told = result(run)
    print("  result", run["state"], json.dumps({key: told.get(key) for key in ("limited", "limit_resets_at", "failure")}))
    assert run["state"] == "failed" and told["limited"] is True, run
    assert told["failure"]["kind"] == "usage_limit" and told["failure"]["code"] == "api_error_429", told
    when = datetime.fromisoformat(told["limit_resets_at"]).timestamp()
    assert abs(when - back) < 120, (when, back)


@case
def fallback_the_hub_can_follow(company):
    """While a fallback works, the hub knows its session. Without that, a lease that ends then is continued from
    the first provider's session, which holds none of the work."""
    hub, computer = company.hub, company.computer("spare").enrol()
    shutil.copy(HERE / "fake-claude-hub", computer.bin / "claude")
    computer.start()
    bot = computer.bot("spare")
    settings = hub.call("GET", "providers")
    choice = dict(enabled=settings["enabled"], runtime="", model="")
    hub.call("PUT", "providers", dict(choice, enabled=["openai", "anthropic"], expected_revision=settings["revision"]))
    try:
        revision = hub.rows("SELECT c.revision FROM bot_config c JOIN bots b ON b.id=c.bot WHERE b.slug='spare'")[0]["revision"]
        hub.call("POST", "bots/spare/fallback", dict(expected_revision=revision, fallback=dict(
            harness="claude", model="claude-opus-5-6")))
        eventually(lambda: "claude" in json.dumps(hub.rows("SELECT readiness FROM runner_states WHERE runner_id=?", computer.id)),
                   60, "the computer never said that it has Claude")
        message = bot.do("spare", limit=5400)
        session = eventually(lambda: computer.journal("claude", "spare"), 60,
                             lambda: "the fallback never started " + json.dumps(attempts(hub, message), default=str))[0]["session"]
        now = eventually(lambda: [told for told in map(result, attempts(hub, message)) if told.get("source_running")], 30,
                         lambda: "the hub does not know the fallback " + json.dumps(attempts(hub, message), default=str))[0]
        print("  while it runs", json.dumps(now))
        source = now["source_continuation"]
        # Both names mean the same harness to either runner and to the hub.
        assert source["thread_id"] == session and source["runtime"] == "claude", source
        assert source["harness"] in ("claude", "claude-code"), source
        computer.release("claude")
        run = answered(hub, message)[0]
        told = result(run)
        assert run["state"] in GOOD and told["fallback"] == "claude" and "claude did spare" in run["final_text"], run
        in_order(hub, run)
    finally:
        settings = hub.call("GET", "providers")
        hub.call("PUT", "providers", dict(choice, expected_revision=settings["revision"]))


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
def browser_download(company):
    """A bot gets the file that its browser downloaded, and is told in words when it cannot have it."""
    if company.reference:
        # Preserve the legacy --reference case list. parity_hub uses the same
        # strict assertions for all three binaries, including both Rust builds.
        print("  not run by --reference: use parity_hub for the three-way download check")
        return
    if company.rust_layout and not sys.platform.startswith("linux"):
        raise RuntimeError("Rust requires Linux PATH discovery to select a synthetic browser")
    hub, computer, site = company.hub, company.computer("browsing").enrol(), "shop.acme.example"
    # Rust discovers the executable by name. Blood also accepts an explicit
    # path. Refuse the case before launch if either would select real Chrome.
    browser = (HERE / "fake-browser-cdp").resolve(strict=True)
    if not os.access(browser, os.X_OK):
        raise RuntimeError("the synthetic browser must be executable")
    for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser"):
        (computer.bin / name).symlink_to(browser)
        found = shutil.which(name, path=computer.env["PATH"])
        if not found or not browser.samefile(found):
            raise RuntimeError(f"{name} must resolve to the synthetic browser")
    computer.env["TICO_BROWSER_PATH"] = str(browser)
    computer.start(browser=True)
    bot = computer.bot("browsing")
    tool = hub.call("POST", "website-tools", dict(name="Acme shop", sites=[site]))["id"]
    hub.call("POST", f"website-tools/{tool}/accounts", dict(username="", password="synthetic-shop", holder=None, all_bots=True))
    eventually(lambda: "browser_v1" in (hub.rows("SELECT capabilities FROM runners_with_state WHERE id=?", computer.id)[0][
        "capabilities"] or ""), 60, "the hub was never told of a browser")

    def fetch(name, file, size):
        page = f"https://{site}/files?name={file}&size={size}"
        message = bot.do(name, sh=f"set -e; tico browser open {site} '{page}'; tico browser read {site}; "
                                  f"tico browser click {site} e2; tico browser download {site} --out got")
        answered(hub, message, 120)
        done = computer.journal("sh", name)
        assert len(done) == 1, (done, computer.log.read_text(errors="replace")[-2000:])
        return done[0]

    data, folder = bytes(range(256)) * 4096, computer.projects / "bot-browsing/got"
    got = fetch("report", "report.csv", 700000)
    assert got["code"] == 0 and str(folder / "report.csv") in got["out"], got
    assert (folder / "report.csv").read_bytes() == data[:700000]
    # Tico takes no request this large, whatever the size it names.
    large = fetch("large", "large.bin", 30_000_000)
    assert large["code"] != 0, large
    # The browser is still of use.
    empty = fetch("small", "small.bin", 1)
    assert empty["code"] == 0 and (folder / "small.bin").read_bytes() == data[:1], empty
    assert sorted(path.name for path in folder.iterdir()) == ["report.csv", "small.bin"]
    # Keep the user-facing error check after recovery so an incorrect reason
    # for a rejected download does not hide a second failure on the next one.
    assert "exceeds the size limit" in large["out"] + large["err"], large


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


def shared_origin(root, name="origin"):
    """A repository of the company that anybody here may push to."""
    origin = root / name
    origin.mkdir()
    (origin / "README.md").write_text("Anvils\n")
    (origin / ".gitignore").write_text("*.local\n")
    git("init", "-q", "-b", "main", ".", cwd=origin)
    git("add", "-A", cwd=origin)
    git("commit", "-q", "-m", "Start", cwd=origin)
    return origin


def branch_files(origin, branch):
    """The files on a branch of the origin, or nothing when it has no such branch."""
    done = subprocess.run(["git", "ls-tree", "-r", "--name-only", branch, "--"], cwd=origin, capture_output=True, text=True)
    return done.stdout.split() if done.returncode == 0 else []


def tip(folder, name="HEAD"):
    done = subprocess.run(["git", "rev-parse", "--verify", "--quiet", name], cwd=folder, capture_output=True, text=True)
    return done.stdout.strip()


COMMIT = "git add {0} && git -c user.name=Ana -c user.email=ana@acme.example commit -qm {0}"


def git_log(folder):
    return subprocess.run(["git", "log", "-3", "-p"], cwd=folder, capture_output=True, text=True).stdout[-3000:]


def in_worktree(origin, *steps):
    """The steps of a turn that makes its task's worktree and goes on in it."""
    add = f'tico task worktree add file://{origin} --task "$HUB_TASK_ID"'
    return " && ".join([f"MADE=$({add})", "cd \"$(printf %s \"$MADE\" | sed -n 's/.*\"workspace_path\": *\"\\([^\"]*\\)\".*/\\1/p')\"", *steps])


def worktree_of(hub, task):
    found = hub.rows("SELECT * FROM task_links WHERE task_id=? AND kind='worktree'", task)
    return dict(found[0], detail=json.loads(found[0]["detail"] or "{}")) if found else {}


def worktree_task(hub, computer, slug, title, steps):
    """A task whose bot makes its worktree and works in it. Returns the task, its link and the folder."""
    name = title.split()[0].lower()
    ask = f"acme-do {name} sh={quote(steps, safe='')}"
    task = hub.call("POST", "tasks", dict(title=title, owner="bot:" + slug, message=ask))["task"]["id"]
    eventually(lambda: hub.rows("SELECT * FROM attempts WHERE task_id=? AND finished_at IS NOT NULL", task), 120,
               lambda: "the task never ran " + json.dumps(hub.rows("SELECT * FROM attempts WHERE task_id=?", task), default=str))
    did = computer.journal("sh", name)
    assert did and did[0]["code"] == 0, did
    link = worktree_of(hub, task)
    assert link["state"] == "present", link
    return task, link, computer.projects / link["path"]


def until_link(hub, task, test, why, seconds=240):
    began = time.monotonic()
    link = eventually(lambda: (lambda row: row if row and test(row) else None)(worktree_of(hub, task)), seconds,
                      lambda: why + " " + json.dumps(worktree_of(hub, task), default=str))
    print(f"  {time.monotonic() - began:5.1f} s until not: {why}")
    return link


def saved_branch(task, link):
    return f"wip/{task[:8]}-{link['id'][:6]}"


def copied(origin, task, link, head, limit=420):
    """Waits for the copy itself. An idle Rust runner makes it at its next pass, up to five minutes later, and tells
    the hub about it only at the pass after that."""
    began, copy = time.monotonic(), saved_branch(task, link)
    eventually(lambda: tip(origin, copy) == head, limit, lambda: f"the commit has no copy, {copy} is at {tip(origin, copy)!r}")
    print(f"  {time.monotonic() - began:5.1f} s until the commit had a copy")


@case
def finished_worktree_saved_and_brought_back(company):
    """Commits that are nowhere else are copied to the origin while their task is open. The checkout of a closed
    task goes, and only after all of it is there. Reopening the task brings the same work back."""
    hub, computer = company.hub, company.computer("tidy").enrol().start()
    computer.bot("tidy")
    origin = shared_origin(computer.root)
    task, link, folder = worktree_task(hub, computer, "tidy", "Polish the anvil", in_worktree(
        origin, "echo one > work.txt", COMMIT.format("work.txt"), "echo draft > draft.txt"))
    head, copy = tip(folder), saved_branch(task, link)
    copied(origin, task, link, head)
    assert "draft.txt" not in branch_files(origin, copy)
    assert folder.is_dir() and not tip(origin, link["branch"]), "the copy published the task's branch"
    hub.call("POST", f"tasks/{task}/move", dict(to="closed", why="The anvil is sold"))
    until_link(hub, task, lambda row: row["state"] == "removed", "the finished task keeps its checkout")
    assert not folder.exists()
    assert {"work.txt", "draft.txt"} <= set(branch_files(origin, copy)), branch_files(origin, copy)
    assert branch_files(origin, "main") == [".gitignore", "README.md"]
    hub.call("POST", f"tasks/{task}/move", dict(to="reopen", why="It came back"))
    back = until_link(hub, task, lambda row: row["state"] == "present", "the reopened task has no checkout")
    assert (back["id"], back["path"], back["branch"]) == (link["id"], link["path"], link["branch"]), back
    assert (folder / "work.txt").read_text() == "one\n" and (folder / "draft.txt").read_text() == "draft\n"
    named = subprocess.run(["git", "branch", "--show-current"], cwd=folder, capture_output=True, text=True).stdout.strip()
    assert named == link["branch"] and tip(folder, "HEAD~1") == head, named


@case
def finished_worktree_that_must_stay(company):
    """A checkout stays when saving it would publish a secret, or when it holds what Git does not save."""
    hub, computer = company.hub, company.computer("keeper").enrol().start()
    computer.bot("keeper")
    origin = shared_origin(computer.root)
    made = {}
    for title, name, text, why in (
            ("Forge the key", "notes.txt", "ghp_" + "a1" * 18, "Possible secret in unsaved changes"),
            ("Guard the settings", ".env", "MODE=plain", "skipped unsafe or oversized files: .env"),
            ("List the prices", "prices.local", "one", "ignored files")):
        task, link, folder = worktree_task(hub, computer, "keeper", title, in_worktree(origin, f"echo {text} > {name}"))
        made[task] = (link, folder / name, text, why)
    for task in made:
        hub.call("POST", f"tasks/{task}/move", dict(to="closed", why="Not needed"))
    for task, (link, file, text, why) in made.items():
        row = until_link(hub, task, lambda row: row["detail"].get("error"), f"no word on {file.name}")
        assert why in row["detail"]["error"] and row["state"] == "present", row
        assert file.read_text() == text + "\n"
        assert not tip(origin, saved_branch(task, link)), "something of a kept checkout was published"


@case
def default_branch_with_a_new_name(company):
    """The next worktree starts from the origin's default branch, also after somebody renamed it."""
    hub, computer = company.hub, company.computer("renamed").enrol().start()
    computer.bot("renamed")
    origin = shared_origin(computer.root)
    worktree_task(hub, computer, "renamed", "Before the change", in_worktree(origin, "ls"))
    git("branch", "-m", "main", "trunk", cwd=origin)
    git("commit", "-q", "--allow-empty", "-m", "On trunk", cwd=origin)
    task, link, folder = worktree_task(hub, computer, "renamed", "After the change", in_worktree(origin, "ls"))
    assert tip(folder) == tip(origin, "trunk"), OLD_DEFAULT


@case
def no_worktree_on_a_full_disk(company):
    """Under 5 GB free no worktree is begun, and the same command works once there is room."""
    hub, computer = company.hub, company.computer("small").enrol()

    def mount(size, *kind):
        subprocess.run(["sudo", "-n", "mount", *(kind or ["-o", "remount"]), "-o", f"size={size},uid={os.getuid()},mode=755",
                        *(["tmpfs"] if kind else []), str(computer.projects)], check=True)

    mount("1G", "-t", "tmpfs")
    try:
        computer.start()
        computer.bot("small")
        origin = shared_origin(computer.root)
        ask = lambda name: f"acme-do {name} sh=" + quote(f'tico task worktree add file://{origin} --task "$HUB_TASK_ID"', safe="")
        task = hub.call("POST", "tasks", dict(title="Find a place", owner="bot:small", message=ask("full")))["task"]["id"]
        did = eventually(lambda: computer.journal("sh", "full"), 120, "the task never ran")
        assert did[0]["code"] != 0 and "Not enough disk to create worktree" in did[0]["out"], did
        assert not list(computer.projects.glob("repos/*/.git")), "a clone was begun"
        mount("8G")
        eventually(lambda: hub.rows("SELECT 1 FROM attempts WHERE task_id=? AND finished_at IS NOT NULL", task), 60, "the turn did not end")
        hub.call("POST", f"tasks/{task}/comments", dict(text=ask("room"), to="bot:small"))
        did = eventually(lambda: computer.journal("sh", "room"), 120, "the comment woke nobody")
        assert did[0]["code"] == 0 and (computer.projects / worktree_of(hub, task)["path"] / "README.md").exists(), did
    finally:
        if computer.process is not None:
            computer.stop()
        subprocess.run(["sudo", "-n", "umount", "--lazy", str(computer.projects)], check=True)


def give_bot(hub, slug, known, source, target):
    """The bot's own folder on its next computer, and the bot moved there once the hub knows it is the same."""
    here, there = source.projects / f"bot-{slug}", target.projects / f"bot-{slug}"
    # Cloned, because Git's own upkeep may be at work in the folder.
    git("clone", "-q", "--no-local", str(here), str(there), cwd=target.projects)
    published = subprocess.check_output(["git", "remote", "get-url", "origin"], cwd=here, text=True).strip()
    git("remote", "set-url", "origin", published, cwd=there)
    eventually(lambda: reported(hub, source, known).get("repository_revision") == tip(source.projects / f"bot-{slug}"), 90,
               lambda: "no word on the current commit " + json.dumps(reported(hub, source, known)))
    return lambda: move(hub, slug, target)


@case
def worktree_follows_its_bot(company):
    """A bot moves to another computer in the middle of a task. The old computer saves the checkout and gives it up,
    and the new one has it ready before the bot asks."""
    hub = company.hub
    first, second = (company.computer(name).enrol().start() for name in ("first", "second"))
    first.bot("rover", origin=company.root / "rover.git")
    origin = shared_origin(first.root)
    task, link, folder = worktree_task(hub, first, "rover", "Carry the anvil", in_worktree(
        origin, "echo one > work.txt", COMMIT.format("work.txt"), "echo draft > draft.txt", "echo mine > own.local"))
    known = hub.rows("SELECT bot_id FROM attempts WHERE task_id=?", task)[0]["bot_id"]
    give_bot(hub, "rover", known, first, second)()
    until_link(hub, task, lambda row: not folder.exists(), "the old computer keeps the checkout")
    row = until_link(hub, task, lambda row: row["computer_id"] == second.id and row["state"] == "present", NOT_HANDED_ON, 90)
    there = second.projects / row["path"]
    assert (there / "work.txt").read_text() == "one\n" and (there / "draft.txt").read_text() == "draft\n"
    aside = list(folder.parent.glob(".left-behind/*/own.local"))
    assert len(aside) == 1 and aside[0].read_text() == "mine\n", aside


@case
def worktree_of_a_retired_computer(company):
    """A computer is retired while it holds the only checkout of an open task. The bot's next computer goes on from
    the copy the old one made, with the commit that is on no task branch."""
    hub = company.hub
    old, new = (company.computer(name).enrol().start() for name in ("old", "new"))
    old.bot("scout", origin=company.root / "scout.git")
    origin = shared_origin(old.root)
    task, link, folder = worktree_task(hub, old, "scout", "Weigh the anvil", in_worktree(
        origin, "echo one > work.txt", COMMIT.format("work.txt")))
    head = tip(folder)
    copied(origin, task, link, head)
    assert not tip(origin, link["branch"]), "the copy published the task's branch"
    known = hub.rows("SELECT bot_id FROM attempts WHERE task_id=?", task)[0]["bot_id"]
    go = give_bot(hub, "scout", known, old, new)
    hub.call("POST", f"computers/{old.id}/revoke", dict(confirm_assigned=True))
    go()
    hub.call("POST", f"tasks/{task}/comments", dict(text=f"acme-do again sh={quote(in_worktree(origin, 'ls'), safe='')}",
                                                    to="bot:scout"))
    did = eventually(lambda: new.journal("sh", "again"), 120, "the comment woke nobody")
    assert did[0]["code"] == 0 and "work.txt" in did[0]["out"].split(), did
    row = until_link(hub, task, lambda row: row["computer_id"] == new.id and row["state"] == "present",
                     "the new computer has no checkout")
    assert row["branch"] == link["branch"] and tip(new.projects / row["path"]) == head, row


@case
def worktree_prepared_for_a_waiting_task(company):
    """A bot at its limit of worktrees is told to wait. Its computer prepares the checkout once there is a place."""
    hub, computer = company.hub, company.computer("queue").enrol().start()
    bot = computer.bot("queue")
    one_answer(hub, bot.do("ready"), "ready")
    origin = shared_origin(computer.root)
    other = hub.call("POST", "tasks", dict(title="Everything else", owner="bot:queue"))["task"]["id"]
    # A hundred earlier checkouts, on no computer in particular.
    hub.change("WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i+1 FROM n WHERE i<100) "
               "INSERT INTO task_links(id,task_id,kind,url,title,state,added_by,created_at,repo,branch,path,detail) "
               "SELECT 'old'||i,t.id,'worktree','worktree:old'||i,'Old','present',t.owner_id,t.created_at,'acme/old',"
               "'old'||i,'old/'||i,json_object('owner',t.owner_id) FROM n, tasks t WHERE t.id=?", other)
    ask = "acme-do waits sh=" + quote(f'tico task worktree add file://{origin} --task "$HUB_TASK_ID"', safe="")
    task = hub.call("POST", "tasks", dict(title="Wait for a place", owner="bot:queue", message=ask))["task"]["id"]
    did = eventually(lambda: computer.journal("sh", "waits"), 120, "the task never ran")
    assert did[0]["code"] != 0 and "No room for another worktree now" in did[0]["out"], did
    assert [row["state"] for row in hub.rows("SELECT state FROM worktree_waits WHERE task_id=?", task)] == ["waiting"]
    hub.change("DELETE FROM task_links WHERE task_id=? AND id LIKE 'old%'", other)
    row = until_link(hub, task, lambda row: row["state"] == "present", "the waiting task has no checkout")
    assert row["detail"]["checkout_state"] == "ready" and (computer.projects / row["path"] / "README.md").exists(), row
    eventually(lambda: hub.rows("SELECT 1 FROM worktree_waits WHERE task_id=? AND state='woken'", task), 60, "nobody told the task")


KEY = "fixture-4c81e09d7b"


class Held:
    """A task with a checkout of each of two repositories, a clean one and one with a draft that is in no commit. Each
    has a commit that must not leave the computer."""

    def __init__(self, hub, computer, slug, again, hold=""):
        """With `again` an earlier turn makes the checkouts, and the commits come in a later one."""
        self.hub, self.slug, self.again = hub, slug, again
        self.clean, self.drafted = (shared_origin(computer.root, f"{slug}-{name}") for name in ("clean", "drafted"))
        key = ['test -n "$ACME_KEY"', 'echo "$ACME_KEY" > key.txt', COMMIT.format("key.txt")]
        work = [f"({in_worktree(self.clean, *key)})", f"({in_worktree(self.drafted, *key, 'echo draft > draft.txt')})"]
        ready = [f"({in_worktree(origin, 'echo one > one.txt', COMMIT.format('one.txt'))})" for origin in (self.clean, self.drafted)]
        ask = lambda name, steps, *more: " ".join([f"acme-do {name} sh=" + quote(" && ".join(steps), safe=""), *more])
        last = ask(slug + "key", work, *([f"hold={hold}"] if hold else []))
        first = ask(slug + "one", ready) if again else last
        self.task = hub.call("POST", "tasks", dict(title=f"Work of {slug}", owner="bot:" + slug, message=first))["task"]["id"]
        if again:
            eventually(lambda: hub.rows("SELECT 1 FROM attempts WHERE task_id=? AND finished_at IS NOT NULL", self.task), 120,
                       "the first turn never ended")
            did = computer.journal("sh", slug + "one")
            assert did and did[0]["code"] == 0, did
            hub.call("POST", f"tasks/{self.task}/comments", dict(text=last, to="bot:" + slug))
        did = eventually(lambda: computer.journal("sh", slug + "key"), 120, "the turn never ran")
        assert did[0]["code"] == 0, did
        self.rows = self.links()
        self.folders = {name: computer.projects / row["path"] for name, row in self.rows.items()}
        self.heads = {name: tip(folder) for name, folder in self.folders.items()}
        assert sorted(self.rows) == ["clean", "drafted"], self.rows
        for folder in self.folders.values():
            assert (folder / "key.txt").read_text() == KEY + "\n" and not git_said(folder, "status", "--porcelain", "key.txt")

    def links(self):
        found = self.hub.rows("SELECT * FROM task_links WHERE task_id=? AND kind='worktree'", self.task)
        return {"clean" if "-clean" in row["path"] else "drafted": dict(row, detail=json.loads(row["detail"] or "{}")) for row in found}

    def here(self):
        """Nothing of it is on an origin, and all of it is where the turn left it."""
        for name, origin in (("clean", self.clean), ("drafted", self.drafted)):
            found = subprocess.run(["git", "cat-file", "-e", self.heads[name]], cwd=origin, capture_output=True)
            assert found.returncode, f"{LEAKED}: {self.slug}, {name}, {git_said(origin, 'for-each-ref', '--contains', self.heads[name])}"
            assert KEY not in git_said(origin, "log", "--all", "-p"), f"{LEAKED}: {self.slug}, {name}, in another commit"

    def until_told(self, what, why):
        """Waits until the hub was told of each checkout why it stays. A Rust runner tries a copy at one pass and
        tells of it at the next, five minutes later, and the commit may just have missed a pass: twice that and more."""
        def told():
            self.here()
            rows = self.links()
            return rows if all(why in (row["detail"].get(what) or "") for row in rows.values()) else None
        began = time.monotonic()
        rows = eventually(told, 720, lambda: f"{self.slug}: no word on {why!r} " + json.dumps(self.links(), default=str))
        print(f"  {time.monotonic() - began:5.1f} s until the hub knew: {self.slug}, {what}, " + "; ".join(
            f"{name}: {row['detail'][what]}" for name, row in sorted(rows.items())))
        for name, folder in self.folders.items():
            assert rows[name]["state"] == "present" and tip(folder) == self.heads[name], rows[name]
        assert (self.folders["drafted"] / "draft.txt").read_text() == "draft\n"


def git_said(folder, *words):
    return subprocess.run(["git", *words], cwd=folder, capture_output=True, text=True).stdout.strip()


def held_places(company, first, hold=""):
    """Two bots with the same key on one computer, each with a task whose checkouts must stay."""
    hub = company.hub
    key = hub.call("POST", "credentials", dict(name=f"Key of {first.label}", kind="api_key", env="ACME_KEY", secret=KEY))
    made = []
    for part, again in (("closes", True), ("moves", False)):
        slug = first.label + part
        first.bot(slug, origin=company.root / f"{slug}.git")
        hub.call("POST", f"credentials/{key['id']}/grants", dict(subject="bot:" + slug))
        made.append(Held(hub, first, slug, again, hold))
    return made


def stop_all(hub, *slugs, wait=0):
    """Ends what these bots run now. The hub wakes a bot again, some minutes after a stop, for a task still its own."""
    running = lambda: [(slug, row["id"]) for slug in slugs for row in hub.rows(
        "SELECT a.id FROM attempts a JOIN bots b ON b.id=a.bot_id WHERE b.slug=? AND a.finished_at IS NULL", slug)]
    for slug, run in running():
        hub.call("POST", f"bots/{slug}/stop", dict(run_id=run))
    if wait:
        eventually(lambda: not running(), wait, lambda: f"still running: {running()}")


def closed_and_moved(company, first, second, closes, moves, why):
    """One task is closed and the bot of the other gets another computer. Both would take the checkouts away."""
    hub = company.hub
    known = hub.rows("SELECT bot_id FROM attempts WHERE task_id=?", moves.task)[0]["bot_id"]
    give_bot(hub, moves.slug, known, first, second)()
    hub.call("POST", f"tasks/{closes.task}/move", dict(to="closed", why="The anvil is sold"))
    closes.until_told("error", why)
    moves.until_told("error", why)
    # A later pass must not go another way.
    time.sleep(75)
    closes.here()
    moves.here()


@case
def commit_with_a_secret_stays_here(company):
    """A turn commits a secret it was given in its task's checkout. No copy of it is made while the task is open, and no
    cleanup publishes it when the task is closed or its bot moves. The checkout stays and the hub hears why."""
    first, second = (company.computer(name).enrol().start() for name in ("holding", "apart"))
    closes, moves = held_places(company, first)
    closes.until_told("backup_error", "secret")
    moves.until_told("backup_error", "secret")
    closed_and_moved(company, first, second, closes, moves, "secret")


@case
def commit_nobody_looked_at_stays_here(company):
    """The runner is killed after the turn's commit and before anybody looked at it. That commit stays as well, until a
    later turn that was given the same looks through it."""
    hub = company.hub
    first, second = (company.computer(name).enrol().start() for name in ("killed", "later"))
    closes, moves = held_places(company, first, "never")
    # Without a key, and with nothing to hide.
    first.bot("harmless", origin=company.root / "harmless.git")
    origin = shared_origin(first.root)
    ask = lambda name, more, *steps: f"acme-do {name} sh={quote(in_worktree(origin, *steps), safe='')}{more}"
    task = hub.call("POST", "tasks", dict(title="Nothing to hide", owner="bot:harmless", message=ask(
        "harmless", " hold=never", "echo one > one.txt", COMMIT.format("one.txt"))))["task"]["id"]
    did = eventually(lambda: first.journal("sh", "harmless"), 120, "the turn never ran")
    assert did[0]["code"] == 0, did
    link = worktree_of(hub, task)
    head = tip(first.projects / link["path"])
    first.kill()
    if company.rust_layout:
        for folder in (*closes.folders.values(), *moves.folders.values(), first.projects / link["path"]):
            shared = folder / git_said(folder, "rev-parse", "--git-common-dir")
            assert list(shared.glob("tico-unchecked-*")), f"the killed turn left no mark in {folder}"
    slugs = (closes.slug, moves.slug, "harmless")
    stop_all(hub, *slugs)
    first.start()
    # The Rust runner may have tried its copy while the turn still ran. It then knew the secret, and goes on saying that
    # the commit holds one, which is as true.
    why = "secret" if company.rust_layout else "not checked for secrets yet"
    closes.until_told("backup_error", why)
    moves.until_told("backup_error", why)
    assert not tip(origin, saved_branch(task, link)), UNSEEN
    # The copies of a Rust runner take longer than the hub waits before it gives the work out again, and those turns hold.
    stop_all(hub, *slugs, wait=60)
    hub.call("POST", f"tasks/{task}/comments", dict(text=ask("looked", "", "ls"), to="bot:harmless"))
    eventually(lambda: first.journal("done", "looked"), 240, "the comment woke nobody")
    # Held back once, it is tried again at the first pass that comes a whole interval after the last try.
    copied(origin, task, link, head, 720)
    stop_all(hub, *slugs, wait=60)
    closed_and_moved(company, first, second, closes, moves, why)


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
    """The runner is 40 ms there and back from the hub. The hub has a stopped turn's result as soon as its command is over,
    and the person who pressed Stop sees it with the first changes that follow. The hub shows the press itself at once and
    gathers what follows for a quarter of a second, so a result that comes later than that is shown another quarter later."""
    hub, computer = company.hub, company.computer("prompt")
    line = Line(hub.port, .02)
    computer.url = line.url
    computer.enrol().start()
    bot = computer.bot("prompt")
    first = bot.do("prompt")
    one_answer(hub, first, "prompt")
    viewer, waits = Viewer(hub, first["conversation_id"]), dict(stopped=[], finished=[])
    known, pressed = dict(stopped=[], finished=[]), []
    functional = getattr(company, "functional_only", False)
    try:
        for number in range(5):
            for how in waits:
                name = f"{how}{number}"
                message = bot.do(name, stream=3, command=name)
                eventually(lambda: computer.journal("hold", name), 60, "the command never began")
                run = attempts(hub, message)[0]
                time.sleep(1)
                if not functional:
                    asked = time.time()
                if how == "stopped":
                    hub.call("POST", "bots/prompt/stop", dict(run_id=run["id"]))
                else:
                    computer.release(name)
                shown = eventually(lambda: viewer.ended(run, OPEN), 60, f"{name} was never shown as over")
                end = computer.journal("stopped" if how == "stopped" else "done", name)
                assert len(end) == 1, (name, len(end))
                [run] = answered(hub, message)
                if not functional:
                    over = end[0]["at"]
                    waits[how].append(round((shown - over) * 1000))
                    known[how].append(round((datetime.fromisoformat(run["finished_at"]).timestamp() - over) * 1000))
                    if how == "stopped":
                        pressed.append(round((shown - asked) * 1000))
                in_order(hub, run)
                assert (run["state"] in GOOD) == (how == "finished"), run
    finally:
        viewer.close()
        line.close()
        if not functional:
            print("  ms from the model's end until the hub has the result:", known)
            print("  ms from the model's end until the person sees the turn as over:", waits)
            print("  ms from pressing Stop until the person sees the turn as over:", pressed)
    if not functional:
        assert sorted(known["stopped"])[2] < 150 and sorted(pressed)[2] < 400, (known, pressed)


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


def move(hub, slug, target):
    """Ask the hub to give this bot to another computer, as a person does in the app."""
    generation = hub.rows("SELECT a.generation FROM assignments a JOIN bots b ON b.id=a.bot WHERE b.slug=?", slug)[0]["generation"]
    return hub.call("POST", f"bots/{slug}/assignment", dict(runner_id=target.id, expected_generation=generation))


def reported(hub, computer, bot_id):
    """What the computer's latest heartbeat said about one bot."""
    found = hub.rows("SELECT readiness FROM runner_states WHERE runner_id=?", computer.id)
    return ((json.loads(found[0]["readiness"] or "{}") if found else {}).get("bots") or {}).get(bot_id) or {}


@case
def history_that_exists_only_here(company):
    """The hub does not strand a bot whose history is on one computer and nowhere else."""
    hub = company.hub
    here, there = company.computer("here").enrol().start(), company.computer("there").enrol().start()
    bot = here.bot("alone")
    known = one_answer(hub, bot.do("local"), "local")["bot_id"]
    folder = here.projects / "bot-alone"
    head = lambda: subprocess.run(["git", "rev-parse", "HEAD"], cwd=folder, capture_output=True, text=True).stdout.strip()
    # A turn may begin with the runner's own commit of the instruction file, so an earlier heartbeat names an older commit.
    current = lambda row: row.get("repository_revision") == head()
    row = eventually(lambda: (lambda row: row if "published" in row and current(row) else None)(reported(hub, here, known)), 90,
                     lambda: "no word on the current commit " + head() + json.dumps(reported(hub, here, known)))
    print("  before", {key: row.get(key) for key in ("repository_present", "repository_revision", "published")})
    assert row["repository_present"] is True and row["published"] is False, row
    try:
        move(hub, "alone", there)
        raise AssertionError("the hub moved a bot away from its only history")
    except Refused as error:
        assert error.status == 409 and "repository_unpublished" in str(error), error
    # The bot commits and publishes in a turn of its own. Nobody tells the runner.
    origin = company.root / "alone.git"
    git("init", "-q", "--bare", "-b", "main", str(origin), cwd=company.root)
    steps = ("echo more >> AGENTS.md && git -c user.name=Ana -c user.email=ana@acme.example commit -qam More && "
             f"git remote add origin {origin} && git push -q -u origin main")
    one_answer(hub, bot.do("publish", sh=steps), "publish", "done publish sh=0")
    began = time.monotonic()
    row = eventually(lambda: (lambda row: row if row.get("published") and current(row) else None)(reported(hub, here, known)), 120,
                     lambda: "still not published " + json.dumps(reported(hub, here, known)))
    print("  published after %.1f s" % (time.monotonic() - began))
    move(hub, "alone", there)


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
    for number in range(4):
        name = f"move{number}"
        message = bot.do(name, stream=5)
        target = right if number % 2 == 0 else left
        busy = False
        try:
            move(hub, "moves", target)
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
            move(hub, "moves", target)
    # The bot is on the left now. Moved while nothing runs, its next turn is on the right and nowhere else.
    move(hub, "moves", right)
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
    # A clone that failed is tried again after two minutes, by both runners. The work must not wait beyond that.
    eventually((computer.projects / "bot-fresh/AGENTS.md").exists, 200, "the repository was never cloned")
    functional = getattr(company, "functional_only", False)
    if not functional:
        began = time.monotonic()
    one_answer(hub, message, "fresh", "done fresh sh=0", seconds=420)
    if not functional:
        took = time.monotonic() - began
        print(f"  {took:5.1f} s from the clone to the answer")
        assert company.reference or took < 20, f"the turn came {took:.1f} s after the clone"
    assert computer.journal("start", "fresh")[0]["cwd"] == str(computer.projects / "bot-fresh")
    assert "You help Acme" in computer.journal("sh", "fresh")[0]["out"]
    assert sorted(path.name for path in computer.projects.iterdir()) == ["bot-fresh"]


@case
def built_in_bot_from_its_template(company):
    """A bot of Tico's own that has no repository anywhere is set up from its template and answers. After a start of the
    runner its files are those of the template again."""
    hub, computer = company.hub, company.computer("built-in").enrol().start()
    hub.call("POST", "bots", dict(slug="library", display_name="Library", status="active", harness="codex",
                                  runner_id=computer.id, template="librarian"))
    bot, folder = Bot(hub, "library", computer), computer.projects / "bot-library"
    began = time.monotonic()
    one_answer(hub, bot.do("first", sh="git log --format=%s"), "first", "done first sh=0", seconds=300)
    print(f"  {time.monotonic() - began:5.1f} s until its first answer")
    assert computer.journal("start", "first")[0]["cwd"] == str(folder)
    said = computer.journal("sh", "first")[0]["out"]
    row = hub.rows("SELECT id FROM bots WHERE slug='library'")[0]["id"]
    assert f"Set up {row} from the librarian template" in said, said
    name = "playbooks/answer-a-question.md"
    page, stamp = folder / name, folder / ".tico-template.json"
    now = page.read_text()
    # As a runner of an older release would have left it.
    assert computer.stop() == 0
    older = "An older way to answer.\n"
    page.write_text(older)
    given = json.loads(stamp.read_text())
    given["files"][name] = hashlib.sha256(older.encode()).hexdigest()
    stamp.write_text(json.dumps(given))
    git("commit", "-q", "-a", "-m", "An older release", cwd=folder)
    computer.start()
    one_answer(hub, bot.do("second", sh="git log --format=%s; git status --porcelain"), "second", "done second sh=0", seconds=120)
    said = computer.journal("sh", "second")[0]["out"]
    assert page.read_text() == now and "Refresh 1 file from the librarian template" in said, said
    # Once for each start.
    made = tip(folder)
    one_answer(hub, bot.do("third"), "third")
    assert tip(folder) == made, git_log(folder)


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
    functional = getattr(company, "functional_only", False)
    for number in range(8):
        if number == 2:
            # The runner has committed and pushed Tico's section of AGENTS.md by now.
            git("pull", "-q", "origin", "main", cwd=elsewhere)
            push(elsewhere, "knowledge/new.md", "forty two\n")
        if not functional:
            said = time.time()
        run = one_answer(hub, bot.do(f"slow{number}", sh="cat knowledge/new.md || true"), f"slow{number}",
                         f"done slow{number} sh=0", seconds=120)
        if not functional:
            began = computer.journal("start", f"slow{number}")[0]["at"]
            waits.append((round(began - datetime.fromisoformat(run["created_at"]).timestamp(), 3), round(began - said, 3)))
        time.sleep(3)
    if not functional:
        print("  seconds to the provider's start, from the claim and from the message:", waits)
        claim, message = (sorted(column[1:])[len(column) // 2 - 1] for column in zip(*waits))
        print(f"  median after the first {claim:.3f} from the claim and {message:.3f} from the message, "
              f"fetches {len(fetches.read_text().splitlines())}")
    assert "forty two" in computer.journal("sh", "slow3")[0]["out"]


class ToolHost(BaseHTTPRequestHandler):
    """A tool server that answers, and an address that has none."""

    def log_message(self, *args):
        pass

    def do_POST(self):
        size = int(self.headers.get("Content-Length") or 0)
        self.server.asked.append((self.command, self.path, dict(self.headers), self.rfile.read(size).decode()))
        self.send_response(200 if self.path == "/open" else 404)
        self.send_header("Content-Length", "0")
        self.end_headers()

    do_GET = do_POST


@case
def what_bot_yaml_declares(company):
    """The page of a bot shows the tools and the mail that its bot.yaml asks for and what is wrong with them, and its turns
    get the tool servers it names. A declaration that is not what the hub has is said to be so."""
    hub, computer = company.hub, company.computer("declares").enrol().start()
    bot = computer.bot("declares")
    key = hub.call("POST", "credentials", dict(name="Key of declares", kind="api_key", env="ACME_KEY", secret="acme-secret-word"))["id"]
    hub.call("POST", f"credentials/{key}/grants", dict(subject="bot:declares"))
    host = ThreadingHTTPServer(("127.0.0.1", 0), ToolHost)
    host.asked = []
    threading.Thread(target=host.serve_forever, daemon=True).start()
    here = f"http://127.0.0.1:{host.server_address[1]}"
    declared = f"""name: declares
runtime: codex
outbound_send: yes
forward_to: [ana@acme.example]
tools:
  - service: Open
    can: [read]
    mcp: {{url: "{here}/open"}}
  - service: Keyed
    env: ACME_KEY
    mcp:
      url: https://mcp.acme.example/mcp
      headers: {{Authorization: "Bearer ${{ACME_KEY}}"}}
  - service: Stream
    mcp: {{url: "{here}/gone", transport: sse}}
  - service: Lost
    env: LOST_KEY
"""
    path = computer.projects / "bot-declares/bot.yaml"
    path.write_text(declared)
    known = hub.rows("SELECT id FROM bots WHERE slug='declares'")[0]["id"]

    def shown(test, why):
        return eventually(lambda: (row := reported(hub, computer, known)) and test(row) and row, 200,
                          lambda: why + " " + json.dumps(reported(hub, computer, known)))

    def tools(row):
        return {tool["service"]: tool for tool in row.get("tools") or []}

    try:
        row = shown(lambda row: "unchecked" not in [tools(row).get(name, {}).get("mcp", {}).get("status", "unchecked") for name in ("Open", "Stream")]
                    and tools(row)["Keyed"].get("held"), "the hub was not told of the tools")
        found = tools(row)
        print("  tools", json.dumps(found))
        assert {name: tool["credential"] for name, tool in found.items()} == {
            "Open": "not-declared", "Keyed": "present", "Stream": "not-declared", "Lost": "missing"}, found
        assert [found[name]["mcp"]["status"] for name in ("Open", "Keyed", "Stream")] == ["reachable", "unchecked", "unreachable"], found
        assert row["mail_request"] == dict(outbound_send=True, forward_to=["ana@acme.example"]), row
        assert any(said.startswith("stream: its MCP server is not passed to the bot's runs.") for said in row["warnings"]), row
        assert row["configuration_valid"] and row["ready"], row
        assert not any("Authorization" in headers for _, _, headers, _ in host.asked), host.asked

        run = one_answer(hub, bot.do("declares"), "declares")
        servers = set(computer.journal("start", "declares")[0]["servers"])
        assert servers - {"tico"} == {"open", "keyed"}, servers
        told = json.dumps([event["payload"] for event in events(hub, run) if event["kind"] == "diagnostic"])
        assert "stream: MCP server not passed." in told, told
        assert "acme-secret-word" not in json.dumps([row, events(hub, run)]) + computer.log.read_text(), "a key left the computer"

        # The hub chooses the AI of this bot, so another runtime in the file would not count.
        for wrong in (declared.replace("name: declares", "name: another"), "tools: [unfinished"):
            path.write_text(wrong)
            row = shown(lambda row: not row["configuration_valid"], "a wrong declaration was not told of")
            assert "Configuration differs from server" in row["problems"] and not row["ready"], row
            path.write_text(declared)
            shown(lambda row: row["ready"], "the bot did not come back")
    finally:
        host.shutdown()
        host.server_close()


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


def aged(folder, days=2):
    """This worktree as if nothing had touched it for some days."""
    kept = Path((folder / ".git").read_text().strip().removeprefix("gitdir: "))
    when = time.time() - days * 86400
    for path in folder.iterdir():
        os.utime(path, (when, when), follow_symlinks=False)
    # The Rust runner's `git stash create` takes a file with a new time for a changed one, and its folder then stays.
    git("update-index", "-q", "--refresh", cwd=folder)
    for path in (kept / "index", kept / "logs/HEAD", folder):
        os.utime(path, (when, when), follow_symlinks=False)


@case
def old_session_folders(company):
    """A bot's worktree of a finished task goes when no turn's end takes it, as after a stop. One with work that is
    nowhere else stays, and so does one that a turn uses. The hub is told how many there are and how large."""
    hub, computer = company.hub, company.computer("folders").enrol().start()
    other = company.computer("elsewhere").enrol().start()
    computer.bot("folders", origin=company.root / "folders.git")
    computer.bot("leaver", origin=company.root / "leaver.git")
    computer.bot("crowd", origin=company.root / "crowd.git")
    git("clone", "-q", str(company.root / "leaver.git"), str(other.projects / "bot-leaver"), cwd=other.projects)

    def task(slug, name, step="true", **more):
        steps = " ".join(f"{key}={quote(value, safe='')}" for key, value in dict(sh=step, **more).items())
        made = hub.call("POST", "tasks", dict(title=f"Task {name}", owner="bot:" + slug, message=f"acme-do {name} {steps}"))
        return made["task"]["id"]

    def folder_of(name):
        folder = Path(eventually(lambda: computer.journal("start", name), 120, f"task {name} never began")[0]["cwd"])
        assert folder.parent.parent == computer.projects / "sessions", folder
        return folder

    def over(task):
        eventually(lambda: hub.rows("SELECT 1 FROM attempts WHERE task_id=? AND finished_at IS NOT NULL", task), 120, "a task never ended")

    def close(task):
        hub.call("POST", f"tasks/{task}/move", dict(to="closed", why="The anvil is sold"))

    made = {name: task("folders", name, step) for name, step in (
        ("sold", "true"), ("drafted", "echo draft > draft.txt"), ("open", "true"))}
    made["left"] = task("leaver", "left")
    for name in made.values():
        over(name)
    time.sleep(3)  # what follows a turn: its push and its look at the folder
    # This turn pushes by itself, so it comes after the others. The Rust runner gives up on a push that meets another
    # one, and the worktree then stays. For this runner tests/bot_folder.py lets two meet.
    made["built"] = task("folders", "built", "echo node_modules > .gitignore && git add .gitignore && " + COMMIT.format(".gitignore")
                         + " && git push -q && mkdir node_modules && echo x > node_modules/a.js")
    over(made["built"])
    time.sleep(3)
    folders = {name: folder_of(name) for name in made}
    assert computer.stop() == 0
    assert all(folder.is_dir() for folder in folders.values()), folders
    for name in ("sold", "drafted", "built"):
        close(made[name])
    move(hub, "leaver", other)
    aged(folders["left"])
    # More worktrees than a bot may keep. The one that was not used for longest holds a commit that is nowhere else.
    known = hub.rows("SELECT id FROM bots WHERE slug='crowd'")[0]["id"]
    main, crowd = computer.projects / "bot-crowd", computer.projects / f"sessions/bot-{known}"
    for number in range(31):
        git("worktree", "add", "-q", "-b", f"tico-session/crowd-{number}", str(crowd / f"crowd-{number}"), "origin/main", cwd=main)
        if number == 0:
            (crowd / "crowd-0/one.txt").write_text("one\n")
            git("add", "-A", cwd=crowd / "crowd-0")
            git("commit", "-q", "-m", "Only here", cwd=crowd / "crowd-0")
        aged(crowd / f"crowd-{number}", 60 - number)
    commit = tip(crowd / "crowd-0")

    computer.start()

    def gone(name):
        return not (folders.get(name) or crowd / name).exists()
    for name in ("sold", "built", "left", "crowd-0"):
        eventually(lambda: gone(name), 240, lambda: f"the worktree {name} stays though nobody needs it: {crowd.parent}: "
                   + ", ".join(sorted(str(path.relative_to(crowd.parent)) for path in crowd.parent.glob("*/*"))))
    assert (folders["drafted"] / "draft.txt").read_text() == "draft\n" and folders["open"].is_dir(), folders
    assert git_said(main, "for-each-ref", "--contains", commit), "the commit of a worktree that went is lost"
    left = sorted(path.name for path in crowd.iterdir() if path.is_dir())
    assert len(left) >= 29 and "crowd-30" in left, left
    told = eventually(lambda: (json.loads(hub.rows("SELECT readiness FROM runner_states WHERE runner_id=?", computer.id)[0]["readiness"]
                                          or "{}").get("session_worktrees") or {}).get("bots"), 120, "the hub was told of no worktree")
    print("  told", json.dumps(told))
    assert told[known]["count"] >= 29 and told[known]["bytes"] > 0, told

    # Two turns are at work in their worktrees when their tasks end. The hub lets the turn of a task that is done go on,
    # and stops the turn of one that is closed. Either way the worktree stays until its turn is over.
    ended = {name: task("folders", name, hold=name) for name in ("busy", "cut")}
    for name in ended:
        folders[name] = folder_of(name)
        eventually(lambda: computer.journal("hold", name), 120, "the turn never began")
    hub.call("POST", f"tasks/{ended['busy']}/move", dict(to="done", why="The anvil is ready"))
    close(ended["cut"])
    close(made["open"])

    def attempt(name):
        return hub.rows("SELECT state, finished_at FROM attempts WHERE task_id=?", ended[name])[0]
    eventually(lambda: gone("cut"), 240, "the worktree of the turn that was stopped stays")
    assert computer.journal("stopped", "cut"), "a turn lost the folder it worked in before it had stopped"
    assert attempt("cut")["finished_at"] and attempt("cut")["state"] == "interrupted", attempt("cut")
    eventually(lambda: gone("open"), 240, "the worktree of the task that ended later stays")
    assert not attempt("busy")["finished_at"] and folders["busy"].is_dir(), "a turn lost the folder it works in"
    computer.release("busy")
    over(ended["busy"])
    assert attempt("busy")["state"] in GOOD, attempt("busy")
    eventually(lambda: gone("busy"), 240, "the worktree of the turn that is over stays")
    assert (folders["drafted"] / "draft.txt").exists()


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

    functional = getattr(company, "functional_only", False)

    def sign_in(limit):
        before = len(began())
        if not functional:
            asked = time.time()
        path = f"computers/{computer.id}/logins"
        login = hub.call("POST", path, dict(runtime="codex"))["id"]
        eventually(lambda: len(began()) > before, 60, lambda: "never began: " + json.dumps(hub.call("GET", f"{path}/{login}")))
        if not functional:
            took = began()[before] - asked
        eventually(lambda: hub.call("GET", f"{path}/{login}")["state"] == "failed", 60, "the sign-in never ended")
        if not functional:
            print("  the sign-in began after %.2f s" % took)
            assert company.reference or took < limit, took

    def bring_in(limit):
        if not functional:
            asked = time.time()
        made = hub.call("POST", "credential-imports", dict(bot="asks", env="ANVIL_KEY", name="Anvils"))["id"]
        # The hub writes the hint for an import but wakes no stream for it: its five-second look finds the hint, or the
        # next write that does wake this computer's stream takes it along. A sign-in is such a write, so what is
        # measured here is the runner and not where in those five seconds the import fell.
        path = f"computers/{computer.id}/logins"
        login = hub.call("POST", path, dict(runtime="codex"))["id"]
        done = eventually(lambda: (row := hub.call("GET", "credential-imports/" + made))["state"] != "requested" and row, 60,
                          "the import never ended")
        assert done["state"] == "done", done
        if not functional:
            took = time.time() - asked
            print("  the import took %.2f s" % took, done["state"], done["message"])
            assert company.reference or took < limit, (done, took)
        eventually(lambda: hub.call("GET", f"{path}/{login}")["state"] == "failed", 60, "the sign-in never ended")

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


# Looks at what is on order, and says each thing once. What it has said is in its state folder.
STOCK = r'''import json, os, pathlib, sys, time
state, home = pathlib.Path(os.environ["TICO_WATCHER_STATE"]), pathlib.Path(os.environ["HOME"])
seen = (state / "seen").read_text().split() if (state / "seen").exists() else []
wanted = (home / "stock.txt").read_text().split()
with (home / "stock.log").open("a") as log:
    log.write(json.dumps(dict(argv=sys.argv[1:], seen=seen, names=sorted(os.environ), cwd=os.getcwd(), at=time.time())) + "\n")
print("used", os.environ["ACME_KEY"])
for item in wanted:
    if item not in seen:
        print("tico-event " + json.dumps(dict(op="task", key=item, title="Order " + item, body="with " + os.environ["ACME_KEY"])))
sys.stdout.flush()
(state / "seen").write_text("\n".join(wanted))
while (home / "hold").exists():
    time.sleep(.1)
'''
WATCHERS = """display_name: Stock
watchers:
  - {name: stock, run: "software/stock.py low 'two words'", every: 1m, timeout: 2m}
"""


class Stock:
    """A bot whose repository declares one watcher, with a key of the company."""

    def __init__(self, company, label):
        self.hub, self.computer = company.hub, company.computer(label).enrol().start()
        self.home, self.folder = self.computer.home, self.computer.projects / f"bot-{label}"
        self.seen = self.folder / ".state/stock/seen"
        self.computer.bot(label)
        key = self.hub.call("POST", "credentials", dict(name=f"Key of {label}", kind="api_key", env="ACME_KEY", secret=KEY))
        self.hub.call("POST", f"credentials/{key['id']}/grants", dict(subject="bot:" + label))
        (self.folder / "software").mkdir()
        (self.folder / "software/stock.py").write_text(STOCK)

    def want(self, *items):
        (self.home / "stock.txt").write_text("\n".join(items))

    def runs(self):
        path = self.home / "stock.log"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def tasks(self, item):
        return self.hub.rows("SELECT * FROM tasks WHERE title=?", "Order " + item)

    def opened(self, item, seconds=150, why=None):
        eventually(lambda: self.tasks(item), seconds, why or (lambda: f"no task for {item}: {self.runs()[-2:]} " +
                                                             self.computer.log.read_text()[-1500:]))

    def held_with(self, *items):
        """A run that has said and written everything, and does not end."""
        (self.home / "hold").touch()
        self.want(*items)
        eventually(lambda: self.seen.exists() and self.seen.read_text().split() == list(items), 100, "the watcher never ran")

    def let_go(self):
        (self.home / "hold").unlink()


@case
def watcher_tells_the_hub(company):
    """A program of a bot runs on its schedule without a model and opens one task for each thing it finds, also when the
    hub was away while it said so."""
    stock = Stock(company, "stock")
    hub, computer = stock.hub, stock.computer
    stock.want("anvils")
    (stock.folder / "bot.yaml").write_text(WATCHERS)
    stock.opened("anvils")
    run = stock.runs()[0]
    assert run["argv"] == ["low", "two words"] and run["cwd"] == str(stock.folder.resolve()) and run["seen"] == [], run
    names = set(run["names"])
    assert {"TICO_WATCHER", "HUB_BOT", "HUB_API_URL", "HUB_WORKSPACE"} <= names and "HUB_TOKEN" not in names, names
    row = hub.rows("SELECT * FROM watcher_runs WHERE name='stock' AND runner_id=?", computer.id)[0]
    assert (row["exit_code"], row["timed_out"], row["every"], row["events"]) == (0, 0, 60, 1) and "used " in row["output"], row

    stock.held_with("anvils", "ropes")
    hub.kill()
    stock.let_go()
    eventually(lambda: "did not take its report" in computer.log.read_text(), 60, "nobody was told of the lost report")
    assert stock.seen.read_text().split() == ["anvils"], stock.seen.read_text()
    hub.start()
    stock.opened("ropes")

    # A person hears of a mistake, and nothing of that bot runs.
    (stock.folder / "bot.yaml").write_text(WATCHERS.replace("1m", "5s"))
    eventually(lambda: "watchers ignored: watcher stock: every is between 1m and 24h" in computer.log.read_text(), 60,
               "nobody was told of the mistake")
    before = len(stock.runs())
    time.sleep(70)
    runs = stock.runs()
    assert len(runs) == before, runs[before:]
    gaps = [later["at"] - sooner["at"] for sooner, later in zip(runs, runs[1:])]
    print("  between two runs", ["%.1f s" % gap for gap in gaps])
    assert min(gaps) > 55, gaps
    assert len(stock.tasks("anvils")) == len(stock.tasks("ropes")) == 1
    kept = json.dumps([stock.tasks("anvils"), stock.tasks("ropes"), hub.rows("SELECT * FROM watcher_runs")], default=str)
    assert KEY not in kept and KEY not in computer.log.read_text(), "a secret left the computer"


@case
def watcher_cut_off_by_a_crash(company):
    """The runner is killed while a watcher runs. The next run sees again what the hub never heard."""
    stock = Stock(company, "crashstock")
    stock.want("saws")
    (stock.folder / "bot.yaml").write_text(WATCHERS)
    stock.opened("saws")
    stock.held_with("saws", "nails")
    stock.computer.kill()
    stock.let_go()
    time.sleep(2)
    stock.computer.start()
    stock.opened("nails", why=FORGOTTEN)
    assert len(stock.tasks("saws")) == len(stock.tasks("nails")) == 1


@case
def named_account_is_removed(company):
    """An account beside the computer's own is taken off it from Tico: signed out, unlisted, and its folder deleted. An
    account that another tool still uses stays for that tool, a folder that Tico did not make stays, and so does an
    account whose logout did not take. The computer's own login is never removed."""
    hub, computer = company.hub, company.computer("accounts").enrol()
    (computer.root / "own-login").touch()
    del computer.env["OPENAI_API_KEY"]
    for name in ("own", "team", "shared", "stuck", "elsewhere"):
        done = computer.command("profile", "add", name)
        assert done.returncode == 0, done.stdout + done.stderr
    kept, folders = computer.settings(), computer.config.parent / "profiles"
    outside = computer.root / "elsewhere"
    (folders / "elsewhere").rename(outside)
    kept["profiles"]["elsewhere"]["dir"] = str(outside)
    kept["bot_profiles"] = dict(old="team", other="stuck")
    computer.config.write_text(json.dumps(kept))
    places = {name: Path(entry["dir"]) for name, entry in kept["profiles"].items()}
    login = json.dumps(dict(auth_mode="chatgpt", tokens=dict(refresh_token="acme-refresh", account_id="acme")))
    for place in places.values():
        (place / "codex/auth.json").write_text(login)
    (places["team"] / "codex/sessions").mkdir()
    (places["team"] / "codex/sessions/link").symlink_to(places["own"])
    claude = places["shared"] / "claude/.claude/.credentials.json"
    claude.write_text("{}")
    computer.start()

    def known():
        rows = hub.rows("SELECT profile, runtimes FROM computer_profiles WHERE runner_id=?", computer.id)
        return {row["profile"]: json.loads(row["runtimes"]) for row in rows}

    def remove(name):
        made = hub.call("POST", f"computers/{computer.id}/removals", dict(runtime="codex", profile=name))["id"]
        path = f"computers/{computer.id}/logins/{made}"
        return eventually(lambda: (row := hub.call("GET", path))["state"] in ("done", "failed", "expired") and row, 60,
                          lambda: "the removal never ended: " + json.dumps(hub.call("GET", path)))

    eventually(lambda: set(known()) == set(places), 60, lambda: f"the hub knows {known()}")
    assert known()["team"]["codex"]["signed_in"] is True, known()
    row = remove("team")
    assert row["state"] == "done" and row["message"] == "Removed team", row
    assert not places["team"].exists() and (places["own"] / "codex/auth.json").read_text() == login
    now = computer.settings()
    assert set(now["profiles"]) == set(places) - {"team"} and now["bot_profiles"] == dict(other="stuck"), now
    assert now["default_profile"] == "own" and now["runner_id"] == computer.id and now["claim_work"] is True, now
    assert computer.config.stat().st_mode & 0o777 == 0o600
    eventually(lambda: "team" not in known(), 60, "the hub still lists the removed account")
    row = remove("shared")
    assert row["state"] == "done" and "stays on this computer for" in row["message"], row
    assert claude.read_text() == "{}" and not (places["shared"] / "codex/auth.json").exists()
    # Its tool cannot delete the login, so nothing else may go either.
    (places["stuck"] / "codex").chmod(0o500)
    row = remove("stuck")
    (places["stuck"] / "codex").chmod(0o700)
    assert row["state"] == "failed" and "still signed in" in row["message"], row
    assert (places["stuck"] / "codex/auth.json").read_text() == login
    row = remove("elsewhere")
    assert row["state"] == "done" and (outside / "codex").is_dir() and not (outside / "codex/auth.json").exists(), row
    row = remove("own")
    assert row["state"] == "failed" and "own login" in row["message"], row
    assert (places["own"] / "codex/auth.json").read_text() == login
    assert set(computer.settings()["profiles"]) == {"own", "shared", "stuck"}
    one_answer(hub, computer.bot("accounts").do("after"), "after")


def handed_over(company):
    """One state folder used by one binary, then the other, then the first again. The provider goes on with
    the same session each time, whoever saved it."""
    hub, computer = company.hub, company.computer("hand-over").enrol()
    computer.migration_candidate = getattr(company, "migration_candidate", None)
    shutil.copy(HERE / "fake-claude-hub", computer.bin / "claude")
    computer.start()
    settings = hub.call("GET", "providers")
    choice = dict(enabled=settings["enabled"], runtime="", model="")
    hub.call("PUT", "providers", dict(choice, enabled=["openai", "anthropic"], expected_revision=settings["revision"]))
    computer.release("claude")
    try:
        codex, claude = computer.bot("hand"), computer.bot("hand-claude", harness="claude", model="claude-opus-5-6")
        sessions, settled = {}, None
        folder = computer.projects / "bot-hand"
        for number, runner in enumerate((company.runner, company.other, company.runner, company.other)):
            if number:
                assert computer.stop() == 0
                computer.use(runner)
                computer.start()
            name = f"turn{number}"
            run = one_answer(hub, codex.do(name), name)
            started = computer.journal("start", name)[0]
            other = answered(hub, claude.do(name))[-1]
            assert other["state"] in GOOD and "claude did " + name in other["final_text"], other
            here = dict(codex=run["thread_id"], claude=computer.journal("claude", name)[0]["session"])
            print("  ", number, "resumed", started["resumed"], here, result(other).get("session"))
            sessions = sessions or here
            assert here == sessions and started["resumed"] == bool(number), (sessions, here)
            # The first turn finds Tico's section missing and adds it. Neither binary has anything to change in the other's.
            text = (folder / "AGENTS.md").read_text()
            assert text.count("<!-- tico:standing") == 1 and "You help Acme" in text, text[:500]
            settled = settled or tip(folder)
            assert tip(folder) == settled, git_log(folder)
    finally:
        settings = hub.call("GET", "providers")
        hub.call("PUT", "providers", dict(choice, expected_revision=settings["revision"]))


def handed_over_after_a_kill(company):
    """The first binary dies in a turn, and the other one finds what it left."""
    hub, computer = company.hub, company.computer("hand-crash").enrol().start()
    computer.migration_candidate = getattr(company, "migration_candidate", None)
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


def give_key(hub, computer, key, runtime="codex"):
    """A key kept for this computer alone, as the ones that Tico's Computers page made. That page makes no more of them,
    so its rows are put together here. Replacing and removing one is the hub's own work. Returns the provider's id."""
    made = hub.call("POST", "credentials", dict(name=f"Key of {computer.label}", kind="api_key", env="ACME_KEY", secret=key))["id"]
    env, name, kind = dict(codex=("OPENAI_API_KEY", "OpenAI", "openai_key"), claude=("ANTHROPIC_API_KEY", "Anthropic", "anthropic_key"))[runtime]
    hub.change("UPDATE credentials SET env=?, source=? WHERE id=?", env, "computer:" + computer.id, made)
    sub, now = hashlib.sha256(made.encode()).hexdigest()[:32], hub.rows("SELECT created_at FROM credentials WHERE id=?", made)[0]["created_at"]
    hub.change("INSERT INTO model_subscriptions(id,name,kind,sealed,added_by,created_at,updated_at,credential_at,credential_id) "
               "VALUES(?,?,?,'','human:ana',?,?,?,?)", sub, name, kind, now, now, now, made)
    hub.change("INSERT INTO computer_subscriptions(runner_id,runtime,subscription_id,set_by,updated_at) "
               "VALUES(?,?,?,'human:ana',?)", computer.id, runtime, sub, now)
    return sub


@case
def computer_key_signs_codex_in(company):
    """The key that Tico keeps for a computer is the login of its Codex: added, replaced and removed. The computer is off
    when it changes, because a runner asks only every ten minutes. A ChatGPT login is the operator's own and stays."""
    hub, first, second = company.hub, "sk-acme-first-0123456789", "sk-acme-second-0123456789"
    computer, chat = company.computer("keyed").enrol(), company.computer("chatgpt").enrol()
    own = json.dumps(dict(auth_mode="chatgpt", tokens=dict(refresh_token="acme-refresh", account_id="acme")))
    for place in (computer, chat):
        (place.root / "own-login").touch()
        del place.env["OPENAI_API_KEY"]
        (place.home / ".codex").mkdir()
    (chat.home / ".codex/auth.json").write_text(own)
    bot = computer.bot("keyed")
    keys, others = give_key(hub, computer, first), give_key(hub, chat, first)

    def logins(place):
        return [row["key"] for row in place.journal("login")]

    def report(place):
        found = json.loads(hub.rows("SELECT readiness FROM runners_with_state WHERE id=?", place.id)[0]["readiness"] or "{}")
        return ((found.get("runtimes") or {}).get("codex") or {}).get("authenticated")

    def until(place, made, said):
        eventually(lambda: logins(place) == made and report(place) == said, 60, lambda: f"{logins(place)} {report(place)}")

    def handed(place):
        """The hub gave this computer its key."""
        return hub.rows("SELECT 1 FROM credential_uses u JOIN credentials c ON c.id=u.credential_id WHERE c.source=?", "computer:" + place.id)

    computer.start()
    until(computer, [first], "ready")
    one_answer(hub, bot.do("keyed"), "keyed")
    # The same key again is no reason for another login.
    computer.stop()
    computer.start()
    time.sleep(10)
    until(computer, [first], "ready")
    computer.stop()
    hub.call("POST", "model-subscriptions/" + keys, dict(secret=second, confirm=True))
    computer.start()
    until(computer, [first, second], "ready")
    computer.stop()
    hub.call("DELETE", f"model-subscriptions/{keys}?confirm=1")
    computer.start()
    until(computer, [first, second, ""], "missing")
    # It is cleared once. The operator may sign in again by hand.
    computer.stop()
    (computer.home / ".codex/auth.json").write_text(json.dumps(dict(auth_mode="apikey", OPENAI_API_KEY="sk-acme-by-hand")))
    computer.start()
    eventually(lambda: report(computer) == "ready", 60, "the login made by hand was not seen")
    time.sleep(5)
    assert logins(computer) == [first, second, ""], logins(computer)
    computer.stop()
    chat.start()
    # The Rust runner does not even ask for the key while such a login is there.
    eventually(lambda: (company.rust_layout or handed(chat)) and report(chat) == "ready", 60,
               "the computer did not report its existing login")
    time.sleep(5)
    chat.stop()
    if company.rust_layout:
        assert not handed(chat), "the runner requested a key despite the existing ChatGPT login"
    hub.call("DELETE", f"model-subscriptions/{others}?confirm=1")
    chat.start()
    time.sleep(15)
    assert report(chat) == "ready"
    chat.stop()
    assert logins(chat) == [] and (chat.home / ".codex/auth.json").read_text() == own
    # A key is in no log.
    for place in (computer, chat):
        assert not any(key in place.log.read_text(errors="replace") for key in (first, second))


@case
def operator_key_signs_codex_in(company):
    """A key that a person put on the computer is the login of its Codex where it has none, once an agent there needs it.
    It never replaces a ChatGPT login, and a sign-out in Tico ends its use."""
    hub, typed, inherited = company.hub, "sk-acme-typed-0123456789", "sk-acme-inherited-0123456789"
    computer, chat = company.computer("typed").enrol(), company.computer("typed-chat").enrol()
    own = json.dumps(dict(auth_mode="chatgpt", tokens=dict(refresh_token="acme-refresh", account_id="acme")))
    for place in (computer, chat):
        (place.root / "own-login").touch()
        (place.home / ".codex").mkdir()
        place.env["OPENAI_API_KEY"] = inherited
    (chat.home / ".codex/auth.json").write_text(own)
    secrets = computer.projects / "secrets"
    secrets.mkdir(exist_ok=True)
    (secrets / "_shared.env").write_text(f"OPENAI_API_KEY={typed}\n")
    bot, _ = computer.bot("typed"), chat.bot("typed-chat")

    def logins(place):
        return [row["key"] for row in place.journal("login")]

    computer.start()
    until_ready(hub, computer, "codex")
    # The file goes before the environment.
    assert logins(computer) == [typed], logins(computer)
    one_answer(hub, bot.do("typed"), "typed")
    chat.start()
    until_ready(hub, chat, "codex")
    chat.stop()
    assert logins(chat) == [] and (chat.home / ".codex/auth.json").read_text() == own
    # Signed out in Tico while the computer was off: no key here signs it in again, the environment's neither.
    computer.stop()
    hub.change("INSERT INTO model_login_cleared(runner_id,runtime,profile,cleared_at,cleared_by,clear_key) "
               "VALUES(?,'codex','',strftime('%Y-%m-%dT%H:%M:%SZ','now'),'human:ana',1)", computer.id)
    if company.rust_layout:
        # Rust tests persistence after a local sign-out. The hub cannot
        # schedule a logout while offline. Blood also reads the clear flag.
        (secrets / "_signed_out.json").write_text('["codex"]')
        (computer.home / ".codex/auth.json").unlink()
    computer.start()
    until_ready(hub, computer, "codex", "missing")
    computer.stop()
    assert typed not in logins(computer)[1:] and inherited not in logins(computer), logins(computer)
    kept = json.dumps(hub.rows("SELECT readiness FROM runner_states")) + json.dumps(hub.rows("SELECT payload FROM attempt_events"))
    for place in (computer, chat):
        assert not any(key in kept or key in place.log.read_text(errors="replace") for key in (typed, inherited))


@contextlib.contextmanager
def claude_allowed(company):
    """The company lets its agents use Claude beside Codex, for as long as a case runs."""
    hub = company.hub
    before = hub.call("GET", "providers")
    choice = dict(enabled=before["enabled"], runtime="", model="")
    hub.call("PUT", "providers", dict(choice, enabled=["openai", "anthropic"], expected_revision=before["revision"]))
    try:
        yield
    finally:
        hub.call("PUT", "providers", dict(choice, expected_revision=hub.call("GET", "providers")["revision"]))


def readiness_of(hub, computer):
    return json.loads(hub.rows("SELECT readiness FROM runners_with_state WHERE id=?", computer.id)[0]["readiness"] or "{}")


def told_of(hub, computer, runtime):
    """What the computer last said about its own login for this provider."""
    return (readiness_of(hub, computer).get("runtimes") or {}).get(runtime) or {}


def until_ready(hub, computer, runtime, word="ready"):
    return eventually(lambda: (row := told_of(hub, computer, runtime)).get("authenticated") == word and row, 60,
                      lambda: f"{runtime} is not {word}: {told_of(hub, computer, runtime)}")


@case
def company_fallback_for_a_spent_login(company):
    """An agent that names no fallback goes on with the company's next provider when its login runs out. The hub saves
    that limit, so a runner that starts again sends nothing to the spent login."""
    hub, computer = company.hub, company.computer("reserve").enrol()
    shutil.copy(HERE / "fake-claude-hub", computer.bin / "claude")
    computer.release("claude")
    with claude_allowed(company):
        computer.start()
        bot = computer.bot("reserve")
        until_ready(hub, computer, "claude")

        def went(name, **steps):
            message = bot.do(name, **steps)
            run = answered(hub, message, 150)[-1]
            assert run["state"] in GOOD and result(run)["fallback"] == "claude" and f"claude did {name}" in run["final_text"], run
            in_order(hub, run)
        went("spent", limit=5400)
        assert computer.journal("failed", "spent"), "the first provider never ran out"
        assert hub.rows("SELECT 1 FROM holds WHERE kind='usage_limit' AND released_at IS NULL AND holdable_id LIKE ?", computer.id + "|%")
        def checked():
            return (told_of(hub, computer, "claude").get("account") or {}).get("checked_at") or ""
        before = eventually(checked, 60, "the hub never heard when Claude's login was checked")
        computer.stop()
        # The time of a check is told in whole seconds, and a restart takes less.
        eventually(lambda: time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime()) > before[:19], 5, "the clock stands still")
        computer.start()
        # A runner knows where a turn can go on once it has checked its logins.
        eventually(lambda: checked() > before, 60, "the logins were not checked again")
        went("held")
        assert not computer.journal("start", "held"), "a turn was sent to the login that is out of quota"


@case
def computer_key_signs_claude_in(company):
    """A key that Tico keeps for a computer, or that a person put on it, is the login of its Claude where it has no other.
    Only Claude's own turns get it, and only its name is told."""
    hub, first, typed = company.hub, "sk-ant-api03-acme-first-0123456789", "sk-ant-api03-acme-typed-0123456789"
    computer = company.computer("claude-key").enrol()
    shutil.copy(HERE / "fake-claude-hub", computer.bin / "claude")
    (computer.root / "claude-out").touch()
    computer.release("claude")
    with claude_allowed(company):
        bot, other = computer.bot("claude-key", **CLAUDE), computer.bot("no-key")
        given = give_key(hub, computer, first, "claude")

        def login_of(name):
            run = answered(hub, bot.do(name))[-1]
            assert run["state"] in GOOD and f"claude did {name}" in run["final_text"], run
            return computer.journal("claude", name)[-1]["login"]

        computer.start()
        row = until_ready(hub, computer, "claude")
        assert row["detail"] == "Signed in with ANTHROPIC_API_KEY", row
        assert login_of("own") == dict(ANTHROPIC_API_KEY=first)
        message = other.do("codex", env="ANTHROPIC_API_KEY")
        one_answer(hub, message, "codex", "done codex ANTHROPIC_API_KEY=missing")
        computer.stop()
        hub.call("DELETE", f"model-subscriptions/{given}?confirm=1")
        computer.start()
        until_ready(hub, computer, "claude", "missing")
        computer.stop()
        # A person can sign in again by hand, once Tico no longer holds this computer signed out.
        hub.change("DELETE FROM model_login_cleared WHERE runner_id=?", computer.id)
        secrets = computer.projects / "secrets"
        (secrets / "_signed_out.json").unlink(missing_ok=True)
        (secrets / "_shared.env").write_text(f"ANTHROPIC_API_KEY={typed}\n")
        computer.start()
        until_ready(hub, computer, "claude")
        assert login_of("typed") == dict(ANTHROPIC_API_KEY=typed)
        # Claude's own login goes before a key that a person put here.
        computer.stop()
        (computer.root / "claude-out").unlink()
        computer.start()
        eventually(lambda: not told_of(hub, computer, "claude").get("key"), 60, lambda: str(told_of(hub, computer, "claude")))
        assert login_of("login") == {}
        computer.stop()
    log = computer.log.read_text(errors="replace")
    kept = json.dumps(hub.rows("SELECT readiness FROM runner_states")) + json.dumps(hub.rows("SELECT payload FROM attempt_events"))
    assert not any(key in log or key in kept for key in (first, typed))


def turn_ai(hub, computer, harness, on):
    """The owner's switch for one AI command on this computer."""
    eventually(lambda: harness in (readiness_of(hub, computer).get("harnesses") or {}), 60, "the computer names no AI commands")
    hub.call("POST", f"computers/{computer.id}/harness-choices", dict(harness=harness, enabled=on))
    eventually(lambda: readiness_of(hub, computer)["harnesses"][harness].get("wanted") is on, 120,
               lambda: f"{harness} is not turned {'on' if on else 'off'}: {readiness_of(hub, computer)['harnesses'][harness]}")


@case
def an_ai_turned_off_takes_no_company_turn(company):
    """The owner turned Claude off on this computer. A person's own copy of it still answers and is signed in, and yet no
    turn goes there when Codex runs out."""
    hub, computer = company.hub, company.computer("switched-off").enrol()
    shutil.copy(HERE / "fake-claude-hub", computer.bin / "claude")
    computer.release("claude")
    with claude_allowed(company):
        bot = computer.bot("switched-off")
        computer.start()
        until_ready(hub, computer, "claude")
        # On first, so that the report shows when the runner heard of "off".
        turn_ai(hub, computer, "claude-code", True)
        turn_ai(hub, computer, "claude-code", False)
        until_ready(hub, computer, "claude")
        run = ended(hub, bot.do("stays", limit=1200), 150)
        assert run["state"] == "failed" and result(run)["limited"] is True and not result(run).get("fallback"), run
        assert not computer.journal("claude"), "a turn went to a provider that is turned off"
        computer.stop()


@case
def an_ai_turned_off_is_not_signed_in_with_a_key(company):
    """Tico keeps a key for a provider that its owner turned off on this computer. It is used once that is on again."""
    if company.reference:
        print("  the Rust runner signs in whatever command it finds")
        return
    hub, key = company.hub, dict(claude="sk-ant-api03-acme-unused-0123456789", codex="sk-acme-unused-0123456789")
    computer = company.computer("unused").enrol()
    shutil.copy(HERE / "fake-claude-hub", computer.bin / "claude")
    for name in ("claude-out", "own-login"):
        (computer.root / name).touch()
    del computer.env["OPENAI_API_KEY"]
    (computer.home / ".codex").mkdir()
    kept = computer.projects / "secrets/_computer_model.env"
    with claude_allowed(company):
        computer.start()
        for harness in ("claude-code", "codex"):
            turn_ai(hub, computer, harness, True)
            turn_ai(hub, computer, harness, False)
        computer.stop()
        for runtime in key:
            give_key(hub, computer, key[runtime], runtime)
        # The runner starts without knowing what is off, and the hub has the keys ready.
        computer.start()
        eventually(lambda: len(hub.rows("SELECT DISTINCT c.id FROM credential_uses u JOIN credentials c ON c.id=u.credential_id "
                                        "WHERE c.source=?", "computer:" + computer.id)) == 2, 60, "the runner never asked for its keys")
        for runtime in key:
            until_ready(hub, computer, runtime, "missing")
        assert not kept.exists() and not computer.journal("login")
        began = time.time()
        for harness in ("claude-code", "codex"):
            turn_ai(hub, computer, harness, True)
        for runtime in key:
            until_ready(hub, computer, runtime)
        assert key["claude"] in kept.read_text() and kept.stat().st_mtime >= began - 1
        logins = computer.journal("login")
        assert [row["key"] for row in logins] == [key["codex"]] and logins[0]["at"] >= began, logins
        computer.stop()


@case
def accounts_have_names_and_an_ended_login_shows(company):
    """The Computers page names the account behind each login. A ChatGPT login that can no longer be renewed still looks
    signed in to `codex login status`, and is told as missing."""
    hub, computer = company.hub, company.computer("named").enrol()
    shutil.copy(HERE / "fake-claude-hub", computer.bin / "claude")
    (computer.root / "own-login").touch()
    del computer.env["OPENAI_API_KEY"]
    (computer.home / ".codex").mkdir()
    login = json.dumps(dict(auth_mode="chatgpt", tokens=dict(refresh_token="acme-refresh", account_id="acme")))
    (computer.home / ".codex/auth.json").write_text(login)
    with claude_allowed(company):
        computer.bot("named")
        computer.bot("named-too", **CLAUDE)
        computer.start()
        def account(runtime):
            return told_of(hub, computer, runtime).get("account") or {}
        eventually(lambda: account("codex").get("email") == "codex@acme.example" and account("claude").get("email") == "claude@acme.example",
                   90, lambda: f"no names: {account('codex')} {account('claude')}")
        assert account("codex")["plan"].lower() == "pro" and account("claude")["plan"].lower() == "max", (account("codex"), account("claude"))
        assert told_of(hub, computer, "codex")["authenticated"] == "ready"
        computer.stop()
        (computer.root / "login-ended").touch()
        computer.start()
        until_ready(hub, computer, "codex", "missing")
        computer.stop()
    assert (computer.home / ".codex/auth.json").read_text() == login


@case
def usage_is_read_when_asked(company):
    """The refresh button beside a login or a Claude plan. The plan's token is used for that one read and stays nowhere."""
    hub, computer, token = company.hub, company.computer("usage").enrol(), "sk-ant-oat01-acme-plan-0123456789"
    shutil.copy(HERE / "fake-claude-hub", computer.bin / "claude")
    (computer.root / "own-login").touch()
    del computer.env["OPENAI_API_KEY"]
    login = json.dumps(dict(auth_mode="chatgpt", tokens=dict(refresh_token="acme-refresh", account_id="acme")))
    for name in ("own", "team"):
        done = computer.command("profile", "add", name)
        assert done.returncode == 0, done.stdout + done.stderr
        (Path(computer.settings()["profiles"][name]["dir"]) / "codex/auth.json").write_text(login)
    with claude_allowed(company):
        computer.bot("usage", **CLAUDE)
        plan = hub.call("POST", "model-subscriptions", dict(name="Acme plan", kind="claude_token", secret=token))["id"]
        hub.call("PUT", "bots/usage/subscriptions", dict(subscriptions=dict(claude=dict(kind="plan", subscription_id=plan))))
        computer.start()
        eventually(lambda: len(hub.rows("SELECT 1 FROM computer_profiles WHERE runner_id=? AND runtimes LIKE '%codex%'", computer.id)) == 2,
                   60, "the hub never heard of the logins")

        def kept(key):
            row = hub.rows("SELECT value FROM registry_metadata WHERE key=?", key)
            return json.loads(row[0]["value"]) if row else {}

        for name in ("own", "team"):
            hub.call("POST", "subscriptions/refresh", dict(runner_id=computer.id, profile=name, runtime="codex"))
            key = f"subscription-refresh:{computer.id}:{name}:codex"
            row = eventually(lambda: (now := kept(key)).get("state") != "requested" and now, 60, lambda: f"no answer {kept(key)}")
            assert row["state"] == "succeeded" and row["weekly"]["used_percent"] == 37, row
        hub.call("POST", f"model-subscriptions/{plan}/usage-refresh", {})
        key = "subscription-usage:" + plan
        row = eventually(lambda: (now := kept(key)).get("request", {}).get("state") != "requested" and now, 60, lambda: f"no answer {kept(key)}")
        assert row["request"]["state"] == "succeeded" and row["reading"]["used_percent"] == 42, row
        asked = computer.journal("asked")
        assert [one["login"] for one in asked] == [dict(CLAUDE_CODE_OAUTH_TOKEN=token)], asked
        # It ran in a home of its own, which is gone again.
        assert asked[0]["home"] != str(computer.home)
        eventually(lambda: not Path(asked[0]["home"]).exists(), 30, "the home of the read is still there")
        computer.stop()
    assert token not in computer.log.read_text(errors="replace")
    left = [path for path in computer.root.rglob("*") if path.is_file() and path.name != "journal" and token.encode() in path.read_bytes()]
    assert not left, left


class Company:
    def __init__(self, root, runner, other, reference):
        self.rust_layout = reference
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
    defects = RUST_DEFECTS if reference else {}
    if "--other" in words:
        at = words.index("--other")
        other = Path(words[at + 1]).resolve()
        del words[at:at + 2]
    runner, wanted = Path(words[0]).resolve(), words[1:]
    cases = [*CASES, handed_over, handed_over_after_a_kill] if other else CASES
    failed = []
    with tempfile.TemporaryDirectory(prefix="acme-", dir=os.environ.get("RUNNER_TEMP")) as root:
        company = Company(root, runner, other, reference)
        try:
            for function in cases:
                if wanted and function.__name__ not in wanted:
                    continue
                began, mark = time.monotonic(), company.hub.log.stat().st_size
                word = "ok    "
                print("::group::" + function.__name__, flush=True)
                try:
                    function(company)
                    assert function.__name__ not in defects, "a known defect of this runner did not show"
                    print("ok %.1f s" % (time.monotonic() - began))
                except Exception as error:
                    reason = defects.get(function.__name__)
                    if reason and str(error).startswith(reason):
                        word = "KNOWN DEFECT"
                        print("  " + str(error)[:400])
                        continue
                    word = "FAILED"
                    failed.append(function.__name__)
                    traceback.print_exc(file=sys.stdout)
                    if company.hub.process is None:
                        company.hub.start()
                    company.explain(mark)
                finally:
                    company.close_computers()
                    print("::endgroup::", flush=True)
                    print(word, function.__name__, flush=True)
        finally:
            company.hub.stop()
    if failed:
        print("::error::failed: " + ", ".join(failed))
        sys.exit(1)
    print("PASS")


if __name__ == "__main__":
    main()
