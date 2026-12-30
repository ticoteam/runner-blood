"""This runner in Tico's own Docker image, started by that image's entry point.

    python3 tests/real_image.py RUNNER IMAGE

The image's bots share one user. A turn on one of Tico's own models has a user
of its own, may work in its bot's checkout, and leaves it to the others."""
from contextlib import contextmanager
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time

from real_os import Suite, call, eventually, hosted, root_call
from real_os_bots import BOTS, FIRST, GATEWAY_KEY, LAST, Bots, journal, owned

NAME, HOME = "tico-real-image", "/home/runner"
RUNNER, SHARED, GROUP = 10002, 10003, 10002
CAPS = ("CHOWN", "DAC_OVERRIDE", "KILL", "SETGID", "SETUID")
TICO = dict(model="tico-medium-1.0")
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


class Image(Bots):
    """A container with the settings of Tico's compose file, and its volume."""

    def __init__(self, runner, root):
        super().__init__(runner, root)
        self.image = sys.argv[2]
        pi = (root / "bin/pi").read_text().split("\n", 1)[1]
        (root / "bin/pi").write_text("#!/usr/bin/env -S python3 -I\n" + pi)
        self.volume = root / "home"
        (self.volume / "workspace").mkdir(parents=True)
        (self.volume / "runner.json").write_text(json.dumps(dict(
            runner_id="live-1", token="synthetic-runner-token", url=self.url, projects_dir=f"{HOME}/workspace", claim_work=True,
            self_update=False)))
        for bot in BOTS:
            folder = self.volume / f"workspace/bot-{bot}"
            call("git", "init", "--quiet", "--initial-branch=main", folder)
            (folder / "AGENTS.md").write_text("Synthetic.\n")
            call("git", "-C", folder, "add", "-A")
            call("git", "-C", folder, "-c", "user.name=T", "-c", "user.email=t.invalid", "commit", "--quiet", "-m", "first")
        # A volume of an older image: everything is its one user's.
        root_call("chown", "-R", f"{RUNNER}:{GROUP}", self.volume)
        root_call("chmod", "0600", self.volume / "runner.json")

    def answer(self, path, body, token):
        if path == "runners/assignments":
            return 200, [dict(bot=bot, runner_id="live-1", config=self.setup()) for bot in BOTS]
        return super().answer(path, body, token)

    def start(self):
        path = f"{self.root}/bin:/opt/tico/.venv/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
        words = ["docker", "run", "--rm", "--init", "--name", NAME, "--network", "host", "--user", "0", "--cap-drop", "ALL",
                 *(word for cap in CAPS for word in ("--cap-add", cap)), "--security-opt", "no-new-privileges:true",
                 "--env", f"PATH={path}", "--env", f"TICO_RUNNER_BIN={self.runner}", "--env", "TICO_SIDE_JOBS=0",
                 "--volume", f"{self.root}:{self.root}", "--volume", f"{self.volume}:{HOME}", self.image, "run"]
        with self.log.open("a") as log:
            self.process = subprocess.Popen(words, stdout=log, stderr=log)

    def halt(self, how="TERM"):
        call("docker", "kill", f"--signal={how}", NAME, check=False)
        code = self.process.wait(90)
        self.process = None
        assert how != "TERM" or code in (0, 143), f"the container stopped with {code}"

    def owners(self, bot):
        return set(root_call("find", self.volume / f"workspace/bot-{bot}", "-printf", "%U\n").stdout.split())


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
        call("docker", "rm", "--force", NAME, check=False)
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
        for name in ("plain", "after"):
            bench.script(name, WHO + WORK.replace("WORD", name))
        bench.script("own", WHO + WORK.replace("WORD", "own") + 'set -- "$TICOAI_GATEWAY_URL" "$TICOAI_GATEWAY_KEY"\n' + CALL + "env\n")
        bench.start()
        for name, config in (("plain", {}), ("own", TICO), ("after", {})):
            done = bench.ended(bench.send(name, **config))
            assert done["outcome"] == "completed", done
            said, reached = lines(bench, name)
            assert not reached, f"{name} {reached}"
            assert said["gid"] == str(GROUP) and int(said["caps"], 16) == 0 and said["commit"] == "0", said
            if config:
                assert FIRST <= int(said["uid"]) <= LAST and said["home"] != HOME and said["http"] == "200", said
                assert GATEWAY_KEY not in journal(bench, name)["out"]
            else:
                assert said["uid"] == str(SHARED) and said["home"] == HOME, said
            assert bench.owners("demo") == {str(SHARED)}, f"after {name} the checkout belongs to {bench.owners('demo')}"
        assert bench.models == [GATEWAY_KEY]
        log = root_call("git", "-c", "safe.directory=*", "-C", bench.volume / "workspace/bot-demo", "log", "--format=%s").stdout.split()
        assert log[:3] == ["after", "own", "plain"], log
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


def fallback(suite):
    """A turn whose own command is missing goes on with Tico's model as the other user."""
    with image(suite) as bench:
        bench.script("hop", WHO + WORK.replace("WORD", "hop"))
        bench.start()
        done = bench.ended(bench.send("hop", runtime="codex", harness="codex", model="gpt-test",
                                      fallback=dict(harness="pi", runtime="pi", **TICO)))
        assert done["outcome"] == "completed", done
        said, reached = lines(bench, "hop")
        assert not reached and FIRST <= int(said["uid"]) <= LAST and said["commit"] == "0", (said, reached)
        assert bench.owners("demo") == {str(SHARED)}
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
    Suite(sys.argv[1], None).run(users, key, fallback, killed)
