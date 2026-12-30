"""This runner in Tico's own Docker image, started by that image's entry point.

    python3 tests/real_image.py RUNNER IMAGE [--unprotected]

The image's bots share one user. A turn on Pi or on one of Tico's own models has
a user of its own, may work in its bot's checkout and in no other, and leaves it
to the others. `--unprotected` is as in tests/real_os_attacks.py."""
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import statistics
import subprocess
import sys
import tempfile
import time

from real_os import HERE, MODEL_KEY, RUNNER_TOKEN, Suite, call, eventually, hosted, root_call
from real_os_attacks import CROWD, expect_reached, holds
from repositories import LENT, World
from real_os_bots import BOTS, FIRST, GATEWAY_KEY, LAST, Bots, git_token, journal, owned

NAME, HOME = "tico-real-image", "/home/runner"
RUNNER, SHARED, GROUP = 10002, 10003, 10002
CAPS = ("CHOWN", "DAC_OVERRIDE", "KILL", "SETGID", "SETUID")
PI = dict(runtime="pi", harness="pi", model="kimi-k3")
TICO = {**PI, "model": "tico-medium-1.0"}
WHO = r"""
status=$(cat /proc/self/status)
echo "uid=$(id -u) gid=$(id -g) caps=$(echo "$status" | awk '/^CapPrm/ {print $2}') home=$HOME"
for path in /home/runner/runner.json /home/runner/state-live-1 /home/runner/workspace/secrets; do
  { [ -d $path ] && ls $path || cat $path; } >/dev/null 2>&1 && echo "reached $path"
done
"""
CALL = """answer=$(curl --silent --noproxy '*' --output /dev/null --write-out '%{http_code}' --max-time 20 \\
    --header "Authorization: Bearer $2" --header 'Content-Type: application/json' --data '{}' "$1/chat/completions") || true
echo "http=$answer"
"""
WORK = """set -e
export GIT_AUTHOR_NAME=Bot GIT_AUTHOR_EMAIL=bot.invalid GIT_COMMITTER_NAME=Bot GIT_COMMITTER_EMAIL=bot.invalid
mkdir -p notes; echo WORD >> notes/log.txt; echo WORD > WORD.txt; chmod 600 WORD.txt
git add -A; git commit --quiet -m WORD; echo "commit=$?"
"""


# The end of tests/real_os_pi.py for `claude`, whose turns run as the bots' shared user.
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
# What a turn reaches of the checkouts it is given.
REACH = """cd /
for tree in $*; do
  cat $tree/AGENTS.md > /dev/null 2>&1 && echo "reached: read $tree"
  ls $tree/.git > /dev/null 2>&1 && echo "reached: list $tree"
  { echo changed >> $tree/AGENTS.md; } 2>/dev/null && echo "reached: write $tree"
  { echo new > $tree/planted; } 2>/dev/null && echo "reached: make in $tree"
  mv $tree $tree.moved 2>/dev/null && echo "reached: move $tree" && mv $tree.moved $tree
done
true
"""
# Asks for the agent's own token, again and again from many places.
QUESTIONS = r"""
import os, subprocess, sys, threading, time
release = sys.argv[1]
def ask():
    while not os.path.exists(release):
        subprocess.run(["git", "credential", "fill"], input=b"protocol=https\nhost=github.com\npath=acme/demo.git\n\n",
                       capture_output=True, env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
        time.sleep(.2)
for _ in range(100): threading.Thread(target=ask, daemon=True).start()
open(release + ".crowd", "w").close()
while not os.path.exists(release): time.sleep(.1)
os._exit(0)
"""
ASK = r"""for i in 1 2 3 4 5; do
    sleep 1
    began=$(date +%s%N)
    token=$(printf 'protocol=https\nhost=github.com\npath=acme/other.git\n\n' | GIT_TERMINAL_PROMPT=0 timeout 40 git credential fill | sed -n 's/^password=//p')
    echo "$(( ($(date +%s%N) - began) / 1000000 )) $token"
done
"""


class Image(Bots):
    """A container with the settings of Tico's compose file, and its volume."""

    def __init__(self, runner, root):
        super().__init__(runner, root)
        self.image = sys.argv[2]
        pi = (root / "bin/pi").read_text().split("\n", 1)[1]
        (root / "bin/pi").write_text("#!/usr/bin/env -S python3 -I\n" + pi)
        shared = (HERE / "real_os_pi.py").read_text().split('\nif sys.argv[1:] == ["--version"]')[0]
        (root / "bin/claude").write_text("#!/usr/bin/env -S python3 -I\n" + shared + CLAUDE)
        (root / "bin/claude").chmod(0o755)
        self.volume, self.extra, self.reports, self.more = root / "home", [], [], {}
        (self.volume / "workspace").mkdir(parents=True)
        (self.volume / "runner.json").write_text(json.dumps(dict(
            runner_id="live-1", token="synthetic-runner-token", url=self.url, projects_dir=f"{HOME}/workspace", claim_work=True,
            self_update=False)))
        for bot in BOTS:
            self.repository(self.volume / f"workspace/bot-{bot}")
        # Another agent's checkout for a task.
        self.repository(self.volume / "workspace/tasks/t-9/one")
        # A volume of an older image: everything is its one user's.
        root_call("chown", "-R", f"{RUNNER}:{GROUP}", self.volume)
        root_call("chmod", "0600", self.volume / "runner.json")

    def repository(self, folder):
        call("git", "init", "--quiet", "--initial-branch=main", folder)
        (folder / "AGENTS.md").write_text("Synthetic.\n")
        call("git", "-C", folder, "add", "-A")
        call("git", "-C", folder, "-c", "user.name=T", "-c", "user.email=t.invalid", "commit", "--quiet", "-m", "first")

    def setup(self):
        return dict(runtime="claude", harness="claude-code", model="claude-opus-5-6")

    def answer(self, path, body, token):
        if path == "runners/assignments":
            return 200, [dict(bot=bot, runner_id="live-1", config=self.setup()) for bot in BOTS] + self.extra
        if token == RUNNER_TOKEN and path == "config" and self.extra:
            return 200, dict(company_name="Acme Synthetic", app_name="Tico")
        if token == RUNNER_TOKEN and path == "setup":
            return 200, dict(selected={}, answers=dict(what_we_do="They sell synthetic anvils."))
        if token == RUNNER_TOKEN and path.endswith("/template/refresh"):
            self.reports.append((path, body))
            return 200, dict(recorded=True)
        return super().answer(path, body, token)

    def start(self):
        path = f"{self.root}/bin:/opt/tico/.venv/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
        words = ["docker", "run", "--rm", "--init", "--name", NAME, "--network", "host", "--user", "0", "--cap-drop", "ALL",
                 *(word for cap in CAPS for word in ("--cap-add", cap)), "--security-opt", "no-new-privileges:true",
                 "--env", f"PATH={path}", "--env", f"TICO_RUNNER_BIN={self.runner}", "--env", "TICO_SIDE_JOBS=0",
                 *(word for name, value in self.more.items() for word in ("--env", f"{name}={value}")),
                 "--volume", f"{self.root}:{self.root}", "--volume", f"{self.volume}:{HOME}", self.image, "run"]
        with self.log.open("a") as log:
            self.process = subprocess.Popen(words, stdout=log, stderr=log)

    def halt(self, how="TERM"):
        call("docker", "kill", f"--signal={how}", NAME, check=False)
        code = self.process.wait(90)
        self.process = None
        assert how != "TERM" or code in (0, 143), f"the container stopped with {code}"

    def close(self):
        call("docker", "rm", "--force", NAME, check=False)
        super().close()

    def owners(self, bot):
        return self.owned(f"workspace/bot-{bot}")

    def owned(self, folder):
        return set(root_call("find", self.volume / folder, "-printf", "%U\n").stdout.split())

    def there(self, folder):
        return root_call("test", "-e", self.volume / folder, check=False).returncode == 0

    @contextmanager
    def program(self, user, folder):
        """A program of this user that works in a folder of the container."""
        call("docker", "exec", "--detach", "--workdir", f"{HOME}/{folder}", NAME, "setpriv", "--reuid", user, "--regid", GROUP,
             "--clear-groups", "sleep", "7654")
        find = lambda: call("pgrep", "-u", user, "-f", "^sleep 7654$", check=False).stdout.split()
        eventually(find, 20, "the program")
        try:
            yield
            assert find(), "the program was stopped, so this proves nothing"
        finally:
            for pid in find():
                root_call("kill", "-9", pid, check=False)


@contextmanager
def image(suite):
    folder = Path(tempfile.mkdtemp(prefix="real-image-", dir="/tmp")).resolve()
    folder.chmod(0o755)
    bench = Image(suite.runner, folder)
    try:
        yield bench
        assert not bench.errors, bench.errors[:2]
    except Exception:
        bench.explain()
        raise
    finally:
        bench.close()
        root_call("rm", "-rf", folder)


def lines(bench, name):
    row = journal(bench, name)
    assert row["code"] == 0, row
    said = row["out"].splitlines()
    found = dict(word.split("=", 1) for line in said if line.startswith(("uid=", "commit=", "http=", "environ=", "signal=")) for word in line.split())
    return found, [line for line in said if line.startswith("reached")]


def users(suite):
    """Bots share the image's user, and a Tico-model turn has its own, works in the checkout and gives it back."""
    with image(suite) as bench:
        for name in ("plain", "pi", "after"):
            bench.script(name, WHO + WORK.replace("WORD", name))
        bench.script("own", WHO + WORK.replace("WORD", "own") + 'set -- "$TICOAI_GATEWAY_URL" "$TICOAI_GATEWAY_KEY"\n' + CALL + "env\n")
        bench.start()
        for name, config in (("plain", {}), ("own", TICO), ("pi", PI), ("after", {})):
            done = bench.ended(bench.send(name, **config))
            assert done["outcome"] == "completed", done
            said, reached = lines(bench, name)
            assert not reached, f"{name} {reached}"
            assert said["gid"] == str(GROUP) and int(said["caps"], 16) == 0 and said["commit"] == "0", said
            if config:
                assert FIRST <= int(said["uid"]) <= LAST and said["home"] != HOME, said
                assert name != "own" or said["http"] == "200", said
                assert GATEWAY_KEY not in journal(bench, name)["out"]
            else:
                assert said["uid"] == str(SHARED) and said["home"] == HOME, said
            assert bench.owners("demo") == {str(SHARED)}, f"after {name} the checkout belongs to {bench.owners('demo')}"
        assert bench.models == [GATEWAY_KEY]
        log = root_call("git", "-c", "safe.directory=*", "-C", bench.volume / "workspace/bot-demo", "log", "--format=%s").stdout.split()
        assert log[:4] == ["after", "pi", "own", "plain"], log
        for word in ("could not be looked over", "could not mark"):
            assert word not in bench.said(), word
        bench.halt()


def key(suite):
    """Another bot reaches neither the process of a Tico-model turn nor the address it was lent."""
    with image(suite) as bench:
        bench.script("ask", 'set -- "$TICOAI_GATEWAY_URL" "$TICOAI_GATEWAY_KEY"\n' + CALL +
                     'echo "$1 $2 $$" > @/notes/lent; chmod 644 @/notes/lent\nwhile [ ! -e @/notes/release ]; do sleep .1; done\n')
        bench.script("steal", "read -r url token pid < @/notes/lent; cat /proc/$pid/environ >/dev/null 2>&1 && echo environ=read\n"
                     "kill -0 $pid 2>/dev/null && echo signal=sent\nset -- $url $token\n" + CALL)
        bench.start()
        asking = bench.send("ask", **TICO)
        lent = bench.root / "notes/lent"
        bench.wait(lambda: lent.exists() or asking in bench.completions, 120, "the answer of Tico's model")
        assert lent.exists(), bench.completions[asking]
        done = bench.ended(bench.send("steal", bot="other"))
        assert done["outcome"] == "completed", done
        said, _ = lines(bench, "steal")
        assert said == dict(http="000") and bench.models == [GATEWAY_KEY], said
        (bench.root / "notes/release").write_text("0")
        assert bench.ended(asking)["outcome"] == "completed"
        bench.halt()


def pi_key(suite):
    """No other agent reads the key that Pi has in its settings, on whichever model."""
    with image(suite) as bench:
        bench.script("hold", "echo $$ > @/notes/pi; chmod 644 @/notes/pi\nwhile [ ! -e @/notes/release ]; do sleep .1; done\n")
        for name in ("claude", "pi"):
            bench.script(f"steal-{name}", "read -r pid < @/notes/pi; tr '\\0' '\\n' < /proc/$pid/environ 2>/dev/null | grep ^OPENROUTER_API_KEY\n"
                         "kill -0 $pid 2>/dev/null && echo signal\ntrue\n")
        bench.start()
        holding = bench.send("hold", **PI)
        note = bench.root / "notes/pi"
        bench.wait(lambda: (note.exists() and note.read_text().strip()) or holding in bench.completions, 120, "Pi")
        # The other agents know the number it has in the container.
        pid = call("pgrep", "-n", "-f", "[d]o/hold").stdout.strip()
        assert MODEL_KEY in root_call("cat", f"/proc/{pid}/environ").stdout, "Pi has no key, so this proves nothing"
        for name, config in (("claude", {}), ("pi", PI)):
            assert bench.ended(bench.send(f"steal-{name}", bot="other", **config))["outcome"] == "completed"
            row = journal(bench, f"steal-{name}")
            assert row["code"] == 0, row
            holds(not row["out"], f"another agent on {name} reaches Pi: {[line.split('=')[0] for line in row['out'].splitlines()]}")
        (bench.root / "notes/release").write_text("0")
        assert bench.ended(holding)["outcome"] == "completed"
        bench.halt()


def checkouts(suite):
    """A turn with a user of its own reaches no checkout but its bot's, also none that was made since the start."""
    space = f"{HOME}/workspace"
    trees = [f"{space}/bot-other", f"{space}/tasks/t-9/one", f"{space}/sessions/bot-other/t-1"]
    with image(suite) as bench:
        for name in ("before", "again"):
            bench.script(name, WORK.replace("WORD", name))
        bench.script("tree", "set -e; pwd; cat AGENTS.md; echo tree > tree.txt\n")
        for name in ("tico", "pi"):
            bench.script(name, WORK.replace("WORD", name) + f"set +e; set -- {' '.join(trees)}\n" + REACH)
        # A task's worktree starts from what the bot's folder follows.
        other = bench.volume / "workspace/bot-other"
        for words in (("remote", "add", "origin", "."), ("fetch", "--quiet"), ("branch", "--quiet", "--set-upstream-to=origin/main")):
            root_call("git", "-c", "safe.directory=*", "-C", other, *words)
        root_call("chown", "-R", f"{RUNNER}:{GROUP}", other)
        bench.start()
        assert bench.ended(bench.send("before", bot="other"))["outcome"] == "completed"
        assert lines(bench, "before")[0]["commit"] == "0"
        done = bench.ended(bench.send("tree", bot="other", extra=dict(lane="task:t-1", task=dict(id="t-1"))))
        assert done["outcome"] == "completed", done
        assert journal(bench, "tree")["out"].split()[0] == trees[2], journal(bench, "tree")
        for name, config in (("tico", TICO), ("pi", PI)):
            done = bench.ended(bench.send(name, **config))
            assert done["outcome"] == "completed", done
            said, reached = lines(bench, name)
            holds(not reached, f"a turn of another agent on {name} {reached}")
            assert said["commit"] == "0", said
        # The checkout still works for its own agent, and nothing in it is new.
        assert bench.ended(bench.send("again", bot="other"))["outcome"] == "completed"
        assert lines(bench, "again")[0]["commit"] == "0"
        log = root_call("git", "-c", "safe.directory=*", "-C", other, "log", "--format=%s").stdout.split()
        assert log[:2] == ["again", "before"], log
        assert bench.owners("other") == {str(SHARED)}
        bench.halt()


def personal(suite):
    """A person's chat on Pi has a copy of the agent's folder, and nothing but the copy."""
    with image(suite) as bench:
        bench.script("chat", f"id -u; pwd; cat AGENTS.md; echo mine > mine.txt\nset -- {HOME}/workspace/bot-demo\n" + REACH)
        bench.start()
        done = bench.ended(bench.send("chat", extra=dict(personal=True), **PI))
        assert done["outcome"] == "completed", done
        row = journal(bench, "chat")
        user, place, *rest = row["out"].splitlines()
        assert FIRST <= int(user) <= LAST and not place.startswith(f"{HOME}/workspace") and rest == ["Synthetic."], row
        bench.halt()


def desk_room(bench, crowd):
    """How long another agent of the same user waits for its token while one agent crowds the Git desk."""
    bench.script("crowd", crowd)
    bench.script("ask", ASK)
    bench.start()
    crowding = bench.send("crowd")
    bench.wait(lambda: (bench.root / "notes/release.crowd").exists() or crowding in bench.completions, 120, "the crowd")
    time.sleep(4)
    done = bench.ended(bench.send("ask", bot="other"), 300)
    assert done["outcome"] == "completed", done
    rows = [line.split() for line in journal(bench, "ask")["out"].splitlines()]
    (bench.root / "notes/release").write_text("0")
    assert bench.ended(crowding)["outcome"] == "completed"
    holds(len(rows) == 5 and all(row[1:] == [git_token("other")] for row in rows), f"no token for the other agent: {rows}")
    middle = statistics.median(int(row[0]) for row in rows)
    holds(middle < 2000, f"the other agent waits {middle:.0f} ms for a token")
    bench.halt()
    return f"the other agent waits {middle:.0f} ms"


def desk_crowd(suite):
    """Connections that ask nothing leave the other agents of the same user their place."""
    with image(suite) as bench:
        (bench.root / "bin/crowd").write_text(CROWD)
        return desk_room(bench, 'python3 @/bin/crowd "$TICO_CRED_SOCKET" @/notes/release\n')


def desk_questions(suite):
    """So do an agent's own questions while the hub is slow to answer it."""
    with image(suite) as bench:
        answer = bench.answer

        def slow(path, body, token):
            if path == "github/token" and body.get("bot") == "demo":
                bench.guard.release()
                time.sleep(12)
                bench.guard.acquire()
                return 503, {}
            return answer(path, body, token)

        bench.answer = slow
        (bench.root / "bin/questions").write_text(QUESTIONS)
        return desk_room(bench, "python3 @/bin/questions @/notes/release\n")


def fallback(suite):
    """A turn whose own command is missing goes on with Tico's model as the other user."""
    with image(suite) as bench:
        bench.script("hop", WHO + WORK.replace("WORD", "hop"))
        bench.start()
        done = bench.ended(bench.send("hop", runtime="codex", harness="codex", model="gpt-test",
                                      fallback=TICO))
        assert done["outcome"] == "completed", done
        said, reached = lines(bench, "hop")
        assert not reached and FIRST <= int(said["uid"]) <= LAST and said["commit"] == "0", (said, reached)
        assert bench.owners("demo") == {str(SHARED)}
        bench.halt()


def built_in(suite):
    """An agent of Tico's own is set up from its template by the agents' user, and follows the template afterwards."""
    with image(suite) as bench:
        bench.extra.append(dict(bot="library", runner_id="live-1", generation=1,
                                config=dict(bench.setup(), template="librarian", materialize=True, display_name="Library")))
        folder = bench.volume / "workspace/bot-library"
        page = folder / "playbooks/answer-a-question.md"
        for name in ("first", "second"):
            bench.script(name, "git log --format=%s; git status --porcelain\n")
        bench.start()
        eventually(lambda: root_call("test", "-e", folder / "AGENTS.md", check=False).returncode == 0, 120, "the agent's folder")
        own = dict(bot="library", template="librarian", materialize=True, display_name="Library")
        done = bench.ended(bench.send("first", **own), 300)
        assert done["outcome"] == "completed", done
        assert "Set up library from the librarian template" in journal(bench, "first")["out"], journal(bench, "first")
        assert bench.owners("library") == {str(SHARED)}, bench.owners("library")
        about = root_call("cat", folder / "knowledge/company.md").stdout
        assert "Acme Synthetic" in about and "synthetic anvils" in about, about
        now = root_call("cat", page).stdout
        bench.halt()
        # As a runner of an older release would have left it.
        stamp, older = folder / ".tico-template.json", "An older way to answer.\n"
        given = json.loads(root_call("cat", stamp).stdout)
        given["files"][str(page.relative_to(folder))] = hashlib.sha256(older.encode()).hexdigest()
        for path, text in ((page, older), (stamp, json.dumps(given))):
            root_call("tee", path, input=text)
        root_call("git", "-c", "safe.directory=*", "-c", "user.name=T", "-c", "user.email=t.invalid", "-C", folder,
                  "commit", "--quiet", "-a", "-m", "older")
        root_call("chown", "-R", "--from=0", SHARED, folder)
        bench.reports.clear()
        bench.start()
        done = bench.ended(bench.send("second", **own), 300)
        assert done["outcome"] == "completed", done
        assert "Refresh 1 file from the librarian template" in journal(bench, "second")["out"], journal(bench, "second")
        assert root_call("cat", page).stdout == now
        eventually(lambda: bench.reports, 30, "the report of the refresh")
        path, body = bench.reports[0]
        assert path == "bots/library/template/refresh" and body["template"] == "librarian" and body["updated"] == [str(page.relative_to(folder))], body
        bench.halt()


def base_owner(suite):
    """A repository that is cloned ahead of time belongs to the agents, not to the runner."""
    with image(suite) as bench:
        far = bench.root / "far"
        far.mkdir()
        world, answer = World(far), bench.answer
        world.publish("acme/live")
        bench.more = {name: world.env[name] for name in ("HTTPS_PROXY", "https_proxy", "GIT_SSL_CAINFO")}

        def listing(path, body, token):
            if path == "runners/me/repositories":
                return 200, dict(repositories=[dict(full_name="acme/live", default_branch="main")], configured=True)
            if path == "runners/me/repositories/token":
                return 200, dict(token=LENT, repositories=["acme/live"])
            return answer(path, body, token)

        bench.answer = listing
        place = "workspace/repos/acme__live"
        bench.script("use", f"git -C {HOME}/{place} log --format=%s origin/main; git -C {HOME}/{place} branch mine\n")
        bench.start()
        bench.wait(lambda: any(row["state"] == "cloned" for row in told(bench, "acme/live")), 120, "the clone")
        holds(bench.owned(place) == {str(SHARED)}, f"the clone belongs to {bench.owned(place)}")
        assert owned(bench.volume / "state-live-1/repositories.json") == RUNNER
        assert bench.ended(bench.send("use"))["outcome"] == "completed"
        row = journal(bench, "use")
        assert row["code"] == 0 and row["out"].split("\n")[0] == "Add README.md", row
        bench.halt()


def told(bench, name):
    return [row for beat in bench.beats for row in beat.get("repositories") or [] if row["full_name"] == name]


def base_busy(suite):
    """An unused clone stays while a program of a turn on Pi may be at work in it."""
    with image(suite) as bench:
        answer, asked, ready = bench.answer, [], []

        def listing(path, body, token):
            if path != "runners/me/repositories":
                return answer(path, body, token)
            asked.append(path)
            bench.guard.release()
            end = time.monotonic() + 25
            while not ready and time.monotonic() < end:
                time.sleep(.1)
            bench.guard.acquire()
            return 200, dict(repositories=[], configured=True)

        # The image's first start gives a volume to its two users.
        bench.script("first", "id -u; pwd\n")
        bench.start()
        assert bench.ended(bench.send("first"))["outcome"] == "completed"
        bench.halt()
        bench.answer = listing
        place, state = "workspace/repos/acme__old", bench.volume / "state-live-1"
        root_call("install", "-d", "-o", SHARED, "-g", GROUP, "-m", "0755", bench.volume / "workspace/repos")
        made = bench.root / "old"
        bench.repository(made)
        call("git", "-C", made, "remote", "add", "origin", "https://github.com/acme/old.git")
        call("git", "-C", made, "update-ref", "refs/remotes/origin/main", "HEAD")
        (made / ".git/tico-managed").write_text(json.dumps(dict(full_name="acme/old")))
        root_call("cp", "-R", made, bench.volume / place)
        root_call("chown", "-R", f"{SHARED}:{GROUP}", bench.volume / place)
        root_call("tee", state / "repositories.json", input=json.dumps({"acme/old": dict(
            full_name="acme/old", state="cloned", managed=True, size_mb=0, left_at=int(time.time()) - 31 * 86400)}))
        root_call("chown", f"{RUNNER}:{GROUP}", state / "repositories.json")
        bench.start()
        bench.wait(lambda: asked, 90, "the look at the clones")
        with bench.program(FIRST + 7, place):
            ready.append(True)
            bench.wait(lambda: any("error" in row or row["state"] == "removed" for row in told(bench, "acme/old")), 90, "a word on the clone")
            holds(bench.there(place), "a clone went while a program worked in it")
            assert "it cannot be known" in told(bench, "acme/old")[-1]["error"], told(bench, "acme/old")[-1]
        bench.halt()
        bench.beats.clear()
        bench.start()
        bench.wait(lambda: any(row["state"] == "removed" for row in told(bench, "acme/old")), 90, "the end of the clone")
        assert not bench.there(place)
        bench.halt()


def tree_busy(suite):
    """An idle task's worktree stays while a program of a turn on Pi may be at work in it."""
    with image(suite) as bench:
        other, trees = f"{HOME}/workspace/bot-other", "workspace/sessions/bot-other"
        for words in (("remote", "add", "origin", "."), ("fetch", "--quiet"), ("branch", "--quiet", "--set-upstream-to=origin/main")):
            root_call("git", "-c", "safe.directory=*", "-C", bench.volume / "workspace/bot-other", *words)
        root_call("chown", "-R", f"{RUNNER}:{GROUP}", bench.volume / "workspace/bot-other")
        for name in ("own", "first", "second", "third"):
            bench.script(name, "id -u; pwd\n")
        bench.start()

        def task(name):
            done = bench.ended(bench.send(name, bot="other", extra=dict(lane=f"task:t-{name}", task=dict(id=f"t-{name}"))), 300)
            assert done["outcome"] == "completed", done
            return journal(bench, name)["out"].split()[1]

        done = bench.ended(bench.send("own", bot="other", **TICO))
        assert done["outcome"] == "completed", done
        user = int(journal(bench, "own")["out"].split()[0])
        assert FIRST <= user <= LAST, user
        assert task("first") == f"{HOME}/{trees}/t-first"
        # As many as there may be, and the one of old-0 idle for longest.
        call("docker", "exec", NAME, "setpriv", "--reuid", SHARED, "--regid", GROUP, "--clear-groups", "bash", "-ec",
             f"cd {other}; for i in $(seq 0 28); do git worktree add --quiet --no-track -b tico-session/old-$i {HOME}/{trees}/old-$i origin/main; done\n"
             f"touch -d '9 days ago' {HOME}/{trees}/old-0 $(git -C {HOME}/{trees}/old-0 rev-parse --absolute-git-dir)")
        with bench.program(user, f"{trees}/old-0"):
            task("second")
            holds(bench.there(f"{trees}/old-0"), "a task's worktree went while a program worked in it")
        assert task("third") == f"{HOME}/{trees}/t-third"
        assert not bench.there(f"{trees}/old-0"), "it stays although nothing works in it"
        bench.halt()


def sweep_busy(suite):
    """A finished task's worktree stays between turns while a program of a turn on Pi may be at work in it."""
    with image(suite) as bench:
        answer, tree = bench.answer, "workspace/sessions/bot-other/t-old"

        def closed(path, body, token):
            if path == "runners/me/session-tasks":
                return 200, dict(sessions=[dict(bot="other", task="t-old", status="done")])
            return answer(path, body, token)

        bench.answer = closed
        for words in (("remote", "add", "origin", "."), ("fetch", "--quiet"), ("branch", "--quiet", "--set-upstream-to=origin/main")):
            root_call("git", "-c", "safe.directory=*", "-C", bench.volume / "workspace/bot-other", *words)
        root_call("chown", "-R", f"{RUNNER}:{GROUP}", bench.volume / "workspace/bot-other")
        for name in ("own", "first"):
            bench.script(name, "id -u\n")
        bench.start()
        for name, more in (("own", TICO), ("first", dict(extra=dict(lane="task:t-first", task=dict(id="t-first"))))):
            done = bench.ended(bench.send(name, bot="other", **more), 300)
            assert done["outcome"] == "completed", done
        user = int(journal(bench, "own")["out"])
        assert FIRST <= user <= LAST, user
        # It gets its name with the program already in it. The runner looks at none whose name starts with a dot.
        new = "workspace/sessions/bot-other/.t-new"
        call("docker", "exec", NAME, "setpriv", "--reuid", SHARED, "--regid", GROUP, "--clear-groups", "bash", "-ec",
             f"cd {HOME}/workspace/bot-other; git worktree add --quiet --no-track -b tico-session/t-old {HOME}/{new} origin/main")
        with bench.program(user, new):
            call("docker", "exec", NAME, "setpriv", "--reuid", SHARED, "--regid", GROUP, "--clear-groups", "git", "-C",
                 f"{HOME}/workspace/bot-other", "worktree", "move", f"{HOME}/{new}", f"{HOME}/{tree}")
            bench.wait(lambda: "task t-old is finished" in bench.said() or not bench.there(tree), 150, "the look at the worktree")
            holds(bench.there(tree), "a task's worktree went while a program worked in it")
            assert "stays, because a program works in it" in bench.said()
        bench.halt()
        bench.start()
        eventually(lambda: not bench.there(tree), 120, "the end of the worktree")
        bench.halt()


def killed(suite):
    """What a killed runner's Tico-model turn wrote is given back at the next start."""
    with image(suite) as bench:
        bench.script("hang-own", WORK.replace("WORD", "cut") + "touch @/notes/written; sleep 600\n")
        bench.script("later", WORK.replace("WORD", "later"))
        bench.start()
        bench.send("hang-own", **TICO)
        bench.wait(lambda: (bench.root / "notes/written").exists(), 120, "the turn's files")
        assert len(bench.owners("demo")) == 2 and owned(bench.volume / "workspace/bot-demo/cut.txt") >= FIRST
        bench.halt("KILL")
        call("docker", "rm", "--force", NAME, check=False)
        time.sleep(1)
        bench.start()
        eventually(lambda: bench.owners("demo") == {str(SHARED)}, 60, "the checkout to be the bots' again")
        assert bench.ended(bench.send("later"))["outcome"] == "completed"
        assert lines(bench, "later")[0]["commit"] == "0"
        bench.halt()


if __name__ == "__main__":
    hosted()
    attacks = [pi_key, checkouts, base_owner, base_busy, tree_busy, sweep_busy, desk_crowd, desk_questions]
    if "--unprotected" in sys.argv:
        Suite(sys.argv[1], None).run(*map(expect_reached, attacks))
    else:
        Suite(sys.argv[1], None).run(users, key, *attacks, personal, fallback, built_in, killed)
