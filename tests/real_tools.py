#!/usr/bin/env python3
"""Installing, updating and turning off the AI commands, and the models they list, against the real Tico hub.

    TICO_SOURCE=... TICO_PYTHON=... tests/real_tools.py RUNNER [CASE...]

The hub is Tico's own server, as in `real_hub.py`. The owner's buttons are the hub's own routes, and what they led to is
read from the hub and from the runner's tools folder. The only stand-ins are `npm`, which "installs" a command that says
the release it was given, and the commands themselves. No package is fetched and no account is used. Both runners keep
the same places and have to pass the same cases."""
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import time
import traceback

sys.dont_write_bytecode = True
from real_hub import HERE, Company, attempts, one_answer  # noqa: E402
from real_hub_server import eventually  # noqa: E402

CASES = []
NPM = r'''#!/usr/bin/env python3
"""A stand-in for `npm`. `npm.json` beside its folder says what the registry offers and what goes wrong."""
import json, os, sys, time
from pathlib import Path
ROOT = Path(sys.argv[0]).absolute().parent.parent
COMMANDS = {"@openai/codex": ("codex", "codex-cli %s"), "@anthropic-ai/claude-code": ("claude", "%s (Claude Code)")}
rule = json.loads((ROOT / "npm.json").read_text())
words = [word for word in sys.argv[1:] if not word.startswith("--")]
with (ROOT / "npm.log").open("a") as log:
    log.write(" ".join(sys.argv[1:]) + "\n")
if words[0] == "view":
    print(rule["latest"])
    sys.exit()
assert words[0] == "install", words
name, wanted = words[-1].rsplit("@", 1)
exe, banner = COMMANDS[name]
version = rule["latest"] if wanted == "latest" else wanted
while (ROOT / "hold-npm").exists():
    time.sleep(.05)
if rule.get("fail"):
    print(rule["fail"], file=sys.stderr)
    sys.exit(1)
place = Path(sys.argv[sys.argv.index("--prefix") + 1]) / "node_modules/.bin"
place.mkdir(parents=True)
program = place / exe
if rule.get("mute"):
    program.write_text("#!/bin/sh\nexit 1\n")
else:
    program.write_text(f"""#!/bin/sh
[ "$1" = --version ] && {{ echo "{banner % version}"; exit 0; }}
echo "{version} $1" >> "{ROOT}/started-{exe}"
exec "{ROOT}/parts/{exe}" "$@"
""")
program.chmod(0o755)
'''


def case(function):
    CASES.append(function)
    return function


def offer(computer, latest, **more):
    fresh = computer.root / "npm.json.new"
    fresh.write_text(json.dumps(dict(latest=latest, **more)))
    fresh.replace(computer.root / "npm.json")


def bare(company, label, latest="99.0.0", **more):
    """A computer without any AI command, where npm can bring them."""
    computer = company.computer(label)
    parts = computer.root / "parts"
    parts.mkdir()
    (computer.bin / "codex").rename(parts / "codex")
    shutil.copy(HERE / "fake-claude-hub", parts / "claude")
    npm = computer.bin / "npm"
    npm.write_text(NPM)
    npm.chmod(0o755)
    offer(computer, latest, **more)
    return computer.enrol()


def tools(computer):
    return computer.config.parent / "tools"


def installed(computer, exe="codex"):
    """The release that the command on this computer answers with, as a shell would find it."""
    program = tools(computer) / "bin" / exe
    if not program.exists():
        return ""
    return next((word.lstrip('"') for word in program.read_text().replace('"', " ").split() if word.startswith("99.")), "")


def copies(computer, harness="codex"):
    root = tools(computer) / harness
    return sorted(entry for entry in root.iterdir() if entry.is_dir() and not entry.is_symlink()) if root.exists() else []


def installs(computer):
    log = computer.root / "npm.log"
    return [line for line in log.read_text().splitlines() if line.startswith("install")] if log.exists() else []


def started(computer, exe="codex"):
    path = computer.root / f"started-{exe}"
    return [line.split()[0] for line in path.read_text().splitlines() if line.split()[1:] == ["app-server"]] if path.exists() else []


def readiness(company, computer):
    found = company.hub.rows("SELECT readiness FROM runner_states WHERE runner_id=?", computer.id)
    return json.loads(found[0]["readiness"] or "{}") if found else {}


def told(company, computer, harness="codex"):
    """What the app shows for one command of this computer."""
    return (readiness(company, computer).get("harnesses") or {}).get(harness) or {}


def until_told(company, computer, test, why, harness="codex", seconds=120):
    return eventually(lambda: (lambda row: row if row and test(row) else None)(told(company, computer, harness)), seconds,
                      lambda: why + ": " + json.dumps(told(company, computer, harness)))


def ask(company, computer, action, harness="codex"):
    return company.hub.call("POST", f"computers/{computer.id}/harness-actions", dict(harness=harness, action=action))


def choose(company, computer, harness, enabled):
    company.hub.call("POST", f"computers/{computer.id}/harness-choices", dict(harness=harness, enabled=enabled))


def settled(company, asked, seconds=120):
    """The end of one request, as the person who pressed the button sees it."""
    def row():
        return company.hub.rows("SELECT state, message FROM runner_harness_actions WHERE id=?", asked["id"])[0]
    return eventually(lambda: (lambda now: now if now["state"] in ("done", "failed") else None)(row()), seconds,
                      lambda: "the request did not end: " + json.dumps(dict(row())))


def with_codex(company, label, slug):
    """A computer that has already installed Codex 99.0.0 for its bot."""
    computer = bare(company, label)
    bot = computer.bot(slug)
    computer.start()
    until_told(company, computer, lambda row: row.get("managed") and row.get("version") == "99.0.0", "Codex was not installed")
    return computer, bot


@case
def a_missing_command_is_installed_for_its_bot(company):
    computer, bot = with_codex(company, "tools-new", "newtools")
    one_answer(company.hub, bot.do("first"), "first")
    assert installed(computer) == "99.0.0" and set(started(computer)) == {"99.0.0"}, started(computer)
    link = tools(computer) / "codex/current"
    assert link.is_symlink() and "/" not in os.readlink(link), "the copy in use is not named by a link beside it"
    assert len(installs(computer)) == 1 and len(copies(computer)) == 1, (installs(computer), copies(computer))
    # Nobody uses Claude Code or Pi here, so neither is brought in.
    assert not (tools(computer) / "claude-code").exists() and not (tools(computer) / "pi").exists()


@case
def an_update_waits_for_the_running_turn(company):
    computer, bot = with_codex(company, "tools-busy", "busytools")
    message = bot.do("long", hold="long")
    eventually(lambda: computer.journal(name="long"), 60, "the turn did not begin")
    offer(computer, "99.1.0")
    asked = ask(company, computer, "update")
    # The new copy is whole and only waits.
    until_told(company, computer, lambda row: "running turn" in (row.get("detail") or ""), "the update does not wait for the turn")
    assert installed(computer) == "99.0.0", "the command was replaced under a running turn"
    assert attempts(company.hub, message)[0]["state"] not in ("failed", "completed")
    computer.release("long")
    one_answer(company.hub, message, "long")
    done = settled(company, asked)
    assert done["state"] == "done" and "99.1.0" in done["message"], dict(done)
    assert installed(computer) == "99.1.0"
    # A bot without a session from before the update starts on the new release.
    other = computer.bot("freshtools")
    one_answer(company.hub, other.do("after"), "after")
    assert started(computer)[-1] == "99.1.0", started(computer)
    until_told(company, computer, lambda row: row.get("version") == "99.1.0" and row.get("state") == "idle", "the app shows the old release")


@case
def a_failed_update_leaves_the_version_that_works(company):
    computer, bot = with_codex(company, "tools-fail", "failtools")
    before = copies(computer)
    offer(computer, "99.1.0", fail="npm error the registry said no")
    refused = settled(company, ask(company, computer, "update"))
    assert refused["state"] == "failed" and "the registry said no" in refused["message"], dict(refused)
    # This one installs and does not start.
    offer(computer, "99.2.0", mute=True)
    broken = settled(company, ask(company, computer, "update"))
    assert broken["state"] == "failed", dict(broken)
    assert installed(computer) == "99.0.0" and copies(computer) == before, copies(computer)
    one_answer(company.hub, bot.do("still"), "still")
    # And the next good release takes over.
    offer(computer, "99.3.0")
    good = settled(company, ask(company, computer, "update"))
    assert good["state"] == "done" and installed(computer) == "99.3.0", dict(good)


@case
def a_pin_is_kept_until_it_is_taken_off(company):
    computer, _ = with_codex(company, "tools-pin", "pintools")
    assert settled(company, ask(company, computer, "pin"))["state"] == "done"
    until_told(company, computer, lambda row: row.get("pinned") and row.get("pin") == "99.0.0", "the app does not show the pin")
    computer.stop()
    computer.start()
    # Only a report of the new process can answer this one.
    assert settled(company, ask(company, computer, "pin"))["state"] == "done"
    until_told(company, computer, lambda row: row.get("pinned") and row.get("managed"), "the pin was lost with the restart")
    assert settled(company, ask(company, computer, "unpin"))["state"] == "done"
    until_told(company, computer, lambda row: not row.get("pinned"), "the pin stayed")
    assert len(installs(computer)) == 1, installs(computer)


@case
def a_command_is_turned_on_and_off(company):
    computer, bot = with_codex(company, "tools-off", "offtools")
    choose(company, computer, "claude-code", True)
    until_told(company, computer, lambda row: row.get("managed") and row.get("version") == "99.0.0", "Claude Code was not installed",
               "claude-code")
    assert installed(computer, "claude") == "99.0.0"
    choose(company, computer, "claude-code", False)
    until_told(company, computer, lambda row: not row.get("installed"), "Claude Code is still there", "claude-code")
    assert not os.path.lexists(tools(computer) / "bin/claude")
    eventually(lambda: not copies(computer, "claude-code"), 60, "the files of Claude Code were left")
    # The other command is not touched.
    one_answer(company.hub, bot.do("other"), "other")
    assert installed(computer) == "99.0.0"


@case
def a_persons_own_command_is_left_alone(company):
    computer = company.computer("tools-own").enrol()
    npm = computer.bin / "npm"
    npm.write_text(NPM)
    npm.chmod(0o755)
    offer(computer, "99.5.0")
    own = (computer.bin / "codex").read_bytes()
    bot = computer.bot("owntools")
    computer.start()
    row = until_told(company, computer, lambda row: row.get("installed") and row.get("version"), "the app does not show Codex")
    assert row["source"] == "path" and not row["managed"], row
    one_answer(company.hub, bot.do("own"), "own")
    assert (computer.bin / "codex").read_bytes() == own and not installs(computer) and not (tools(computer) / "bin/codex").exists()


@case
def an_install_that_was_cut_off_is_done_again(company):
    computer = bare(company, "tools-cut")
    (computer.root / "hold-npm").touch()
    bot = computer.bot("cuttools")
    computer.start()
    eventually(lambda: installs(computer), 120, "npm was not started")
    computer.kill()
    assert not installed(computer), "a half copy is in use"
    computer.start()
    (computer.root / "hold-npm").unlink()
    until_told(company, computer, lambda row: row.get("version") == "99.0.0", "Codex was not installed after the restart")
    one_answer(company.hub, bot.do("again"), "again")


@case
def a_model_that_a_provider_adds_can_be_picked(company):
    """Neither model is known to this runner or to the hub's own table."""
    computer = company.computer("tools-models").enrol()
    shutil.copy(HERE / "fake-claude-hub", computer.bin / "claude")
    (computer.root / "claude-models.json").write_text(json.dumps(dict(models=[
        dict(value="nova", resolvedModel="claude-nova-9", displayName="Nova 9", supportedEffortLevels=["low", "high"])])))
    agy = computer.bin / "agy"
    agy.write_text("#!/bin/sh\ncase \"$1\" in\n--version) echo 1.9.0 ;;\n"
                   "models) echo 'gemini-9.9-nova-high  Gemini 9.9 Nova (High)' ;;\n*) exit 1 ;;\nesac\n")
    agy.chmod(0o755)
    new = {"claude-nova-9": "claude", "gemini-9.9-nova": "antigravity"}

    def offered():
        rows = {row["id"]: row["runtime"] for row in company.hub.call("GET", "models")["models"] if row["id"] in new}
        return rows if rows == new else None
    assert not offered()
    computer.start()
    eventually(offered, 120, lambda: "the pickers do not list the new models: " + json.dumps(
        {name: row.get("listed_models") for name, row in (readiness(company, computer).get("runtimes") or {}).items()}))


def main():
    runner, wanted, failed = Path(sys.argv[1]).resolve(), sys.argv[2:], []
    with tempfile.TemporaryDirectory(prefix="acme-", dir=os.environ.get("RUNNER_TEMP")) as root:
        company = Company(root, runner, None, False)
        try:
            for function in CASES:
                if wanted and function.__name__ not in wanted:
                    continue
                began, mark, word = time.monotonic(), company.hub.log.stat().st_size, "ok    "
                print("::group::" + function.__name__, flush=True)
                try:
                    function(company)
                    print("ok %.1f s" % (time.monotonic() - began))
                except Exception:
                    word = "FAILED"
                    failed.append(function.__name__)
                    traceback.print_exc(file=sys.stdout)
                    company.explain(mark)
                    for computer in company.computers:
                        print("--- harnesses", json.dumps(readiness(company, computer).get("harnesses"))[:3000])
                        print("   ", installs(computer), [copy.name for copy in copies(computer)])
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
