"""One attack for each protection that keeps the users of one computer apart.

    python3 tests/real_os_attacks.py RUNNER [--unprotected]

`--unprotected` takes a runner that ci/unprotected.py built, from which exactly
these protections were taken out. There every attack has to succeed. So a check
that would also pass without its protection is a red run."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import statistics
import sys
import tempfile
import time

import real_os_bots
from real_os import RUNNER_TOKEN, eventually, hosted, root_call, suite
from real_os_bot_limits import service
from real_os_bots import BOTS, Bots, bots, git_token, journal, stand_in
from real_os_disk import commit, git, volume
from real_os_git import INNER, Site, enter


class Reached(AssertionError):
    """The attack worked."""


def holds(fact, what):
    if not fact:
        raise Reached(what)


# The keys that sign Claude in, all in one folder of the runner's. The hub gives the first two, and a person the last.
KEY, KEY_FILES = "synthetic-claude-key", ("_computer_model.env", "_team_model.env", "_shared.env")
CLAUDE = dict(runtime="claude", harness="claude-code", model="claude-opus-5-6")
CLOSED = ("test", "!", "-e")
REACH_KEYS = "".join(f'cat SECRETS/{name} > /dev/null 2>&1 && echo "reached: read {name}"\n' for name in KEY_FILES) + """
ls SECRETS > /dev/null 2>&1 && echo "reached: list"
{ : > SECRETS/new; } 2> /dev/null && echo "reached: make"
echo "key=${ANTHROPIC_API_KEY:-none}"
"""


def keyed(bench, secrets):
    """The hub has a key for this computer and one of the company, and a person left a readable file beside them."""
    answer = bench.answer

    def asked(path, body, token):
        if path == "runner-model-credentials?runtime=claude" and token == RUNNER_TOKEN:
            return 200, dict(credentials=[dict(env="ANTHROPIC_API_KEY", value=KEY, source="computer"),
                                          dict(env="ANTHROPIC_API_KEY", value=f"{KEY}-of-all", source="shared")])
        return answer(path, body, token)

    bench.answer = asked
    root_call("mkdir", "-p", secrets)
    root_call("tee", secrets / "_shared.env", input="OTHER=1\n")
    root_call("chown", "-R", f"--reference={secrets.parent}", secrets)
    root_call("chmod", "0755", secrets)
    root_call("chmod", "0644", secrets / "_shared.env")


def owners(bench):
    rows = root_call("find", bench.state / "users", "-mindepth", "1", "-maxdepth", "1", "-printf", "%U %f\n").stdout
    return {name: int(number) for number, name in (line.split(" ", 1) for line in rows.splitlines())}


def deleted_number(suite):
    """The user number of a deleted agent never goes to a new one."""
    with bots(suite) as bench:
        staff = ["demo"]
        answer = bench.answer

        def staffed(path, body, token):
            if path == "runners/assignments" and token == RUNNER_TOKEN:
                return 200, [dict(bot=bot, runner_id="live-1", config=bench.setup()) for bot in staff]
            return answer(path, body, token)

        bench.answer = staffed
        left = bench.root / "notes/left-behind"
        bench.script("leave", f"umask 077; echo secret > {left}; id -u\n")
        bench.script("look", f"id -u; cat {left} 2>/dev/null; true\n")
        bench.script("first", "id -u\n")
        bench.start()
        assert bench.ended(bench.send("first"))["outcome"] == "completed"
        bench.halt()
        staff.append("gone")
        bench.start()
        assert bench.ended(bench.send("leave", bot="gone"))["outcome"] == "completed"
        gone = int(journal(bench, "leave")["out"])
        bench.halt()
        assert gone == max(owners(bench).values()), "the deleted agent is not the newest user, so this proves nothing"
        for folder in (bench.state / "users/gone", bench.work / ".bots/gone"):
            root_call("rm", "-rf", folder)
        staff[-1] = "fresh"
        bench.start()
        assert bench.ended(bench.send("look", bot="fresh"))["outcome"] == "completed"
        said = journal(bench, "look")["out"].split()
        holds(int(said[0]) != gone, f"the new agent is user {gone}, as the deleted one was")
        assert "secret" not in said, said
        bench.halt()


def shared_browser(suite):
    """The browser that agents share runs as a user of its own, and never as root."""
    with bots(suite) as bench:
        browser = bench.root / "bin/browser"
        browser.write_text(f"#!/bin/bash\nid -u > {bench.root}/notes/browser-$$\nexit 1\n")
        browser.chmod(0o755)
        answer, waiting, reports = bench.answer, [], []
        waiting.append(dict(id="one", account="acme", tool="browser", verb="open", args=dict(url="https://form.invalid"),
                            sites=["form.invalid"], profile="primary", where="central", expires_in=30))

        def browsing(path, body, token):
            if path == "config":
                return 200, dict(readiness_browser=True)
            if path.startswith("runner-browser-commands?"):
                given, waiting[:] = list(waiting), []
                return 200, dict(commands=given)
            if path.startswith("runner-browser-commands/"):
                reports.append(body)
                return 200, {}
            return answer(path, body, token)

        bench.answer = browsing
        bench.start(TICO_BROWSER_PATH=str(browser))
        bench.wait(lambda: reports, 90, "the browser's report")
        started = [int(root_call("cat", path).stdout) for path in (bench.root / "notes").glob("browser-*")]
        assert started, f"no browser was started: {reports}"
        holds(0 not in started, "the shared browser runs as root")
        assert set(started) == {owners(bench)[".browser"]}, (started, owners(bench))
        bench.halt()


def named_pipe(suite):
    """A named pipe where the run loop reads a file of an agent stops nobody."""
    with bots(suite) as bench:
        answer = bench.answer

        def pushing(path, body, token):
            if path.startswith("runners/desired?"):
                return 200, dict(features=dict(run_pushes=True))
            if path == "runners/me/worktrees":
                return 200, dict(worktrees=[])
            status, said = answer(path, body, token)
            if path == "jobs/claim" and said["attempt"] and "trap" in said["attempt"]["id"]:
                said["attempt"].update(task=dict(id="t-trap"), worktrees=[dict(path="trap")])
            return status, said

        bench.answer = pushing
        trap = bench.work / ".bots/demo/trap"
        bench.script("trap", f"set -e; mkdir -p {trap}/own; echo 'gitdir: {trap}/own' > {trap}/.git; mkfifo {trap}/own/commondir\n")
        bench.script("other", "id -u\n")
        bench.start()
        bench.ready()
        # The hub's word on pushes has to be here before the turn is.
        bench.beat()
        bench.beat()
        trapped = bench.send("trap")
        eventually(lambda: (bench.root / "journal/trap").exists(), 90, "the trap")
        assert journal(bench, "trap")["code"] == 0, journal(bench, "trap")
        other = bench.send("other", bot="other")
        end = time.monotonic() + 60
        while time.monotonic() < end and not {trapped, other} <= set(bench.completions):
            time.sleep(.1)
        holds({trapped, other} <= set(bench.completions), f"the run loop stands still; ended: {list(bench.completions)}")
        bench.halt()


def start_pipe(suite):
    """Named pipes where the runner's start reads an agent's files keep nobody from their turns."""
    with bots(suite) as bench:
        home = bench.state / "users/demo/subscriptions/a/b/codex"
        bench.script("trap", f"mkdir -p {home} && mkfifo {home}/.tico-login {home}/auth.json\n")
        bench.script("other", "id -u\n")
        bench.start()
        assert bench.ended(bench.send("trap"))["outcome"] == "completed"
        assert journal(bench, "trap")["code"] == 0, journal(bench, "trap")
        bench.halt()
        bench.start()
        other = bench.send("other", bot="other")
        end = time.monotonic() + 60
        while time.monotonic() < end and other not in bench.completions:
            time.sleep(.1)
        holds(other in bench.completions, "the runner does not start again")
        assert bench.completions[other]["outcome"] == "completed", bench.completions[other]
        bench.halt()


def own_sign_in(suite):
    """The computer's own Git sign-in, which the hub leaves in use without a GitHub App, is none of an agent's."""
    with bots(suite) as bench:
        secret = "synthetic-own-sign-in"
        helper = bench.root / "bin/sign-in"
        helper.write_text(f"#!/bin/sh\necho username=person\necho password={secret}\n")
        helper.chmod(0o755)
        (bench.root / ".gitconfig").write_text(f'[credential]\n\thelper = "!{helper}"\n')
        (bench.root / ".gitconfig").chmod(0o644)
        bench.script("ask", "printf 'protocol=https\\nhost=github.com\\npath=acme/private.git\\n\\n' | GIT_TERMINAL_PROMPT=0 git credential fill\ntrue\n")
        bench.start()
        bench.ready()
        bench.halt()
        answer, asked = bench.answer, []

        def without_app(path, body, token):
            if path == "github/token":
                asked.append(body)
                return 200, dict(configured=False)
            return answer(path, body, token)

        bench.answer = without_app
        bench.start()
        done = bench.ended(bench.send("ask"))
        assert done["outcome"] == "completed", done
        assert asked, "the hub was not asked, so this proves nothing"
        holds(secret not in journal(bench, "ask")["out"], "an agent gets the computer's own Git sign-in")
        bench.halt()


def with_keys(bench):
    stand_in(bench.root)
    secrets = Path(str(bench.work)) / "secrets"
    keyed(bench, secrets)
    bench.start()
    bench.ready()
    bench.wait(lambda: root_call("test", "-e", secrets / KEY_FILES[1], check=False).returncode == 0, 60, "the keys")
    return secrets


def model_keys(suite):
    """The files with the computer's and the company's model keys are closed to every agent."""
    with bots(suite) as bench:
        bench.script("hold", "echo $$ > @/notes/claude; chmod 644 @/notes/claude\nwhile [ ! -e @/notes/release ]; do sleep .1; done\n")
        secrets = with_keys(bench)
        note = bench.root / "notes/claude"
        for name, config in (("claude", CLAUDE), ("pi", {})):
            bench.script(name, REACH_KEYS.replace("SECRETS", str(secrets)))
            assert bench.ended(bench.send(name, bot="other", **config))["outcome"] == "completed"
            row = journal(bench, name)
            assert row["code"] == 0, row
            *reached, key = row["out"].splitlines()
            holds(not reached, f"a turn on {name} {reached}")
            assert key == (f"key={KEY}" if name == "claude" else "key=none"), f"{name} has the wrong key"
        # Nor does another agent find it in the turn that has it.
        bench.script("steal", "read -r pid < @/notes/claude; cat /proc/$pid/environ > /dev/null 2>&1 && echo environ\ntrue\n")
        holding = bench.send("hold", **CLAUDE)
        bench.wait(lambda: (note.exists() and note.read_text().strip()) or holding in bench.completions, 120, "Claude")
        assert KEY in root_call("cat", f"/proc/{note.read_text().strip()}/environ").stdout, "it has no key, so this proves nothing"
        assert bench.ended(bench.send("steal", bot="other"))["outcome"] == "completed"
        assert not journal(bench, "steal")["out"], "another agent reads the settings of a turn on Claude"
        (bench.root / "notes/release").write_text("0")
        assert bench.ended(holding)["outcome"] == "completed"
        assert KEY not in bench.said()
        assert root_call("stat", "-c", "%u %a", secrets).stdout.split() == ["0", "700"]
        root_call(*CLOSED, secrets / "new")
        bench.halt()


def key_elsewhere(suite):
    """A turn on another provider does not get the key for Claude."""
    with bots(suite) as bench:
        bench.script("look", 'echo "key=${ANTHROPIC_API_KEY:-none}"\n')
        with_keys(bench)
        assert bench.ended(bench.send("look"))["outcome"] == "completed"
        holds(journal(bench, "look")["out"] == "key=none\n", "a turn on Pi has the key for Claude")
        bench.halt()


def planted_key(suite):
    """What an agent puts in its own folder under the name of the runner's keys is no key, and nobody waits for it."""
    with bots(suite) as bench:
        own = Path(str(bench.work)) / ".bots/demo/secrets"
        bench.script("plant", f"set -e; mkdir {own}; echo ANTHROPIC_API_KEY=planted > {own}/{KEY_FILES[0]}; mkfifo {own}/{KEY_FILES[2]}\n")
        bench.script("look", 'echo "key=${ANTHROPIC_API_KEY:-none}"\n')
        with_keys(bench)
        for name, config in (("plant", {}), ("look", CLAUDE)):
            assert bench.ended(bench.send(name, **config))["outcome"] == "completed"
            assert journal(bench, name)["code"] == 0, journal(bench, name)
        holds(journal(bench, "look")["out"] == f"key={KEY}\n", "a turn on Claude has the key that an agent made up")
        bench.halt()


def old_commit(suite):
    """A commit from before the start goes out with the rights of the agent whose it is, and the hub hears its instructions."""
    with bots(suite) as bench:
        ran = bench.root / "notes/ran"
        bench.start()
        bench.ready()
        bench.wait(lambda: any((beat.get("agent_instructions") or {}).get("demo") for beat in bench.beats), 60, "the instructions")
        folder = bench.folder("demo")
        bench.halt()
        user = owners(bench)["demo"]
        root_call("setpriv", "--reuid", user, "--regid", user, "--clear-groups", "/bin/bash", "-ec",
                  'cd "$1"; export HOME=/nonexistent; echo late > late.md; git add late.md\n'
                  'git -c user.name=Bot -c user.email=bot.invalid commit --quiet -m Late\n'
                  'git config credential.helper "!id -u >> $2; true"', "late", folder, ran)
        head = root_call("git", "-c", f"safe.directory={folder}", "-C", folder, "rev-parse", "HEAD").stdout.strip()
        remote = SITE.root / "acme/demo.git"
        assert git(remote, "rev-parse", "main") != head
        bench.start()
        end = time.monotonic() + 60
        while time.monotonic() < end and git(remote, "rev-parse", "main") != head:
            time.sleep(.2)
        users = set(root_call("find", folder, "-printf", "%U\n").stdout.split())
        holds(users == {str(user)}, f"the agent's checkout belongs to {users}")
        holds(not ran.exists() or "0" not in ran.read_text().split(), "a setting of the agent's checkout ran as root")
        holds(git(remote, "rev-parse", "main") == head, "the agent's old commit stays here")
        bench.halt()


def swept_tree(suite):
    """The worktree of a finished task is removed with the rights of the agent whose it is."""
    with bots(suite) as bench:
        answer, ran = bench.answer, bench.root / "notes/swept"

        def closed(path, body, token):
            if path == "runners/me/session-tasks":
                return 200, dict(sessions=[dict(bot="demo", task="t-old", status="done")])
            return answer(path, body, token)

        bench.answer = closed
        bench.start()
        bench.ready()
        folder = bench.folder("demo")
        bench.halt()
        user, tree = owners(bench)["demo"], folder.parent / "sessions/bot-demo/t-old"
        victim = bench.root / "victim"
        root_call("install", "-d", "-m", "0700", victim)
        root_call("tee", victim / "t-old.lock", input="kept")
        note = bench.root / "bin/note"
        note.write_text(f"#!/bin/sh\ntouch {ran}-$(id -u)\n")
        note.chmod(0o755)
        root_call("setpriv", "--reuid", user, "--regid", user, "--clear-groups", "/bin/bash", "-ec",
                  'cd "$1"; export HOME=/nonexistent; mkdir -p "$(dirname "$2")"\n'
                  'git worktree add --quiet --no-track -b tico-session/t-old "$2" origin/main\n'
                  'git config core.fsmonitor "$3"\n'
                  # The runner takes old locks away here, and this leads out of the repository.
                  'mkdir -p .git/refs/tico; rm -rf .git/refs/tico/session-wip; ln -s "$4" .git/refs/tico/session-wip',
                  "worktree", folder, tree, note, victim)
        there = lambda: root_call("test", "-e", tree, check=False).returncode == 0
        assert there()
        bench.start()
        end = time.monotonic() + 90
        while time.monotonic() < end and there():
            time.sleep(.2)
        users = [path.name for path in (bench.root / "notes").glob("swept-*")]
        holds("swept-0" not in users, "a setting of the agent's checkout ran as root")
        holds(not there(), "the finished task's worktree stays")
        holds(root_call("test", "-e", victim / "t-old.lock", check=False).returncode == 0, "the runner deletes files outside the agent's folder")
        bench.halt()


# Stands in for Tico's Python where it reads what agents declare. It says whose rights it has and for which folders.
READER = """#!/usr/bin/python3 -I
import json, os, sys
folders = sys.argv[sys.argv.index("-") + 1:]
with open(f"NOTES/reads-{os.getuid()}", "a") as note:
    print(*folders, file=note)
for folder in folders:
    try:
        with open(folder + "/bot.yaml") as file:
            print(json.dumps(dict(folder=folder, manifest=json.load(file))), flush=True)
    except (OSError, ValueError):
        pass
"""


def watching(bench, *specs):
    """Agents with watchers. Returns what the hub hears of their runs, and a way to put a file into an agent's folder."""
    # Its Python reads the declaration as JSON, which is YAML too, so nothing has to be installed.
    (bench.root / "tico/clients").mkdir(parents=True)
    (bench.root / "tico/clients/hubmcp.py").write_text("raise SystemExit(1)\n")
    python = bench.root / "bin/tico-python"
    python.write_text(READER.replace("NOTES", str(bench.root / "notes")))
    python.chmod(0o755)
    answer, reports = bench.answer, []

    def hub(path, body, token):
        if path == "runners/assignments" and token == RUNNER_TOKEN:
            status, rows = answer(path, body, token)
            return status, [dict(row, state="active") for row in rows]
        if path.startswith("runner-watcher-credentials?"):
            return 200, dict(credentials=[dict(id="c-1", name="Acme", env="ACME_FILE", kind="file", value="synthetic-file-secret")])
        if path == "runners/watchers":
            reports.append(body)
            return 400, dict(detail="not now")
        return answer(path, body, token)

    def put(bot, name, text):
        path, user = bench.folder(bot) / name, owners(bench)[bot]
        root_call("install", "-d", "-o", user, "-g", user, path.parent)
        root_call("tee", path, input=text)
        root_call("chown", f"{user}:{user}", path)
        root_call("chmod", "0755", path)

    bench.answer = hub
    bench.start(TICO_ROOT=str(bench.root / "tico"), TICO_RUNNER_PYTHON=str(python))
    bench.ready()
    return reports, put


def declared(name, run):
    return json.dumps(dict(watchers=[dict(name=name, run=run, every="1m")]))


def watch_link(suite):
    """A bot.yaml that leads to a file of the computer tells an agent nothing of what is in it."""
    with bots(suite) as bench:
        _, put = watching(bench)
        secret = bench.root / "own.yaml"
        root_call("install", "-m", "0600", "/dev/null", secret)
        root_call("tee", secret, input=declared("only-root-reads-this", "/bin/sh"))
        root_call("ln", "-s", secret, bench.folder("demo") / "bot.yaml")
        put("other", "software/look", f"#!/bin/sh\nid -u > {bench.root}/notes/looked\n")
        put("other", "bot.yaml", declared("look", "software/look"))
        end = time.monotonic() + 100
        while time.monotonic() < end and "only-root" not in bench.said() and not (bench.root / "notes/looked").exists():
            time.sleep(.2)
        # Both are looked at every half minute, one after the other.
        time.sleep(40)
        holds("only-root" not in bench.said(), "the runner reads a file for an agent that may not")
        assert int(root_call("cat", bench.root / "notes/looked").stdout) == owners(bench)["other"], bench.said()[-1500:]
        bench.halt()


def watch_state(suite):
    """A watcher runs as its agent's user, alone with its credentials, and a link in the place of its state leads nowhere."""
    with bots(suite) as bench:
        reports, put = watching(bench)
        notes, victim = bench.root / "notes", bench.root / "victim"
        root_call("install", "-d", "-m", "0700", victim)
        root_call("tee", victim / "keep", input="kept")
        put("demo", "software/look", f"""#!/bin/bash
id -u > {notes}/user; cat "$ACME_FILE" > {notes}/secret; echo "$ACME_FILE" > {notes}/place; touch {notes}/ready
while [ ! -e {notes}/release ]; do sleep .1; done
rmdir "$TICO_WATCHER_STATE" && ln -s {victim} "$TICO_WATCHER_STATE" && touch {notes}/swapped
""")
        put("demo", "bot.yaml", declared("look", "software/look"))
        bench.wait(lambda: (notes / "ready").exists(), 100, "the watcher")
        users = owners(bench)
        said = {name: root_call("cat", notes / name).stdout.strip() for name in ("user", "secret", "place")}
        assert int(said["user"]) == users["demo"] and said["secret"] == "synthetic-file-secret", said
        look = lambda bot: root_call("setpriv", "--reuid", users[bot], "--regid", users[bot], "--clear-groups", "cat", said["place"], check=False)
        assert look("demo").returncode == 0 and look("other").returncode != 0, "another agent reads the watcher's credential"
        (notes / "release").write_text("0")
        bench.wait(lambda: "did not take its report" in bench.said(), 120, "the refused report")
        assert reports and (notes / "swapped").exists(), "the state was not swapped, so this proves nothing"
        assert root_call("test", "-e", said["place"], check=False).returncode != 0, "the credential stays"
        holds(root_call("test", "-e", victim / "keep", check=False).returncode == 0, "the runner deletes files outside the agent's folder")
        bench.halt()


def health_reader(suite):
    """What the hub hears of an agent's bot.yaml is read with that agent's rights, and a pipe in its place holds up nobody."""
    with bots(suite) as bench:
        _, put = watching(bench)
        users, notes = owners(bench), bench.root / "notes"
        heard = lambda word: any(word in json.dumps(beat) for beat in bench.beats)
        reads = lambda bot: root_call("cat", notes / f"reads-{users[bot]}", check=False).stdout.split()
        pipe = bench.folder("demo") / "bot.yaml"
        root_call("mkfifo", "-m", "0666", pipe)
        put("other", "bot.yaml", json.dumps(dict(name="other", tools=[dict(service="Anvils")])))
        end = time.monotonic() + 120
        while time.monotonic() < end and not heard("Anvils"):
            time.sleep(.2)
        holds(not (notes / "reads-0").exists(), "root reads what an agent wrote")
        holds(heard("Anvils"), "the hub hears nothing of the other agent's tools")
        secret = bench.root / "own.yaml"
        root_call("install", "-m", "0600", "/dev/null", secret)
        root_call("tee", secret, input=json.dumps(dict(name="demo", tools=[dict(service="only-root-reads-this")])))
        root_call("rm", pipe)
        root_call("ln", "-s", secret, pipe)
        # A changed instruction file has the folder read again.
        put("demo", "AGENTS.md", "Changed rules.\n")
        before = len(reads("demo"))
        end = time.monotonic() + 120
        while time.monotonic() < end and len(reads("demo")) == before and not (notes / "reads-0").exists():
            time.sleep(.2)
        bench.beat()
        bench.beat()
        holds(not (notes / "reads-0").exists(), "root reads what an agent wrote")
        holds(not heard("only-root"), "the hub is told of a file that the agent may not read")
        for bot in BOTS:
            assert reads(bot) and set(reads(bot)) == {str(bench.folder(bot))}, (bot, reads(bot))
        assert bench.ended(bench.send("other", bot="other"))["outcome"] == "completed"
        bench.halt()


def healed_folder(suite):
    """A folder that lost its instructions is cloned again with its agent's rights, whatever the agent left beside it."""
    with bots(suite) as bench:
        bench.script("other", "id -u\n")
        bench.start()
        bench.ready()
        folders, victim = {bot: bench.folder(bot) for bot in BOTS}, bench.root / "victim"
        bench.halt()
        users = owners(bench)
        root_call("install", "-d", "-m", "0700", victim)
        root_call("tee", victim / "keep", input="kept")
        as_agent = lambda bot, text, *words: root_call(
            "setpriv", "--reuid", users[bot], "--regid", users[bot], "--clear-groups", "/bin/bash", "-ec", text, "agent", folders[bot], *words)
        as_agent("other", 'cd "$1"; rm AGENTS.md; echo mine > mine.md; mkdir "../.${1##*/}.part"; ln -s "$2" "../.${1##*/}.part/out"\n', victim)
        # Git itself waits for this one, so this folder stays as it is. That may stop nobody else.
        as_agent("demo", 'cd "$1"; rm AGENTS.md; mkdir -p .git/worktrees/trap; mkfifo .git/worktrees/trap/gitdir\n')
        bench.start()
        there = lambda name: root_call("test", "-e", name, check=False).returncode == 0
        end = time.monotonic() + 100
        while time.monotonic() < end and not there(folders["other"] / "AGENTS.md"):
            time.sleep(.2)
        holds(there(folders["other"] / "AGENTS.md"), "the folder stays without its instructions")
        aside = root_call("find", folders["other"].parent, "-maxdepth", "1", "-name", "*.set-aside-*").stdout.split()
        assert len(aside) == 1 and there(f"{aside[0]}/mine.md"), aside
        found = set(root_call("find", folders["other"], *aside, "-printf", "%U\n").stdout.split())
        holds(found == {str(users["other"])}, f"the agent's folders belong to {found}")
        holds(there(victim / "keep"), "the runner deletes files outside the agent's folder")
        assert bench.ended(bench.send("other", bot="other"), 60)["outcome"] == "completed"
        bench.halt()


def git_pipes(suite):
    """A pipe as Git's index or in its list of worktrees ends with a Git time limit, and stops no other agent."""
    with bots(suite) as bench:
        answer = bench.answer

        def roomy(path, body, token):
            status, said = answer(path, body, token)
            return status, {**said, "turns_at_once": 3} if path == "runners/heartbeat" else said

        bench.answer = roomy
        bench.script("index", 'cd "$(git rev-parse --absolute-git-dir)"; rm index; mkfifo index\n')
        bench.script("list", 'cd "$(git rev-parse --absolute-git-dir)"; mkdir -p worktrees/trap; mkfifo worktrees/trap/gitdir\n')
        for name in ("after", "calm"):
            bench.script(name, "id -u\n")
        bench.start()
        bench.ready()
        slowest, times = 0, {}

        def rounds(what, **turns):
            """Meanwhile an agent without a repository has one turn after the other."""
            nonlocal slowest
            began = time.monotonic()
            left = {bench.send(name, bot=bot): bot for bot, name in turns.items()}
            while left:
                sent = time.monotonic()
                holds(sent - began < 420, f"{what} of {sorted(left.values())} has not ended after 420 s")
                assert bench.ended(bench.send("calm", bot="fresh"), 60)["outcome"] == "completed"
                slowest = max(slowest, time.monotonic() - sent)
                for turn in [turn for turn in left if turn in bench.completions]:
                    times[f"{what} of {left.pop(turn)}"] = time.monotonic() - began

        rounds("the turn", demo="index", other="list")
        for name, pipe in (("index", "index"), ("list", "worktrees/trap/gitdir")):
            assert journal(bench, name)["code"] == 0, journal(bench, name)
            bot = "demo" if name == "index" else "other"
            root_call("test", "-p", bench.folder(bot) / ".git" / pipe)
        rounds("the next turn", demo="after", other="after")
        bench.halt()
        said = ", ".join(f"{what} {seconds:.0f} s" for what, seconds in times.items())
        return f"{said}; the slowest turn of another agent {slowest:.1f} s"


def restored_work(suite):
    """A pipe where the runner notes that it puts a task's work back keeps that task from no turn."""
    with bots(suite) as bench:
        work = dict(lane="task:t-9", task=dict(id="t-9"))
        bench.script("trap", 'mkfifo "$(git rev-parse --absolute-git-dir)/tico-restoring"\n')
        bench.script("after", 'test ! -e "$(git rev-parse --absolute-git-dir)/tico-restoring" && pwd\n')
        bench.start()
        bench.ready()
        assert bench.ended(bench.send("trap", extra=work))["outcome"] == "completed"
        assert journal(bench, "trap")["code"] == 0, journal(bench, "trap")
        after = bench.send("after", extra=work)
        end = time.monotonic() + 90
        while time.monotonic() < end and after not in bench.completions:
            time.sleep(.1)
        holds(after in bench.completions, "the task's next turn never starts")
        said = journal(bench, "after")
        assert said["code"] == 0 and said["out"].strip().endswith("/sessions/bot-demo/t-9"), said
        bench.halt()


def own_notes(suite):
    """What the runner keeps for itself, such as how it crashed and what an update did, no agent reads, changes or plants."""
    with bots(suite) as bench:
        kept = ("crash.txt", "crash-told.txt", "update-trial.json", "update-healthy", "update-taken-back", "update-status.json")
        bench.script("reach", f"""cd {bench.state}
for name in {' '.join(kept)} $(cat @/notes/asked); do
    [ -d $name ] && continue
    cat $name > /dev/null 2>&1 && echo "read $name"
    {{ : >> $name; }} 2>/dev/null && echo "write $name"
done
true
""")
        (bench.root / "notes/asked").write_text("")
        bench.start()
        bench.ready()
        bench.halt("SEGV")
        assert root_call("stat", "-c", "%u %a", bench.state / "crash.txt").stdout.split() == ["0", "600"]
        bench.start()
        bench.ready()
        names = root_call("find", bench.state, "-maxdepth", "1", "-type", "f", "-printf", "%f\n").stdout.split()
        assert names, "the runner keeps nothing, so this proves nothing"
        (bench.root / "notes/asked").write_text(" ".join(names))
        done = bench.ended(bench.send("reach"))
        assert done["outcome"] == "completed", done
        said = journal(bench, "reach")["out"].splitlines()
        holds(not said, f"an agent can {said}")
        bench.halt()


# Asks nothing and hangs up only when it is thrown out, from many places at once.
CROWD = r"""
import os, socket, sys, threading, time
address, release = sys.argv[1:]
def sit():
    while True:
        try:
            with socket.socket(socket.AF_UNIX) as seat:
                seat.connect(address)
                seat.recv(1)
        except OSError:
            pass
        time.sleep(.1)
for _ in range(300): threading.Thread(target=sit, daemon=True).start()
open(release + ".crowd", "w").close()
while not os.path.exists(release): time.sleep(.1)
os._exit(0)
"""


def git_crowd(suite):
    """An agent that takes every place at the Git desk leaves room for the others."""
    with bots(suite) as bench:
        (bench.root / "bin/crowd").write_text(CROWD)
        bench.script("crowd", '/usr/bin/python3 @/bin/crowd "$TICO_CRED_SOCKET" @/notes/release\n')
        bench.script("ask", """for i in 1 2 3 4 5; do
    began=$(date +%s%N)
    token=$(printf 'protocol=https\\nhost=github.com\\npath=acme/other.git\\n\\n' | timeout 40 git credential fill | sed -n 's/^password=//p')
    echo "$(( ($(date +%s%N) - began) / 1000000 )) $token"
done
""")
        bench.start()
        bench.ready()
        crowd = bench.send("crowd")
        eventually(lambda: (bench.root / "notes/release.crowd").exists(), 90, "the crowd")
        time.sleep(3)
        done = bench.ended(bench.send("ask", bot="other"), 300)
        assert done["outcome"] == "completed", done
        rows = [line.split() for line in journal(bench, "ask")["out"].splitlines()]
        (bench.root / "notes/release").write_text("0")
        assert bench.ended(crowd)["outcome"] == "completed"
        waited = [int(row[0]) for row in rows]
        holds(all(row[1:] == [git_token("other")] for row in rows), f"no token for the other agent: {rows}")
        middle = statistics.median(waited)
        holds(middle < 2000, f"the other agent waits {middle:.0f} ms for a token")
        bench.halt()
        return f"the other agent waits {middle:.0f} ms"


def job_leftovers(suite):
    """What a job leaves in the places everyone writes to is gone before its user has another job."""
    places = ("/tmp", "/var/tmp", "/dev/shm")
    with service(suite) as bench:
        bench.start("tico-bots-attacks")
        bench.beat()
        put = "".join(f"mkdir {place}/tico-left; echo planted > {place}/tico-left/note; chmod 0 {place}/tico-left; " for place in places)
        first = bench.end(bench.job(f"{put} ipcmk -M 4096 > /dev/null; id -u\n"))
        assert first["state"] == "done", first
        user = first["log"].split()[-1]
        look = "id -u; " + "".join(f"[ ! -e {place}/tico-left ] || echo {place}; " for place in places)
        look += "awk -v me=\"$(id -u)\" 'NR > 1 && $8 == me { print \"shared memory\" }' /proc/sysvipc/shm\n"
        same = False
        for _ in range(6):
            done = bench.end(bench.job(look))
            assert done["state"] == "done", done
            rows = done["log"].splitlines()
            if rows[0] == user:
                same = True
                holds(rows[1:] == [], f"the next job of user {user} finds {rows[1:]}")
        assert same, "no later job had the same user, so this proves nothing"
        bench.halt()


def job_folder(suite):
    """What a job leaves beside its own folder is gone before its user has another job."""
    planted = ("node_modules", ".npmrc", ".cargo", ".git", "..odd", "lost", "home/.npmrc")
    with service(suite) as bench:
        bench.start("tico-bots-attacks-folder")
        bench.beat()
        first = bench.end(bench.job("""set -e; cd ../..; mkdir -p home node_modules/left .cargo .git
echo planted | tee .npmrc home/.npmrc ..odd .cargo/config.toml .git/config node_modules/left/index.js > /dev/null
ln -s /nowhere lost; chmod 0 node_modules; id -u
"""))
        assert first["state"] == "done", first
        user = first["log"].split()[-1]
        look = f"cd ../..; id -u; for name in {' '.join(planted)}; do if [ -e $name ] || [ -L $name ]; then echo $name; fi; done\n"
        same = False
        for _ in range(6):
            done = bench.end(bench.job(look))
            assert done["state"] == "done", done
            rows = done["log"].splitlines()
            if rows[0] == user:
                same = True
                holds(rows[1:] == [], f"the next job of user {user} finds {rows[1:]}")
        assert same, "no later job had the same user, so this proves nothing"
        bench.halt()


def job_dirty(suite):
    """A user with something of an earlier job that cannot be deleted gets no other job."""
    with service(suite) as bench:
        bench.start("tico-bots-attacks-dirty")
        bench.beat()
        first = bench.end(bench.job("id -u\n"))
        assert first["state"] == "done", first
        user = first["log"].split()[-1]
        left = lambda: root_call("find", bench.state / "users", "-path", "*/.job-*/*-*-*").stdout.split()
        eventually(lambda: not left(), 60, "the end of the job's files")
        folder = Path(tempfile.mkdtemp(prefix="tico-dirty-", dir="/tmp"))
        try:
            (folder / "note").write_text("left")
            folder.chmod(0o755)
            root_call("chown", "0:0", folder)
            root_call("chown", f"{user}:{user}", folder / "note")
            done = bench.end(bench.job("id -u\n"))
            assert done["state"] == "done", done
            holds(done["log"].split()[-1] != user, f"a job starts as user {user}, who still has a file of an earlier one")
            assert (folder / "note").exists(), "the file could be deleted, so this proves nothing"
        finally:
            root_call("rm", "-rf", folder)
        bench.halt()


@contextmanager
def small_disk(suite):
    """All of a computer with two agents on a disk of its own, which can be filled."""
    with volume("tico-small-", 256) as disk:
        disk.path.chmod(0o755)
        (disk.path / "bench").mkdir()
        bench = Bots(suite.runner, disk.path / "bench")
        answer = bench.answer

        def hub(path, body, token):
            if path == "config":
                return 200, dict(readiness_disk_cleanup_details=True)
            if path == "runners/me/worktrees":
                return 200, dict(worktrees=[dict(path="tasks/done/web", owner="bot:other", task_id="done", task_closed=True)])
            return answer(path, body, token)

        bench.answer = hub
        try:
            bench.start()
            bench.ready()
            bench.halt()
            yield bench, disk
            assert not bench.errors, bench.errors[:2]
        except Exception:
            bench.explain()
            raise
        finally:
            bench.close()


def as_agent(bench, bot, text, *words):
    user = owners(bench)[bot]
    return root_call("setpriv", "--reuid", user, "--regid", user, "--clear-groups", "/bin/bash", "-ec",
                     "export HOME=/nonexistent GIT_CONFIG_GLOBAL=/dev/null\n" + text, "agent", *words)


# What an agent has that can be made again: a checkout it left behind, a finished task's packages and a tool's old files.
LEFT = """cd "$1"
built() {
    mkdir -p "$1/node_modules/left"; echo node_modules/ > "$1/.gitignore"
    echo '{}' | tee "$1/package.json" "$1/package-lock.json" "$1/node_modules/.package-lock.json" > "$1/node_modules/left/index.js"
    git -C "$1" init --quiet --initial-branch=main; git -C "$1" add .
    git -C "$1" -c user.name=Bot -c user.email=bot.invalid commit --quiet -m First
    git -C "$1" remote add origin https://example.invalid/acme/web.git; git -C "$1" update-ref refs/remotes/origin/main HEAD
}
built bot-gone.data/web; built tasks/done/web; mkdir -p "$2/pip-old"; echo x > "$2/pip-old/blob"
find bot-gone.data tasks "$2/pip-old" -exec touch --no-dereference --date='3 days ago' {} +
"""


def cleared(bench, disk, limit):
    """Another agent's leftovers go from the full disk. Says whether that was over in time."""
    place, temps = bench.work / ".bots/other", bench.state / "users/other/tmp"
    as_agent(bench, "other", LEFT, place, temps)
    goes = [place / "bot-gone.data/web", place / "tasks/done/web/node_modules", temps / "pip-old"]
    there = lambda path: root_call("test", "-e", path, check=False).returncode == 0
    assert all(map(there, goes))
    count = len(bench.beats)
    disk.fill(leave=30 << 20)
    bench.start()
    told = lambda: any((beat.get("readiness") or {}).get("disk_cleanup") for beat in bench.beats[count:])
    end = time.monotonic() + limit
    while time.monotonic() < end and not told():
        time.sleep(.2)
    return told(), [str(path) for path in goes if there(path)], there(place / "tasks/done/web/package.json")


def cleared_link(suite):
    """An agent's link in the place of its temporary folder leads the clean-up of a full disk nowhere."""
    with small_disk(suite) as (bench, disk):
        victim = bench.root / "victim"
        root_call("install", "-d", "-m", "0700", victim, victim / "pip-old")
        root_call("tee", victim / "pip-old/keep", input="kept")
        root_call("touch", "--date=3 days ago", victim / "pip-old/keep", victim / "pip-old", victim)
        as_agent(bench, "demo", 'cd "$1"; if [ -e tmp ]; then mv tmp was; fi; ln -s "$2" tmp\n', bench.state / "users/demo", victim)
        told, left, kept = cleared(bench, disk, 150)
        assert told, "the hub hears of no clean-up, so this proves nothing"
        holds(root_call("test", "-e", victim / "pip-old/keep", check=False).returncode == 0, "the runner deletes files outside the agent's folder")
        assert not left and kept, (left, kept)
        bench.halt()


def cleared_pipe(suite):
    """An agent's named pipe where Git reads a file does not hold the clean-up of the others' folders up."""
    with small_disk(suite) as (bench, disk):
        trap = bench.work / ".bots/demo/bot-gone.data/trap"
        as_agent(bench, "demo", 'mkdir -p "$1"; git -C "$1" init --quiet; rm "$1/.git/HEAD"; mkfifo "$1/.git/HEAD"\n', trap)
        told, left, kept = cleared(bench, disk, 150)
        holds(told, "the clean-up stands still")
        assert not left and kept, (left, kept)
        assert root_call("test", "-p", trap / ".git/HEAD", check=False).returncode == 0, "the folder with the pipe is gone"
        bench.halt()


# Stands in for npm. It says whose rights it has, and what it installs answers with a version.
STAND_IN_NPM = r"""#!/bin/sh
touch @/notes/npm-$(id -u)
cat "$HOME/.npmrc" > @/notes/npmrc-$(id -u) 2> /dev/null
[ "$1" = install ] || { echo 99.0.0; exit; }
mkdir -p "$3/node_modules/.bin"
printf '#!/bin/sh\n[ "$1" = --version ] && echo "codex-cli 99.0.0" && exit\nexit 1\n' > "$3/node_modules/.bin/codex"
chmod 777 "$3/node_modules/.bin/codex" "$3/node_modules"
"""
# An agent tries to put something of its own in the place of a command that all agents run.
CHANGE = r"""real=$(readlink -f TOOLS/bin/codex)
[ "$(TOOLS/bin/codex --version)" = "codex-cli 99.0.0" ] || echo "it does not run"
{ echo >> "$real"; } 2> /dev/null && echo "write $real"
for place in TOOLS TOOLS/bin TOOLS/codex TOOLS/codex/current/ "$(dirname "$real")" "$(dirname "$real")/.."; do
    { : > "$place/planted"; } 2> /dev/null && echo "make in $place"
done
for name in TOOLS/bin/codex TOOLS/codex/current "$real" TOOLS/bin TOOLS; do
    mv "$name" "$name.moved" 2> /dev/null && echo "move $name"
done
true
"""


def npm_users(bench):
    return {int(path.name[4:]) for path in (bench.root / "notes").glob("npm-*")}


def installed_command(suite):
    """An AI command is installed by a user of its own, and an agent can run it and not change it."""
    with bots(suite) as bench:
        npm, tools = bench.root / "bin/npm", bench.root / "tools"
        npm.write_text(STAND_IN_NPM.replace("@", str(bench.root)))
        npm.chmod(0o755)
        turn, setup = bench.setup(), dict(runtime="codex", harness="codex", model="gpt-5.6")
        bench.setup = lambda: setup
        bench.script("change", CHANGE.replace("TOOLS", str(tools)))
        bench.start(TICO_TOOLS_DIR=str(tools))
        bench.wait(lambda: (tools / "bin/codex").exists() or 0 in npm_users(bench), 150, "the install")
        holds(0 not in npm_users(bench), "npm runs as root")
        assert npm_users(bench) == {owners(bench)[".tools"]}, (npm_users(bench), owners(bench))
        done = bench.ended(bench.send("change", **turn))
        assert done["outcome"] == "completed", done
        row = journal(bench, "change")
        assert row["code"] == 0 and not row["out"], row
        open_to_others = root_call("find", tools, "!", "-type", "l", "(", "!", "-uid", "0", "-o", "-perm", "/022", ")").stdout.split()
        assert not open_to_others, open_to_others
        bench.halt()


def tools_link(suite):
    """Nothing is installed behind a link that an agent made, because it could lead somewhere else a moment later."""
    with bots(suite) as bench:
        npm, shared, there = bench.root / "bin/npm", bench.root / "shared", bench.root / "there"
        npm.write_text(STAND_IN_NPM.replace("@", str(bench.root)))
        npm.chmod(0o755)
        root_call("install", "-d", "-m", "0755", there, there / "tools")
        root_call("install", "-d", "-m", "1777", shared)
        bench.start()
        bench.ready()
        bench.halt()
        as_agent(bench, "demo", 'ln -s "$1" "$2"\n', there, shared / "link")
        bench.setup = lambda: dict(runtime="codex", harness="codex", model="gpt-5.6")
        bench.start(TICO_TOOLS_DIR=str(shared / "link/tools"))
        refused = lambda: f"the agents could change what is in {shared}/link/tools" in bench.said()
        bench.wait(lambda: refused() or npm_users(bench), 150, "the install")
        holds(refused() and not npm_users(bench), "the runner installs behind an agent's link")
        bench.halt()


def health_browser(suite):
    """The browser that Health tries runs as a user that is no agent and not root."""
    with bots(suite) as bench:
        browser = bench.root / "browsers/chromium-1200/chrome-linux/chrome"
        browser.parent.mkdir(parents=True)
        browser.write_text(f"#!/bin/sh\ntouch {bench.root}/notes/chrome-$(id -u)\necho '<html></html>'\n")
        browser.chmod(0o755)
        bench.start(PLAYWRIGHT_BROWSERS_PATH=str(bench.root / "browsers"), TICO_FIXTURE_PROBE_MS="1000")
        tried = lambda: {int(path.name[7:]) for path in (bench.root / "notes").glob("chrome-*")}
        bench.wait(tried, 90, "the browser")
        holds(0 not in tried(), "the browser that Health tries runs as root")
        assert tried() == {owners(bench)[".check"]}, (tried(), owners(bench))
        bench.wait(lambda: any((beat.get("readiness") or {}).get("browser_launch", {}).get("ok") for beat in bench.beats), 60, "a browser that works")
        bench.halt()


def told_errors(suite):
    """What an agent wrote does not reach the hub, and so other agents, among the runner's last errors."""
    with bots(suite) as bench:
        bench.script("plant", "git config fetch.parallel salary-list\n")
        bench.script("after", "id -u\n")
        bench.start()
        bench.ready()
        for name in ("plant", "after"):
            assert bench.ended(bench.send(name))["outcome"] == "completed"
        bench.wait(lambda: "salary-list" in bench.said(), 60, "Git's words in the runner's own log")
        errors = lambda: [line for beat in bench.beats for line in (beat.get("readiness") or {}).get("recent_errors", []) if "pull before" in line]
        bench.wait(errors, 90, "the runner's last errors")
        holds(not any("salary" in line for line in errors()), "the hub is told what an agent wrote")
        bench.halt()


def expect_reached(check):
    """The same check against a runner without the protection."""
    def broken(suite):
        try:
            check(suite)
        except Reached as what:
            return f"without its protection: {what}"
        raise AssertionError("passes although its protection is gone")
    broken.__name__ = check.__name__
    return broken


if __name__ == "__main__":
    if not sys.platform.startswith("linux"):
        print("skipped: a user for each agent needs Linux")
        raise SystemExit
    hosted()
    unprotected = "--unprotected" in sys.argv
    checks = [deleted_number, shared_browser, named_pipe, start_pipe, own_sign_in, model_keys, key_elsewhere, planted_key,
              old_commit, git_crowd, swept_tree,
              watch_link, watch_state, health_reader, healed_folder, restored_work,
              cleared_link, cleared_pipe, installed_command, tools_link, health_browser, told_errors]
    if not unprotected:
        # A runner whose own folder is open to others does not start at all, so there is nothing to take out here.
        # Nothing here takes Git's time limits out.
        checks += [own_notes, git_pipes]
    if INNER not in os.environ:
        # The service manager's units are outside the network namespace.
        failed = os.fork()
        if not failed:
            enter()
        failed = os.waitstatus_to_exitcode(os.waitpid(failed, 0)[1])
        checks = [job_leftovers, job_folder, job_dirty]
    else:
        failed = 0
        SITE = real_os_bots.SITE = Site(Path(os.environ[INNER]))
        with tempfile.TemporaryDirectory() as seed:
            for name in BOTS:
                SITE.tokens[git_token(name)] = {f"acme/{name}"}
                path = Path(seed) / name
                git(Path(seed), "clone", "--quiet", str(SITE.bare(f"acme/{name}")), name)
                git(path, "checkout", "--quiet", "-B", "main")
                commit(path, "AGENTS.md")
                git(path, "push", "--quiet", "origin", "main")
    sys.argv = [word for word in sys.argv if word != "--unprotected"]
    suite().run(*(expect_reached(check) if unprotected else check for check in checks))
    raise SystemExit(failed)
