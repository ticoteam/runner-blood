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

from real_os import MODEL_KEY, RUNNER_TOKEN, Suite, call, eventually, hosted, root_call
from real_os_attacks import (CHANGE, CLOSED, CROWD, KEY, KEY_FILES, REACH_KEYS, STAND_IN_NPM, expect_reached, holds, keyed,
                             npm_users)
from repositories import LENT, World
from real_os_bots import BOTS, FIRST, GATEWAY_KEY, LAST, Bots, git_token, journal, owned, stand_in

NAME, HOME = "tico-real-image", "/home/runner"
RUNNER, SHARED, GROUP = 10002, 10003, 10002
CAPS = ("CHOWN", "DAC_OVERRIDE", "KILL", "SETGID", "SETUID")
PI = dict(runtime="pi", harness="pi", model="kimi-k3")
# As a second choice Pi needs a key of the agent's own.
OWN_PI = {**PI, "bot_key": True}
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
        stand_in(root)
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


# A `codex` that notes whose it is each time, and keeps its login as the real one does.
CODEX = r"""#!/usr/bin/env -S python3 -I
import json, os, sys, time
from pathlib import Path
home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
kept, words = home / "auth.json", sys.argv[1:]
def note(what):
    out = os.open("NOTES", os.O_WRONLY | os.O_APPEND)
    os.write(out, f"{os.getuid()} {what}\n".encode())
    os.close(out)
def keep(word):
    out = os.open(kept, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    os.write(out, json.dumps(dict(tokens=dict(refresh_token=word))).encode())
    os.close(out)
if words == ["--version"]:
    print("codex-cli 99.0.0")
elif words == ["login", "status"]:
    note("status")
    there = kept.exists() and json.loads(kept.read_text())
    print("Logged in using ChatGPT" if there else "Not logged in", file=sys.stderr)
    raise SystemExit(0 if there else 1)
elif words in (["login", "--device-auth"], ["login"]):
    note("login")
    keep("synthetic-first")
elif "app-server" in words and "--out" not in words:
    for line in sys.stdin:
        ask = json.loads(line)
        if "id" not in ask:
            continue
        said = {}
        if ask["method"].startswith("account/"):
            note(ask["method"])
            json.loads(kept.read_text())
        if ask["method"] == "account/read":
            said = dict(account=dict(type="chatgpt", email="codex@acme.example", planType="pro"), requiresOpenaiAuth=True)
        if ask["method"] == "account/rateLimits/read":
            keep("synthetic-renewed")
            now = int(time.time())
            said = dict(rateLimits=dict(limitId="codex", planType="pro",
                                        primary=dict(usedPercent=12, windowDurationMins=300, resetsAt=now + 3600),
                                        secondary=dict(usedPercent=37, windowDurationMins=10080, resetsAt=now + 3 * 86400)))
        print(json.dumps(dict(id=ask["id"], result=said)), flush=True)
else:
    raise SystemExit(2)
"""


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
    """A person's chat on Pi has a copy of the agent's folder, and nothing but the copy. On Claude it has the computer's sign-in."""
    with image(suite) as bench:
        for name in ("stay", "back"):
            bench.script(name, "id -u; echo $HOME; cat AGENTS.md; echo mine > mine.txt; pwd\n")
        bench.script("chat", f"id -u; pwd; cat AGENTS.md; echo mine > mine.txt\nset -- {HOME}/workspace/bot-demo\n" + REACH)
        bench.start()
        done = bench.ended(bench.send("chat", extra=dict(personal=True), **PI))
        assert done["outcome"] == "completed", done
        row = journal(bench, "chat")
        user, place, *rest = row["out"].splitlines()
        assert FIRST <= int(user) <= LAST and not place.startswith(f"{HOME}/workspace") and rest == ["Synthetic."], row

        def shared(name, **config):
            done = bench.ended(bench.send(name, extra=dict(personal=True), **config))
            assert done["outcome"] == "completed", done
            row = journal(bench, name)
            *said, place = row["out"].splitlines()
            assert said == [str(SHARED), HOME, "Synthetic."] and not place.startswith(f"{HOME}/workspace"), row
            eventually(lambda: not bench.there(place[len(HOME) + 1:]), 30, "the end of the copy")

        # That it could go on with Pi changes nothing until it does.
        shared("stay", fallback=OWN_PI)
        bench.halt()
        (bench.root / "bin/pi").unlink()
        bench.start()
        shared("back", **PI, fallback=bench.setup())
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


def model_keys(suite):
    """The keys of the computer and of the company are closed to every agent, and a turn on Claude still has its own."""
    with image(suite) as bench:
        secrets = f"{HOME}/workspace/secrets"
        keyed(bench, bench.volume / "workspace/secrets")
        for name in ("claude", "pi", "tico"):
            bench.script(name, REACH_KEYS.replace("SECRETS", secrets))
        bench.start()
        bench.wait(lambda: all(bench.there(f"workspace/secrets/{name}") for name in KEY_FILES), 60, "the keys")
        for name, config in (("claude", {}), ("pi", PI), ("tico", TICO)):
            assert bench.ended(bench.send(name, bot="other", **config))["outcome"] == "completed"
            row = journal(bench, name)
            assert row["code"] == 0, row
            *reached, key = row["out"].splitlines()
            holds(not reached, f"a turn on {name} {reached}")
            assert key == (f"key={KEY}" if name == "claude" else "key=none"), f"{name} has the wrong key"
        assert KEY not in bench.said()
        root_call(*CLOSED, bench.volume / "workspace/secrets/new")
        bench.halt()


def signing(bench, profile, ready=lambda: True):
    """A hub that asks for a sign-in to Codex and then for its limits. What it was told, and what Codex notes."""
    notes = bench.root / "notes/codex"
    notes.touch()
    notes.chmod(0o666)
    (bench.root / "bin/codex").write_text(CODEX.replace("NOTES", str(notes)))
    (bench.root / "bin/codex").chmod(0o755)
    answer, states, ended, read = bench.answer, [], [], []

    def asked(path, body, token):
        if path == "runner-logins":
            over = not ready() or states and states[-1] in ("signed_in", "failed")
            return 200, dict(logins=[] if over else [dict(id="l1", kind="sign_in", runtime="codex")])
        if path == "runner-logins/l1/report":
            states.append(body["state"])
            ended.append(time.monotonic())
            return 200, dict(state=body["state"])
        if path == "runner-subscription-refreshes":
            # A reading is refused while the sign-in is still being put away.
            wanted = states and states[-1] == "signed_in" and time.monotonic() > ended[-1] + 3 and not read
            return 200, dict(refreshes=[dict(id="r1", profile=profile, runtime="codex")] if wanted else [])
        if path == "runner-subscription-refreshes/r1/report":
            read.append(body)
            return 200, {}
        return answer(path, body, token)

    bench.answer = asked
    return states, read, notes


def sign_in(suite):
    """A login that a person starts in Tico, and its renewal, stay the agents' to use."""
    with image(suite) as bench:
        path = bench.volume / "runner.json"
        config = json.loads(root_call("cat", path).stdout)
        config.update(default_profile="own", profiles=dict(own=dict(dir="", share_operator=True)))
        root_call("tee", path, input=json.dumps(config))
        states, read, notes = signing(bench, "own")
        bench.script("look", "cat ~/.codex/auth.json\ntrue\n")
        bench.start()
        bench.wait(lambda: read, 120, "the sign-in and the reading of its limits")
        assert states[-1] == "signed_in", states
        assert bench.ended(bench.send("look"))["outcome"] == "completed"
        holds("synthetic-renewed" in journal(bench, "look")["out"], "the agents cannot read the login that was made for them")
        assert read[0]["state"] == "succeeded", read
        # The check after it asks for the account and its limits.
        bench.wait(lambda: notes.read_text().count("account/rateLimits/read") > 1, 60, "the check of the login")
        users = {line.split()[0] for line in notes.read_text().splitlines()}
        assert users == {str(SHARED)}, notes.read_text()
        bench.halt()


def profile(suite):
    """The logins of a profile that a person adds in the container are the agents', and its folder stays the runner's."""
    with image(suite) as bench:
        added = []
        states, read, notes = signing(bench, "team", lambda: added)
        # Only the runner's user may replace its registration, because the folder is sticky and root has no FOWNER here.
        command = lambda user, *words: call("docker", "exec", "--user", user, NAME, bench.runner, "--config", f"{HOME}/runner.json", "profile", *words)
        bench.script("look", 'cat "$HOME/../codex/auth.json"\ntrue\n')
        bench.start()
        bench.wait(lambda: bench.beats, 120, "the runner")
        command(RUNNER, "add", "team")
        added.append(True)
        bench.wait(lambda: read, 120, "the sign-in and the reading of its limits")
        assert states[-1] == "signed_in", states
        assert bench.ended(bench.send("look"))["outcome"] == "completed"
        holds("synthetic-" in journal(bench, "look")["out"], "the agents cannot read the login that was made for them")
        # The person signs in again in the container, as root.
        command(0, "login", "team", "codex")
        rows = [line.split() for line in notes.read_text().splitlines()]
        assert [row[1] for row in rows].count("login") == 2 and {row[0] for row in rows} == {str(SHARED)}, rows
        for place, who in (("profiles", f"{RUNNER} 711"), ("profiles/team", f"{RUNNER} 711"),
                           ("profiles/team/codex", f"{SHARED} 700"), ("profiles/team/claude", f"{SHARED} 700")):
            found = root_call("stat", "-c", "%u %a", bench.volume / place).stdout.strip()
            assert found == who, (place, found)
        for home in ("codex", "claude"):
            assert bench.owned(f"profiles/team/{home}") == {str(SHARED)}, home
        bench.halt()


# A `claude` that notes who asks it for its models. It is signed in where it can read its login.
OFFERING = r"""#!/usr/bin/env -S python3 -I
import json, os, sys
from pathlib import Path
words, signed = sys.argv[1:], False
try:
    signed = (Path.home() / "login").read_text() == "synthetic"
except OSError:
    pass
if words == ["--version"]:
    print("99.0.0 (Claude Code)")
elif words[:2] == ["auth", "status"]:
    print(json.dumps(dict(loggedIn=signed, authMethod="claude.ai" if signed else "none", apiProvider="firstParty")))
    raise SystemExit(0 if signed else 1)
elif "stream-json" in words:
    ask = json.loads(sys.stdin.readline())
    out = os.open("NOTES", os.O_WRONLY | os.O_APPEND)
    os.write(out, f"{os.getuid()} {len(os.listdir())} {os.getcwd()}\n".encode())
    os.close(out)
    rows = [dict(value="nova", resolvedModel="claude-nova-9", displayName="Nova 9", supportedEffortLevels=["low", "high"])]
    print(json.dumps(dict(type="control_response", response=dict(
        subtype="success", request_id=ask["request_id"], response=dict(models=rows if signed else [])))), flush=True)
else:
    raise SystemExit(2)
"""


def model_list(suite):
    """Claude is asked for its models as the agents' user, who alone can read the login of a profile."""
    with image(suite) as bench:
        path, home = bench.volume / "runner.json", bench.volume / "profiles/team/claude"
        config = json.loads(root_call("cat", path).stdout)
        config.update(default_profile="team", profiles=dict(team=dict(dir=f"{HOME}/profiles/team")))
        root_call("tee", path, input=json.dumps(config))
        root_call("mkdir", "-p", home, home.with_name("codex"))
        root_call("tee", home / "login", input="synthetic")
        root_call("chmod", "0600", home / "login")
        # Like the rest of a volume of an older image. Without FOWNER the image cannot move what is root's.
        root_call("chown", "-R", f"{RUNNER}:{GROUP}", bench.volume / "profiles")
        notes = bench.root / "notes/claude"
        notes.touch()
        notes.chmod(0o666)
        (bench.root / "bin/claude").write_text(OFFERING.replace("NOTES", str(notes)))
        (bench.root / "bin/claude").chmod(0o755)
        answer = bench.answer
        bench.answer = lambda path, body, token: (200, dict(readiness_listed_models=True)) if path == "config" else answer(path, body, token)
        bench.start()
        bench.wait(lambda: notes.read_text().endswith("\n"), 120, "the question for the models")
        user, entries, place = notes.read_text().splitlines()[0].split(" ", 2)
        holds(user == str(SHARED), f"user {user} was started to ask for the models")
        assert entries == "0", "the question was not asked in an empty folder"
        bench.wait(lambda: any("claude-nova-9" in json.dumps(beat) for beat in bench.beats), 60, "the models in the report")
        assert call("docker", "exec", NAME, "test", "-e", place, check=False).returncode == 1, "the folder of the question is left"
        bench.halt()


SKILL = "# How to look at a synthetic anvil\n"


def skilled(bench):
    """A hub that has one skill for every turn."""
    files, answer = [dict(content=SKILL, path="SKILL.md")], bench.answer
    sha = hashlib.sha256(json.dumps(files, separators=(",", ":")).encode()).hexdigest()

    def listing(path, body, token):
        if path.startswith("attempts/") and path.endswith("/skills"):
            return 200, dict(skills=[dict(name="anvil", sha256=sha)])
        if path == f"skills/bundles/{sha}":
            return 200, dict(files=files)
        if path.endswith("/skills/receipt"):
            return 200, {}
        return answer(path, body, token)

    bench.answer = listing


def chat_hop(suite):
    """Once a person's chat goes on with Pi, no other agent reads its copy, which goes with the turn."""
    with image(suite) as bench:
        bench.script("chat", f"here=$PWD; id -u; pwd; cat AGENTS.md; echo mine > mine.txt\nset -- {HOME}/workspace/bot-demo\n" + REACH +
                     "echo $here > @/notes/copy; chmod 644 @/notes/copy\nwhile [ ! -e @/notes/release ]; do sleep .1; done\n")
        bench.script("look", 'read -r copy < @/notes/copy; cat "$copy/mine.txt" 2>/dev/null; ls "$copy" 2>/dev/null\ntrue\n')
        bench.start()
        chat = bench.send("chat", extra=dict(personal=True), runtime="codex", harness="codex", model="gpt-test", fallback=OWN_PI)
        note = bench.root / "notes/copy"
        bench.wait(lambda: (note.exists() and note.read_text().strip()) or chat in bench.completions, 120, "the chat on Pi")
        assert note.exists(), bench.completions[chat]
        copy = note.read_text().strip()
        assert copy.startswith(HOME) and bench.there(f"{copy[len(HOME) + 1:]}/mine.txt"), copy
        assert bench.ended(bench.send("look", bot="other"))["outcome"] == "completed"
        said = journal(bench, "look")["out"]
        holds(not said, f"another agent reads a person's chat: {said.split()}")
        (bench.root / "notes/release").write_text("0")
        done = bench.ended(chat)
        assert done["outcome"] == "completed", done
        user, _, *rest = journal(bench, "chat")["out"].splitlines()
        assert FIRST <= int(user) <= LAST and rest == ["Synthetic."], journal(bench, "chat")
        eventually(lambda: not bench.there(copy[len(HOME) + 1:]), 30, "the end of the copy")
        assert not root_call("find", bench.volume / "state-live-1/hand-over", "-type", "f").stdout
        bench.halt()


def fallback(suite):
    """A turn whose own command is missing goes on with Tico's model as the other user."""
    with image(suite) as bench:
        skilled(bench)
        bench.script("hop", WHO + WORK.replace("WORD", "hop") + "set +e\n"
                     "place=$(tr '\\0' '\\n' < /proc/$PPID/cmdline | grep skill-sessions); cat \"$place/anvil/SKILL.md\"\n")
        bench.start()
        done = bench.ended(bench.send("hop", runtime="codex", harness="codex", model="gpt-test",
                                      fallback=TICO))
        assert done["outcome"] == "completed", done
        said, reached = lines(bench, "hop")
        assert not reached and FIRST <= int(said["uid"]) <= LAST and said["commit"] == "0", (said, reached)
        assert SKILL.strip() in journal(bench, "hop")["out"], "the skills did not move with the turn"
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
        assert bench.owned("state-live-1/mirrors/acme__live.git") == {str(RUNNER)}
        assert not list((bench.volume / "workspace/repos").glob(".mirror-*.bundle"))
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


def installed(suite):
    """An AI command is installed by a user that is no agent, whatever an agent wrote in the home folder, and none can change it."""
    with image(suite) as bench:
        npm, tools = bench.root / "bin/npm", bench.volume / "tools"
        npm.write_text(STAND_IN_NPM.replace("@", str(bench.root)))
        npm.chmod(0o755)
        bench.more["TICO_TOOLS_DIR"] = f"{HOME}/tools"
        bench.script("plant", 'echo "registry=http://planted.invalid/" > "$HOME/.npmrc"\n')
        for name in ("change", "change-pi"):
            bench.script(name, CHANGE.replace("TOOLS", f"{HOME}/tools"))
        bench.start()
        assert bench.ended(bench.send("plant"))["outcome"] == "completed"
        assert journal(bench, "plant")["code"] == 0 and bench.there(".npmrc"), journal(bench, "plant")
        bench.halt()
        turn, codex = bench.setup(), dict(runtime="codex", harness="codex", model="gpt-5.6")
        bench.setup = lambda: codex
        bench.start()
        there = lambda: root_call("test", "-L", tools / "bin/codex", check=False).returncode == 0
        bench.wait(lambda: there() or RUNNER in npm_users(bench), 200, "the install")
        holds(RUNNER not in npm_users(bench), "npm has the runner's rights")
        assert len(npm_users(bench)) == 1 and FIRST <= min(npm_users(bench)) <= LAST, npm_users(bench)
        read = "".join(path.read_text() for path in (bench.root / "notes").glob("npmrc-*"))
        assert "planted" not in read, read
        for name, config in (("change", turn), ("change-pi", PI)):
            done = bench.ended(bench.send(name, **config))
            assert done["outcome"] == "completed", done
            row = journal(bench, name)
            assert row["code"] == 0 and not row["out"], row
        open_to_others = root_call("find", tools, "!", "-type", "l", "(", "!", "-uid", RUNNER, "-o", "-perm", "/022", ")").stdout.split()
        assert not open_to_others, open_to_others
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
    attacks = [pi_key, model_keys, sign_in, profile, model_list, chat_hop, checkouts, base_owner, base_busy, tree_busy, sweep_busy, desk_crowd, desk_questions, installed]
    if "--unprotected" in sys.argv:
        Suite(sys.argv[1], None).run(*map(expect_reached, attacks))
    else:
        Suite(sys.argv[1], None).run(users, key, *attacks, personal, fallback, built_in, killed)
