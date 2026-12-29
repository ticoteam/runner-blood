#!/usr/bin/python3 -B
"""Kill a real runner at chosen and random moments, hundreds of times, and check what the hub saw.

    real_crash.py RUNNER [--seed N] [--labs N] [--kills N] [--switches N] [--worktrees N] [--known NAME,NAME]

The seed decides every kill, so a failure prints the seed and lab that reproduce
its plan. Which thread is quicker on the day is not part of the plan. `--known`
names checks that the reference runner is known to fail: they are still made and
printed, and one that starts to pass fails the run so that its name goes away."""
import argparse
from collections import Counter
import concurrent.futures
import json
import os
from pathlib import Path
import random
import signal
import subprocess
import sys
import tempfile
import threading
import time

from faultlab import Hub, Lab, MODEL_KEY, RUNNER_TOKEN, until

# The request, the moment around it, and how many of them to let pass at most.
MOMENTS = [
    ("jobs/claim", "accepted", 2), ("jobs/claim", "answered", 2), ("credential-runtime", "answered", 1),
    ("started", "received", 1), ("started", "accepted", 1), ("started", "answered", 1),
    ("events", "received", 9), ("events", "accepted", 9), ("events", "answered", 9),
    ("complete", "received", 2), ("complete", "accepted", 2), ("complete", "answered", 2),
    ("renew", "received", 0), ("renew", "accepted", 0), ("renew", "answered", 0),
]


class Findings:
    """What failed, by the name of the check that saw it."""

    def __init__(self):
        self.found, self.guard = {}, threading.Lock()

    def add(self, name, what):
        with self.guard:
            self.found.setdefault(name, []).append(what)


def plan(dice):
    roll = dice.random()
    if roll < .15:
        return dict(name="any time", after=dice.uniform(.3, 4))
    if roll < .25:
        # Long enough to be in the middle of opening, recovering or replaying.
        return dict(name="while starting", after=dice.uniform(0, .4))
    point, moment, most = dice.choice(MOMENTS)
    delay = dice.uniform(0, .02) if moment == "answered" else 0
    # A lease is first renewed ten seconds into a turn.
    return dict(name=f"{point} {moment}", point=point, moment=moment, skip=dice.randint(0, most), delay=delay,
                after=14 if point == "renew" else 8)


def crash_turns(runner, root, seed, number, kills, findings):
    # The sizes of the jobs have dice of their own, because how many are needed depends on speed.
    dice, sizes = random.Random(f"{seed}/turns/{number}"), random.Random(f"{seed}/sizes/{number}")
    # Blood gives a lease up 15 seconds early, so a shorter one than this never starts a turn. A killed
    # claim holds its lane until the lease runs out, so there are more lanes than places.
    hub = Hub(lanes=24, lease=28)
    lab = Lab(runner, root, hub)
    tally = Counter()
    try:
        for step in range(kills):
            for lane in hub.idle():
                if hub.waiting() < hub.places:
                    # One in six is long enough to need its lease renewed.
                    hub.add(*((sizes.randint(60, 90), .2) if sizes.random() < .17
                              else (sizes.randint(3, 60), sizes.uniform(.002, .03))), lane)
            chosen = plan(dice)
            if "point" in chosen:
                hub.trap = chosen | dict(spring=lab.kill)
            lab.start()
            try:
                lab.process.wait(chosen["after"])
            except subprocess.TimeoutExpired:
                if "point" in chosen:
                    chosen["name"] += " (never reached)"
                lab.kill()
            hub.trap = None
            lab.reap()
            tally[chosen["name"]] += 1
            lab.check_databases()
            if sys.platform == "linux":
                try:
                    until(lambda: not lab.providers(), 5, "")
                except AssertionError:
                    findings.add("orphans", f"lab {number} kill {step}, {chosen['name']}: a provider outlived its runner")
        lab.start()

        def left():
            rows = [(job.id, job.state, [(a.id, a.state, a.last_seq) for a in job.attempts]) for job in hub.open.values()]
            return f"{len(rows)} jobs have no end after a clean run: {str(rows[:3])[:900]}\n{lab.said()}"

        try:
            until(lambda: not hub.open, 120, left)
        except AssertionError as error:
            findings.add("lost", f"lab {number}: {error}")
        lab.check_prompts()
        lab.stop()
        lab.check_databases()
        for what in lab.holding("-attempt-token", MODEL_KEY, RUNNER_TOKEN):
            findings.add("secrets", f"lab {number}: {what}")
        if lab.providers():
            findings.add("orphans", f"lab {number}: a provider outlived a clean stop")
        for what in hub.violations:
            findings.add("rules", f"lab {number}: {what}")
        return tally, dict(hub.outcomes), len(hub.stranded), hub.counts["replayed"]
    finally:
        lab.close()


def login(home):
    """The person's login, which must be whole at every moment."""
    try:
        return json.loads((home / "auth.json").read_text())["tokens"]["refresh_token"]
    except FileNotFoundError:
        return "gone"
    except (ValueError, KeyError):
        return "broken"


def crash_switches(runner, root, seed, rounds, findings):
    """Kill the runner in the middle of replacing the computer's own login."""
    dice = random.Random(f"{seed}/switch")
    hub = Hub(lanes=1)
    lab = Lab(runner, root, hub)
    home = lab.root / ".codex"
    home.mkdir()
    tally, seen = Counter(), set()

    def sign_in(who):
        (home / "auth.json").write_text(json.dumps(dict(tokens=dict(
            access_token=f"{who}-access", refresh_token=f"{who}-refresh", account_id="acct"))))

    try:
        for step in range(rounds):
            sign_in("old")
            name, begun = f"switch-{step}", time.monotonic()
            hub.logins = [dict(id=name, kind="switch", runtime="codex")]
            moment = dice.choice(["kept", "placed", "agreed", "any time"])
            pause = dice.uniform(0, .02) if moment != "any time" else dice.uniform(.2, 2.5)
            reached = dict(
                kept=lambda: (lab.state / "login-kept" / name).exists(),
                placed=lambda: login(home) == "new-refresh",
                agreed=lambda: any(row.get("state") == "finishing" for row in hub.reports[name]),
            ).get(moment, lambda: True)
            lab.start()
            while not reached() and time.monotonic() < begun + 12 and hub.logins:
                time.sleep(.0002)
            time.sleep(pause)
            lab.kill()
            lab.reap()
            at_kill = login(home)
            tally[f"{moment}, {at_kill}"] += 1
            allowed = ("old-refresh", "new-refresh")
            if dice.random() < .25:
                # A person who signs in before the runner is back keeps that login.
                sign_in("own")
                allowed = ("own-refresh",)
            # The hub gives up on a sign-in whose runner went away.
            hub.logins = []
            before = hub.counts["runner-logins"]
            lab.start()
            until(lambda: hub.counts["runner-logins"] >= before + 2, 40, lambda: f"no sign-in poll: {lab.said()}")
            after = login(home)
            if after not in allowed:
                findings.add("login", f"switch {step} killed at {moment}: the login is now {after}")
            lab.stop()
            for what in set(lab.holding("old-refresh", "new-refresh")) - seen:
                seen.add(what)
                findings.add("login", f"switch {step} killed at {moment}: {what} after a restart, signed in as {after}")
        return tally
    finally:
        lab.close()


def crash_worktrees(runner, root, seed, rounds, findings):
    """Kill the command that makes, parks and restores a checkout. Fixture mode is the only one that has it."""
    from worktrees import ENV, NAME, git
    dice = random.Random(f"{seed}/worktrees")
    root = Path(root).resolve()
    (root / ".synthetic").touch()
    tally = Counter()

    def ask(action, task, whole=True, after=None):
        """One command. With `after`, kill it, alone or with its Git, after that many seconds."""
        process = subprocess.Popen([runner, "worktree", action, NAME, task], cwd=root, env=ENV, text=True,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
        try:
            said, problem = process.communicate(timeout=after or 60)
        except subprocess.TimeoutExpired:
            if whole:
                os.killpg(process.pid, signal.SIGKILL)
            else:
                process.kill()
            process.communicate()
            tally[f"{action} killed"] += 1
            return None
        assert said.startswith("{"), f"{action} ended with {process.returncode}, said {said[:200]!r} and {problem[-600:]!r}"
        return process.returncode, json.loads(said)

    def finish(action, task, step):
        """What the runner does next time: ask again, and set up again if the last setup was cut short."""
        code, row = ask(action, task)
        if code and action == "add":
            first = row
            code, row = ask("setup", task)
            row = row if not code else dict(add=first, setup=row)
        if code:
            findings.add("worktrees", f"{task} {action} killed in step {step} is refused from then on: {json.dumps(row)[:600]}")
            raise StopIteration
        return row

    code, row = ask("sync", "task-0")
    assert code == 0, row
    spent = dict(add=.4, cleanup=.2, restore=.2)
    for step in range(rounds):
        task, draft = f"task-{step + 1}", f"draft {step}"
        try:
            tree = None
            for action in ("add", "cleanup", "restore"):
                began = time.monotonic()
                killed = ask(action, task, dice.random() < .5, dice.uniform(.001, spent[action])) is None
                if not killed:
                    spent[action] = time.monotonic() - began
                until(lambda: str(root) not in subprocess.run(["ps", "-axww", "-o", "command="], capture_output=True,
                                                              text=True).stdout, 10, "Git of a killed command goes on")
                row = finish(action, task, step)
                if action == "add":
                    tree = root / row["path"]
                    assert git(tree, "symbolic-ref", "--short", "HEAD") == row["branch"]
                    (tree / "draft.txt").write_text(draft)
                elif action == "cleanup":
                    assert row["state"] == "retired" and not tree.exists(), row
                else:
                    assert (tree / "draft.txt").read_text() == draft, "a draft was lost"
                    assert git(tree, "status", "--porcelain") == "?? draft.txt"
            code, row = ask("cleanup", task)
            assert code == 0, row
        except StopIteration:
            continue
        except AssertionError as error:
            findings.add("worktrees", f"{task} in step {step}: {error}")
    base = root / "repos" / NAME.replace("/", "__")
    git(base, "fsck", "--full")
    return tally


def main():
    asked = argparse.ArgumentParser()
    asked.add_argument("runner")
    asked.add_argument("--seed", type=int, default=int.from_bytes(os.urandom(4), "big"))
    asked.add_argument("--labs", type=int, default=4)
    asked.add_argument("--kills", type=int, default=75, help="for each lab")
    asked.add_argument("--switches", type=int, default=0)
    asked.add_argument("--worktrees", type=int, default=0)
    asked.add_argument("--known", default="")
    args = asked.parse_args()
    runner = Path(args.runner).resolve()
    print(f"seed {args.seed}", flush=True)
    findings = Findings()
    # The fixture mode accepts only a private folder with this name.
    with tempfile.TemporaryDirectory(prefix="blood-runner-", dir="/tmp") as trees, \
            tempfile.TemporaryDirectory(prefix="runner-crash-", dir="/tmp") as scratch, \
            concurrent.futures.ThreadPoolExecutor(args.labs + 2) as pool:
        work = {pool.submit(crash_turns, runner, f"{scratch}/lab{n}", args.seed, n, args.kills, findings): f"turns {n}"
                for n in range(args.labs)}
        if args.switches:
            work[pool.submit(crash_switches, runner, f"{scratch}/switch", args.seed, args.switches, findings)] = "switches"
        if args.worktrees:
            work[pool.submit(crash_worktrees, runner, trees, args.seed, args.worktrees, findings)] = "worktrees"
        moments = Counter()
        for done in concurrent.futures.as_completed(work):
            name = work[done]
            try:
                result = done.result()
            except Exception as error:
                findings.add("broken", f"{name}: {type(error).__name__}: {error}")
                continue
            tally = result[0] if isinstance(result, tuple) else result
            moments += tally
            print(f"{name}: {sum(tally.values())} kills", *(result[1:] if isinstance(result, tuple) else ()), flush=True)
    for name, count in sorted(moments.items()):
        print(f"  {count:4} {name}")
    known = {name for name in args.known.split(",") if name}
    for name, rows in sorted(findings.found.items()):
        print(f"{'KNOWN' if name in known else 'FAIL'} {name}: {len(rows)}")
        for row in rows[:12]:
            print("   ", row)
    gone, fresh = known - findings.found.keys(), findings.found.keys() - known
    if gone:
        print("These known failures did not happen, so take them out of --known:", *sorted(gone))
    if gone or fresh:
        print(f"Replay with --seed {args.seed} --labs {args.labs} --kills {args.kills}")
        raise SystemExit(1)
    print(f"PASS {sum(moments.values())} kills")


if __name__ == "__main__":
    main()
