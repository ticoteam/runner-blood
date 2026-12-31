"""More turns at once than a service's limit on open files has room for.

A service on a Mac can start with a soft limit of 256 open files.

    python3 tests/real_os_files.py RUNNER [TICO_SOURCE]"""
import json
import os
import subprocess

from real_os import LINUX, Bench, suite

TURNS, LIMIT = 60, 256
BOTS = [f"t{number}" for number in range(1, TURNS + 1)]
HOLD = """ulimit -Sn
touch "@/up/$$"
until [ -e @/go ]; do sleep .5; done
"""


def open_files(pid):
    if LINUX:
        return len(os.listdir(f"/proc/{pid}/fd"))
    rows = subprocess.run(["/usr/sbin/lsof", "-n", "-P", "-p", str(pid), "-F", "f"], capture_output=True, text=True).stdout
    return sum(row[0] == "f" and row[1:].isdigit() for row in rows.splitlines())


def many_turns(suite):
    """Sixty turns run at once in a service that starts with 256 open files, and each command gets the 256."""
    with suite.bench() as bench:
        def answer(path, body, token):
            """Each turn is of a bot of its own, since one bot has one turn at a time in its folder."""
            code, value = Bench.answer(bench, path, body, token)
            if path == "runners/heartbeat":
                value["turns_at_once"] = TURNS
            if path == "runners/assignments":
                value = [{**value[0], "bot": bot} for bot in BOTS]
            if path == "jobs/claim" and value["attempt"]:
                turn = value["attempt"]
                turn["bot"] = turn["id"].split("-")[0]
                turn["message"]["conversation_id"] = f"room-{turn['bot']}"
            return code, value

        bench.answer = answer
        up = bench.root / "up"
        up.mkdir()
        for bot in BOTS:
            (bench.work / f"bot-{bot}").mkdir()
        bench.script("hold", HOLD)
        bench.start(prefix=["/bin/bash", "-c", f'ulimit -Sn {LIMIT} && exec "$@"', "sh"])
        bench.beat()
        idle = open_files(bench.process.pid)
        for _ in BOTS:
            bench.send("hold")
        try:
            bench.wait(lambda: len(list(up.iterdir())) == TURNS or bench.completions, 240, f"{TURNS} turns at once")
        finally:
            running, files = len(list(up.iterdir())), open_files(bench.process.pid)
            print(f"       {idle} open files without a turn, {files} with {running} turns", flush=True)
        if bench.completions:
            # Its complaint comes after its end.
            try:
                bench.wait(lambda: bench.complaints, 10, "what the command said")
            except AssertionError as silence:
                print("      ", silence, flush=True)
        assert not bench.completions, f"a turn ended with {running} running: {list(bench.completions.values())[0]}"
        assert files > LIMIT, f"only {files} open files, so this proves nothing"
        (bench.root / "go").touch()
        bench.wait(lambda: len(bench.completions) == TURNS, 240, "the end of every turn")
        bad = [done for done in bench.completions.values() if done["outcome"] != "completed"]
        assert not bad, bad[:2]
        rows = [json.loads(row)["out"].strip() for row in (bench.root / "journal/hold").read_text().splitlines()]
        assert rows == [str(LIMIT)] * TURNS, f"limits of the commands: {sorted(set(rows))}"
        bench.stop()
        return f"{TURNS} turns at once, {files} open files"


suite().run(many_turns)
