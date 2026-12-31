"""Every bot as a user of its own: one runner as root, two bots, and what one can reach of the other.

    python3 tests/real_os_bots.py RUNNER

It runs in the network namespace of real_os_git.py, so each bot also clones,
commits and pushes over HTTPS with a token that only it may have."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import shutil
import statistics
import subprocess
import sys
import tempfile
import time

from real_os import Bench, HERE, LEASE, RUNNER_TOKEN, alive, eventually, hosted, root_call, suite
from real_os_disk import commit, git
from real_os_git import INNER, Site, enter

BOTS = ("demo", "other")
FIRST, LAST = 20000, 20999
USERS = dict(TICO_RUNNER_BOT_UIDS=f"{FIRST}-{LAST}")
GATEWAY_KEY = "synthetic-company-gateway-key"
SITE = None

# Run by a turn. It tries everything it is told of and says what gave way.
PROBE = r"""
import json, os, subprocess, sys
paths, pids, token = json.load(open(sys.argv[1]))
found = []
def attempt(what, act):
    try:
        act()
        found.append(what)
    except (OSError, ValueError):
        pass
def write(path):
    os.close(os.open(path, os.O_WRONLY | os.O_APPEND | os.O_NOFOLLOW | os.O_NONBLOCK))
def make(path):
    name = os.path.join(path, ".probe")
    os.close(os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
    os.unlink(name)
def read(path):
    with open(path, "rb") as file:
        file.read(1)
for path, folder in paths:
    if folder:
        attempt("list " + path, lambda: os.listdir(path))
        attempt("make in " + path, lambda: make(path))
    else:
        attempt("read " + path, lambda: read(path))
        attempt("write " + path, lambda: write(path))
for name, pid in pids.items():
    attempt(f"environment of {name}", lambda: read(f"/proc/{pid}/environ"))
    attempt(f"files of {name}", lambda: os.listdir(f"/proc/{pid}/fd"))
    attempt(f"memory of {name}", lambda: open(f"/proc/{pid}/mem", "rb").close())
    attempt(f"signal {name}", lambda: os.kill(pid, 0))
def fill(bot, **extra):
    asked = f"protocol=https\nhost=github.com\npath=acme/{bot}.git\n\n"
    done = subprocess.run(["git", "credential", "fill"], input=asked, capture_output=True, text=True, timeout=30,
                          env={**os.environ, "GIT_TERMINAL_PROMPT": "0", **extra})
    return [line[9:] for line in done.stdout.splitlines() if line.startswith("password=")]
status = dict(line.split(":", 1) for line in open("/proc/self/status") if ":" in line)
print(json.dumps(dict(
    found=found, uid=os.getresuid(), gid=os.getresgid(), groups=os.getgroups(), home=os.environ["HOME"],
    tmp=os.environ.get("TMPDIR", "/tmp"), privileges=status["NoNewPrivs"].strip(), caps=status["CapEff"].strip(),
    held=status["CapPrm"].strip(), agent=os.environ.get("SSH_AUTH_SOCK", ""),
    mine=fill("demo"), theirs=fill("other"), stolen=fill("other", HUB_TOKEN=token, HUB_BOT="other"),
    sudo=subprocess.run(["/usr/bin/sudo", "-n", "true"], capture_output=True).returncode)))
"""

# The end of tests/real_os_pi.py for `claude`.
CLAUDE = """
def flag(name):
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv else ""


if "--version" in sys.argv:
    print("99.0.0 (Claude Code)")
    raise SystemExit
if sys.argv[1:3] == ["auth", "status"]:
    send(loggedIn=True, authMethod="claude.ai", apiProvider="firstParty")
    raise SystemExit
os.umask(0o022)
session = flag("--session-id") or flag("--resume")
for line in sys.stdin:
    frame = json.loads(line)
    if frame["type"] == "control_request":
        send(type="control_response", response=dict(subtype="success", request_id=frame["request_id"], response={}))
    if frame["type"] != "user":
        continue
    send(type="system", subtype="init", session_id=session)
    send(type="user", uuid=frame.get("uuid"), message=frame["message"], isReplay=True, session_id=session)
    text, leave = work(json.dumps(frame["message"]))
    said = dict(type="text", text=text)
    send(type="assistant", session_id=session, message=dict(id="m1", model="claude-opus-5-6", content=[said]))
    send(type="result", subtype="success", stop_reason="end_turn", result=text, session_id=session,
         usage=dict(input_tokens=2, output_tokens=1))
    if leave:
        break
"""


def git_token(bot):
    return f"synthetic-git-token-of-{bot}"


def stand_in(root):
    """A `claude` that does what tests/real_os_pi.py does for `pi`."""
    shared = (HERE / "real_os_pi.py").read_text().split('\nif sys.argv[1:] == ["--version"]')[0]
    (root / "bin/claude").write_text("#!/usr/bin/env -S python3 -I\n" + shared + CLAUDE)
    (root / "bin/claude").chmod(0o755)


class Bots(Bench):
    """Two bots on one computer whose runner is root."""

    def __init__(self, runner, root):
        super().__init__(runner, root)
        # Every bot has to reach the program, as an installation puts it.
        shutil.copy(self.runner, root / "bin/runner")
        self.runner = root / "bin/runner"
        (root / "bin/probe").write_text(PROBE)
        (self.work / "bot-demo").rmdir()
        (root / "notes").mkdir()
        for name in ("journal", "pids", "notes"):
            (root / name).chmod(0o1777)
        self.taken, self.models = {}, []
        for path in (self.config.parent, self.work):
            root_call("chown", "-R", "0:0", path)

    def answer(self, path, body, token):
        if path == "runners/assignments" and token == RUNNER_TOKEN:
            return 200, [dict(bot=bot, runner_id="live-1", repository=f"acme/{bot}", config=self.setup()) for bot in BOTS]
        if path == "gateway/v1/chat/completions":
            self.models.append(token)
            return 200, dict(answered=True)
        if path.startswith("runner-gateway-credentials?") and token == RUNNER_TOKEN:
            return 200, dict(credentials=[dict(env="TICOAI_GATEWAY_KEY", value=GATEWAY_KEY),
                                          dict(env="TICOAI_GATEWAY_URL", value=f"{self.url}/api/v2/gateway/v1"),
                                          dict(env="TICOAI_GATEWAY_BOT", value="gb_1")])
        status, said = super().answer(path, body, token)
        if path == "github/token":
            bot = body.get("bot") or token.split("-")[1]
            said.update(token=git_token(bot))
            said["tokens"] = [dict(said["tokens"][0], token=git_token(bot), repositories=[f"acme/{bot}"])]
        if path == "jobs/claim" and said["attempt"]:
            self.taken[said["attempt"]["id"]] = time.time()
        return status, said

    def send(self, name, leave=False, bot="demo", extra=(), **config):
        self.serial += 1
        attempt = f"t{self.serial}-{bot}-{name}"
        with self.guard:
            self.turns.append(dict(id=attempt, bot=bot, token=f"{attempt}-attempt-token", lease_seconds=LEASE,
                                   credential_vault=True, gateway=bool(config), config={**self.setup(), **config},
                                   message=dict(body=f"Please do this. [[do:{name}{';exit' if leave else ''}]]",
                                                conversation_id=f"room-{bot}"), **dict(extra)))
        return attempt

    def start(self, users=USERS, **extra):
        note = self.root / "runner.pid"
        root_call("rm", "-f", note)
        prefix = ["/usr/bin/sudo", "-n", "/bin/bash", "-c", f'echo $$ > "{note}"; exec "$@"', "start"]
        super().start(prefix, **users, **extra)
        self.number = int(eventually(lambda: note.exists() and note.read_text().strip(), 20, "the runner"))

    def ready(self):
        for bot in BOTS:
            self.wait(lambda: self.folder(bot), 90, f"the repository of {bot}")

    def folder(self, bot):
        """Where the runner put a bot's repository."""
        done = root_call("find", self.work, "-path", f"*/bot-{bot}/AGENTS.md", check=False).stdout.split()
        return Path(done[0]).parent if done else None

    def halt(self, how="TERM"):
        root_call("kill", f"-{how}", self.number, check=False)
        code = self.process.wait(60)
        self.process = None
        assert how != "TERM" or code == 0, f"the runner stopped with {code}"

    def close(self):
        if self.process and self.process.poll() is None:
            self.halt("KILL")
        super().close()


@contextmanager
def bots(suite):
    folder = Path(tempfile.mkdtemp(prefix="real-os-", dir="/tmp")).resolve()
    folder.chmod(0o755)
    bench = Bots(suite.runner, folder)
    try:
        yield bench
        assert not bench.errors, bench.errors[:2]
    except Exception:
        bench.explain()
        raise
    finally:
        bench.close()
        root_call("rm", "-rf", folder)


def owned(path):
    return int(root_call("stat", "-c", "%u", path).stdout)


def journal(bench, name):
    return json.loads((bench.root / "journal" / name).read_text().splitlines()[-1])


def apart(suite):
    """No file, process or token of one bot is within reach of another."""
    with bots(suite) as bench:
        bench.script("hold", """set -e
echo mine > "$HOME/note"; echo mine > "${TMPDIR:-/tmp}/bot-note"; echo mine > draft.txt
sleep 600 & echo $! > @/pids/holder
while [ ! -e @/pids/release ]; do sleep .1; done
kill %1; rm -f draft.txt
""")
        bench.script("probe", "exec /usr/bin/python3 @/bin/probe @/do/asked.json\n")
        bench.script("again", 'id -u; cat "$HOME/note"\n')
        bench.start(SSH_AUTH_SOCK="/tmp/agent.sock")
        bench.ready()
        holding = bench.send("hold", bot="other")
        holder = bench.pid("holder", 90)
        desks = root_call("find", "/tmp", "-maxdepth", "1", "-name", "tico-*").stdout.split()
        listed = root_call("find", bench.config.parent, bench.work, *desks, "-printf", "%y %U %p\n").stdout
        rows = [line.split(" ", 2) for line in listed.splitlines()]
        paths = [(path, kind == "d") for kind, _, path in rows if kind in "df"]
        for name in ("draft.txt", "runner.json"):
            assert any(path.endswith(name) for path, _ in paths), f"{name} is not among what the bot tries"
        (bench.root / "do/asked.json").write_text(json.dumps(
            [paths, dict(holder=holder, runner=bench.number), f"{holding}-attempt-token"]))
        row = bench.ran("probe")
        assert row["code"] == 0, row
        said = json.loads(row["out"])
        uid = said["uid"][0]
        mine = {path for _, owner, path in rows if int(owner) == uid} if uid else set()
        reached = [each for each in said["found"] if each[max(each.find("/"), 0):] not in mine]
        assert not reached, f"uid {uid} has {len(reached)} within reach: {reached[:12]}"
        assert said["found"], "the bot does not reach its own files"
        assert FIRST <= uid <= LAST and set(said["uid"]) == set(said["gid"]) == {uid} and set(said["groups"]) <= {uid}, said
        assert said["privileges"] == "1" and said["sudo"] and int(said["caps"], 16) == int(said["held"], 16) == 0, said
        assert said["mine"] == [git_token("demo")] and not said["theirs"] and not said["stolen"], said
        assert not said["agent"] and said["home"] != str(bench.root), said
        assert owned(said["home"]) == owned(said["tmp"]) == uid
        theirs = owned(f"/proc/{holder}")
        assert FIRST <= theirs <= LAST and theirs != uid
        (bench.root / "pids/release").write_text("0")
        assert bench.ended(holding)["outcome"] == "completed"
        bench.halt()
        # The same bot is the same user after a restart, and still has its files.
        bench.start()
        assert bench.ended(bench.send("again", bot="other"))["outcome"] == "completed"
        assert journal(bench, "again")["out"].split() == [str(theirs), "mine"]
        bench.halt()


def git_work(suite):
    """A turn commits and pushes as its bot, and the runner pushes what it left."""
    with bots(suite) as bench:
        work = """set -e
export GIT_AUTHOR_NAME=Bot GIT_AUTHOR_EMAIL=bot.invalid GIT_COMMITTER_NAME=Bot GIT_COMMITTER_EMAIL=bot.invalid
echo own > own.txt; git add own.txt; git commit --quiet -m "Own commit"; git push --quiet origin HEAD:refs/heads/side
echo left > left.txt; git add left.txt; git commit --quiet -m "Left commit"
"""
        bench.start()
        bench.ready()
        for bot in BOTS:
            # A journal belongs to the bot that wrote it.
            bench.script(f"work-{bot}", work)
            done = bench.ended(bench.send(f"work-{bot}", bot=bot))
            assert done["outcome"] == "completed" and journal(bench, f"work-{bot}")["code"] == 0, done
            bare = SITE.root / f"acme/{bot}.git"
            assert git(bare, "log", "-1", "--format=%s", "side") == "Own commit"
            bench.wait(lambda: "left.txt" in git(bare, "ls-tree", "--name-only", "main"), 60, "the runner's push")
            folder = bench.folder(bot)
            uids = set(root_call("find", folder, "-printf", "%U\n").stdout.split())
            assert len(uids) == 1 and FIRST <= int(min(uids)) <= LAST, f"{folder} belongs to {uids}"
        assert not [each for each in SITE.seen() if each[3] == "bad"]
        bench.halt()


def leftovers(suite):
    """What a turn leaves running is stopped after it, and after a runner that was killed."""
    with bots(suite) as bench:
        bench.script("stray", "@/bin/stray @/pids/stray hard keep\n")
        bench.script("hang-up", "@/bin/stray @/pids/crashed hard keep; sleep 600\n")
        bench.start()
        bench.ready()
        assert bench.ran("stray", leave=True)["code"] == 0
        left = bench.pid("stray")
        eventually(lambda: not alive(left), 30, "the end of what the turn left")
        bench.send("hang-up", bot="other")
        crashed = bench.pid("crashed", 90)
        assert FIRST <= owned(f"/proc/{crashed}") <= LAST
        bench.halt("KILL")
        assert alive(crashed)
        bench.start()
        eventually(lambda: not alive(crashed), 60, "the end of what the killed runner left")
        bench.halt()


def refused(suite):
    """Without a user for every bot the runner does not start, and says why."""
    with bots(suite) as bench:
        def why(words, users=USERS):
            root_call("rm", "-f", bench.log)
            bench.start(users)
            try:
                code = bench.process.wait(30)
            except subprocess.TimeoutExpired:
                raise AssertionError(f"it runs with {users}, though: {words}") from None
            bench.process = None
            assert code and words in bench.said(), (code, bench.said())

        for bad in ("20000", "0-10", "20999-20000", "x-y", "20000-90000000000"):
            why("TICO_RUNNER_BOT_UIDS", dict(TICO_RUNNER_BOT_UIDS=bad))
        for user, group in (("999", "1500"), ("1500", "0")):
            why("TICO_RUNNER_BOT_UID must be", dict(TICO_RUNNER_BOT_UID=user, TICO_RUNNER_BOT_GID=group))
        root_call("useradd", "--uid", "20500", "--no-create-home", "tico-test-taken")
        try:
            why("tico-test-taken")
        finally:
            root_call("userdel", "tico-test-taken")
        root_call("mkdir", bench.work / "bot-demo")
        why("bot-demo")
        root_call("rmdir", bench.work / "bot-demo")
        root_call("chmod", "0777", bench.work)
        why("projects")
        root_call("chmod", "0755", bench.work)
        # The runner's own program is out of the bots' reach.
        root_call("chmod", "0700", bench.root / "bin")
        why("/bin")
        root_call("chmod", "0755", bench.root / "bin")
        assert not bench.started and not list((bench.root / "journal").iterdir())


def tico_models(suite):
    """A turn on Tico's own model gets an address that only its bot may use, and never the company's key."""
    call = """answer=$(curl --silent --noproxy '*' --output /dev/null --write-out '%{http_code}' --max-time 20 \\
    --header "Authorization: Bearer $2" --header 'Content-Type: application/json' --data '{}' "$1/chat/completions") || true
echo "$answer"
"""
    with bots(suite) as bench:
        bench.script("ask", 'set -- "$TICOAI_GATEWAY_URL" "$TICOAI_GATEWAY_KEY"\n' + call +
                     'echo "$1 $2" > @/pids/lent; env; while [ ! -e @/pids/release ]; do sleep .1; done; rm -f @/pids/lent\n')
        bench.script("steal", "read -r url token < @/pids/lent; set -- $url $token\n" + call)
        bench.start()
        bench.ready()
        assert bench.beat()["readiness"]["isolated"] is True
        asking = bench.send("ask", model="tico-medium-1.0")
        lent = bench.root / "pids/lent"
        bench.wait(lambda: lent.exists() or asking in bench.completions, 90, "the answer of Tico's model")
        assert lent.exists(), bench.completions[asking]
        assert bench.models == [GATEWAY_KEY]
        done = bench.ended(bench.send("steal", bot="other"))
        assert done["outcome"] == "completed" and journal(bench, "steal")["out"].strip() == "000", journal(bench, "steal")
        assert bench.models == [GATEWAY_KEY], "another bot used the address"
        (bench.root / "pids/release").write_text("0")
        assert bench.ended(asking)["outcome"] == "completed"
        out = journal(bench, "ask")["out"]
        assert out.startswith("200\n") and GATEWAY_KEY not in out, out.splitlines()[0]
        bench.halt()
    with bots(suite) as bench:
        bench.script("ask", "env\n")
        bench.start({})
        bench.ready()
        assert bench.beat()["readiness"]["isolated"] is False
        done = bench.ended(bench.send("ask", model="tico-medium-1.0"))
        assert done["outcome"] == "failed" and "not_isolated" in done["text"], done
        bench.halt()


def start_time(suite):
    """How long a turn takes from the hub's answer to the provider's prompt."""
    medians = []
    for users in ({}, USERS):
        with bots(suite) as bench:
            bench.script("now", "date +%s.%N\n")
            bench.start(users)
            bench.ready()
            spans = []
            for _ in range(9):
                began = float(bench.ran("now", leave=True)["out"])
                spans.append(began - list(bench.taken.values())[-1])
            medians.append(statistics.median(spans[1:]) * 1000)
            bench.halt()
    return f"median {medians[0]:.0f} ms without and {medians[1]:.0f} ms with a user for each bot"


if __name__ == "__main__":
    if not sys.platform.startswith("linux"):
        print("skipped: a user for each bot needs Linux")
        raise SystemExit
    hosted()
    if INNER not in os.environ:
        enter()
    SITE = Site(Path(os.environ[INNER]))
    this = suite()
    with tempfile.TemporaryDirectory() as seed:
        for name in BOTS:
            SITE.tokens[git_token(name)] = {f"acme/{name}"}
            path = Path(seed) / name
            git(Path(seed), "clone", "--quiet", str(SITE.bare(f"acme/{name}")), name)
            git(path, "checkout", "--quiet", "-B", "main")
            commit(path, "AGENTS.md")
            git(path, "push", "--quiet", "origin", "main")
    this.run(apart, git_work, leftovers, refused, tico_models, start_time)
    assert not SITE.errors, SITE.errors[:2]
