"""One hosted worker's share of the use cases: what a company's people do in a working day, through the real hub.

Usage: cases.py WORKER BUILDS OUT PARTS, where PARTS are some of hour,busy,home,things, with TICO_SOURCE and TICO_PYTHON as tests/real_hub.py takes them.

The path is that of tico.py, and so are the checks of every turn. What differs:

- The computer with the runner is half of this machine. The runner, its scripted models and their commands have two
  processors of their own; the hub, the road and the person have the others. So a busy computer slows its runner and
  not the hub, as when they are two machines.
- `hour`, `busy` and `home` play one hour of twelve agents in two minutes: turns of mixed kinds that arrive at random
  moments, many at once. The moments, the kinds and every word come from a seed, the same for every build and for all
  three. script.py says what a turn is made of.
- `stop`, `steer`, `big`, `update` and `crash` are single things that happen to a turn."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import random
import re
import shutil
import signal
import statistics
import sys
import tempfile
import threading
import time
import traceback

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent.parent / "tests")]
import link  # noqa: E402
import script  # noqa: E402
import settings  # noqa: E402
import tico  # noqa: E402
from orders import orders  # noqa: E402
from tico import now  # noqa: E402

AGENTS = 12
# The kinds of an hour, in twentieths: a coding turn, a short question, a question right after an answer, a long
# written answer, and an answer with a picture.
SHARES = {"code": 8, "short": 4, "follow": 4, "reply": 2, "file": 2}
MIXES = {"hour": ("h", "far"), "busy": ("b", "far"), "home": ("l", "home")}  # the letter of its names, and its road
PATIENCE = 120
RENEWS = 10
OVER = 240  # a turn cut by a crash is given out again when its lease of 90 s has run out
STILL = ("queued", "leased", "running", "pending", "held", "uncertain")
MS = 1e6


def plan_hour(letter, seed, turns, seconds):
    """A list for each agent of (seconds from the start, or None and the seconds after its last answer, kind, name)."""
    pick = random.Random(seed)
    kinds = [kind for kind, share in SHARES.items() for _ in range(round(turns * share / 20))]
    follows = kinds.count("follow")
    kinds = [kind for kind in kinds if kind != "follow"]
    pick.shuffle(kinds)
    asked_again = set(pick.sample(range(len(kinds)), follows))
    free, agents = [0.] * AGENTS, [[] for _ in range(AGENTS)]
    for index, (at, kind) in enumerate(zip(sorted(pick.uniform(0, seconds) for _ in kinds), kinds, strict=True)):
        name = f"{letter}{seed}x{index}"
        idle = [agent for agent in range(AGENTS) if free[agent] <= at] or [min(range(AGENTS), key=free.__getitem__)]
        agent = pick.choice(idle)
        agents[agent].append((at, 0, kind, name))
        free[agent] = max(at, free[agent]) + script.parts(kind, name)[-1][0] / 1000 + 2
        if index in asked_again:
            gap = pick.uniform(1, 4)
            agents[agent].append((None, gap, "follow", name + "f"))
            free[agent] += gap + script.parts("follow", name + "f")[-1][0] / 1000 + 2
    return agents


def appears(path, what, seconds=tico.PATIENCE):
    """The words in a file that is written in one move, once it is there."""
    end = time.monotonic() + seconds
    while not path.exists() or not (words := path.read_text().split()):
        assert time.monotonic() < end, what
        time.sleep(.002)
    return words


def alive(pid):
    """Whether a process is there and still a running one."""
    try:
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] not in "ZX"
    except OSError:
        return False


class Agent(tico.Session):
    """One agent and the person who has its conversation open. Many are used at once, so none reads the relay."""

    def open(self):
        """The first message opens the conversation, and starts the agent's provider."""
        name = f"{self.place}first"
        message = self.bot.say(f"bench-do {name} short")
        self.conversation = message["conversation_id"]
        self.watch = tico.Watch(self.bot.hub, self.conversation)
        self.wait_for_reply(message, "short", 0, name)
        self.played(name)
        return self

    def post(self, work, name, patience=PATIENCE):
        """Post, and wait for the finished reply. What it took is worked out later, from `row`."""
        row = self.begin(work, name)
        return self.finish(row, patience)

    def begin(self, work, name, **more):
        if work == "file":
            tico.picture(self.computer.root / f"pictures/{name}.png", name)
        since, posted = len(self.watch.events), now()
        body = dict(text=f"bench-do {name} {work}", **more)
        message = self.bot.hub.call("POST", "chat/" + self.bot.slug, body)["message"]
        return dict(work=work, name=name, since=since, posted=posted, message=message)

    def finish(self, row, patience=PATIENCE):
        run, done = self.wait_for_reply(row["message"], row["work"], row["since"], row["name"], patience)
        return row | dict(run=run, done=done)

    def measured(self, row, requests):
        """The numbers and checks of tico.py for one turn among many."""
        mine = [one for one in requests if f"/attempts/{row['run']}/" in one["path"]]
        stored = self.answered(requests, "file", row["name"]) if row["work"] == "file" else None
        found = self.numbers(row["work"], row["name"], row["posted"], row["run"], row["done"], row["since"],
                             self.played(row["name"]), stored, mine, 0, 0, 0)
        return found

    def runs(self, message):
        return self.bot.hub.rows("SELECT a.* FROM attempts a JOIN jobs j ON j.id=a.job_id WHERE j.message_id=? "
                                 "ORDER BY a.generation, a.started_at, a.id", message["id"])

    def settled(self, message, patience=PATIENCE):
        """Every run of a message, once its job and all of them are over."""
        end = time.monotonic() + patience
        while True:
            jobs, runs = self.bot.hub.rows("SELECT state FROM jobs WHERE message_id=?", message["id"]), self.runs(message)
            if jobs and all(row["state"] not in STILL for row in jobs + runs):
                return runs
            assert time.monotonic() < end, f"never settled: {[row['state'] for row in jobs + runs]}"
            time.sleep(.1)

    def kept(self, run):
        """({piece of text: 0} in the hub's database for one run, what is wrong with them)."""
        rows = self.bot.hub.rows("SELECT seq, kind, payload FROM attempt_events WHERE attempt_id=? ORDER BY seq", run)
        words, wrong = tico.found_words((0, json.loads(row["payload"]).get("text") or "") for row in rows if row["kind"] == "delta")
        said = [f"{wrong} pieces are in the hub's database twice or out of order"] if wrong else []
        if [row["seq"] for row in rows] != list(range(1, len(rows) + 1)):
            said.append("the run's steps in the hub's database have gaps")
        return words, said

    def shown(self, since, run=None):
        """[(when, piece)] of the live text the person got, of one run or of all."""
        found = []
        for at, topic, data in self.watch.events[since:]:
            step = data.get("output") if topic == "runs" and run in (None, data.get("run_id")) else None
            if step and step["kind"] == "delta":
                found += [(at, int(word[1])) for word in script.WORD.finditer(step["payload"].get("text") or "")]
        return found

    def replies(self, work, name):
        """How often the finished reply is in the conversation now. Turns of one work can end with the same words."""
        page = self.bot.hub.call("GET", f"conversations/{self.conversation}/messages")["messages"]
        wanted = script.answer(work, name).strip()
        return sum((one.get("body") or "").strip() == wanted for one in page if str(one.get("sender_id", "")).startswith("bot:"))


def pooled(rows):
    """Turns of one kind as one row: {name: every value}."""
    names = {name for row in rows for name in row["times"]}
    return {name: [value for row in rows for value in row["times"].get(name, [])] for name in sorted(names)}


class Case:
    """One build with its runner up, for one use case."""

    def __init__(self, company, relay, computer, bots, road, config, worker):
        self.company, self.relay, self.computer, self.bots = company, relay, computer, bots
        self.road, self.config, self.worker, self.agents = road, config, worker, []

    def open(self, letter, count):
        """These agents, each with a conversation and a provider that has answered once. All start together."""
        self.agents = [Agent(self.relay, self.computer, bot, f"{letter}{index}", self.road)
                       for index, bot in enumerate(self.bots[:count])]
        with ThreadPoolExecutor(count) as pool:
            list(pool.map(Agent.open, self.agents))
        time.sleep(tico.QUIET)
        self.relay.take()
        return self.agents

    def close(self):
        for agent in self.agents:
            if agent.watch:
                agent.watch.close()

    def mix(self, case):
        letter = MIXES[case][0]
        plan = plan_hour(letter, self.worker, self.config["turns"], self.config["seconds"])
        *people, builder = self.open(letter + "o", AGENTS + 1)
        build = None
        if case == "busy":
            # One more agent runs a build, so the load comes from where it does in life: from a command of a turn, with
            # whatever limits this runner puts on one.
            build = builder.begin("build", f"{letter}build")
            appears(self.computer.root / f"turns/{letter}build.tools", "the build never began")
            time.sleep(1)
        sent, lost = link.packets()
        before, hub_before, begun = self.computer.mark(), tico.hub_cpu(self.company.hub), time.monotonic()

        def person(agent, turns):
            rows, answered = [], begun
            for at, gap, kind, name in turns:
                due = max(begun + at, answered) if at is not None else answered + gap
                time.sleep(max(0, due - time.monotonic()))
                row = agent.post(kind, name)
                # An agent that was still busy at the planned moment gets its message as soon as it has answered.
                rows.append((agent, row | dict(late=row["posted"] / 1e9 - (begun + at if at is not None else due))))
                answered = time.monotonic()
            return rows

        with ThreadPoolExecutor(AGENTS) as pool:
            rows = [row for each in list(pool.map(person, people, plan)) for row in each]
        lasted = time.monotonic() - begun
        requests, opened, up, down = [], 0, 0, 0
        wanted, end = {row["name"] for _, row in rows if row["work"] == "file"}, time.monotonic() + 10
        while True:
            time.sleep(tico.QUIET)
            found, new, more, got = self.relay.take()
            requests += found
            opened, up, down = opened + new, up + more, down + got
            wanted -= {name for name in wanted for one in found if tico.kind_of(one) == "file" and f"{name}.png" in one["path"]}
            if not wanted or time.monotonic() > end:
                break
        after, hub_after = self.computer.mark(), tico.hub_cpu(self.company.hub)
        sent_after, lost_after = link.packets()
        used = after["cpu_ms"] + after["gone_ms"] - before["cpu_ms"] - before["gone_ms"]
        kinds, wrong, kept, last = {}, [], 0, {agent: agent.played(f"{agent.place}first")["process"] for agent in people}
        for agent, row in rows:
            process = agent.played(row["name"])["process"]
            kept, last[agent] = kept + (process == last[agent]), process
            found = agent.measured(row, requests)
            kinds.setdefault(row["work"], []).append(found)
            wrong += [f"{row['work']} {row['name']}: {line}" for line in found["wrong"]]
        if build:
            (self.computer.root / f"turns/{letter}build.release").touch()
            build = builder.finish(build)
            time.sleep(tico.QUIET)
            wrong += [f"build: {line}" for line in builder.measured(build, requests + self.relay.take()[0])["wrong"]]
        return dict(turns=len(rows), lasted=lasted, wrong=wrong, between=(before["at"], after["at"]),
                    kinds={kind: pooled(each) for kind, each in kinds.items()},
                    count={kind: len(each) for kind, each in kinds.items()},
                    no_picture=len(wanted), late=max(row["late"] for _, row in rows), packets=sent_after - sent, packets_lost=lost_after - lost,
                    refused=[f"{one['status']} {one['method']} {one['path'][:90]}" for one in requests if one["status"] >= 400],
                    totals=dict(cpu_s=used / 1000, hub_cpu_s=(hub_after - hub_before) / 1000, requests=len(requests),
                                connections=opened, kept_providers=kept / len(rows), up_mb=up / 1e6, down_mb=down / 1e6))

    def stop(self, agent, number):
        """A person presses Stop while the agent runs a command. A runner hears so from its next renewal of the turn. The hub
        hints at that at once, but a runner that does not know the hint renews every RENEWS seconds, so the presses are spread
        evenly over that time."""
        name = f"s{self.worker}x{number}"
        row = agent.begin("stop", name)
        tool = int(appears(self.computer.root / f"turns/{name}.tools", "the command never began")[0])
        time.sleep(.5 + RENEWS * (number + random.Random(name).random()) / self.config["things"])
        [run] = agent.runs(row["message"])
        ended = []

        def watch_tool():
            end = time.monotonic() + PATIENCE
            while alive(tool) and time.monotonic() < end:
                time.sleep(.001)
            ended.append(now())

        looking = threading.Thread(target=watch_tool)
        looking.start()
        pressed, since = now(), len(agent.watch.events)
        agent.bot.hub.call("POST", f"bots/{agent.bot.slug}/stop", dict(run_id=run["id"]))
        shown = agent.watch.until(lambda: next((at for at, topic, data in agent.watch.events[since:] if topic == "runs"
                                                and data.get("run_id") == run["id"] and data.get("state", "running") not in STILL), None),
                                  since, "the turn shown as stopped")
        looking.join()
        assert not alive(tool), "the command still runs"
        runs, model = agent.settled(row["message"]), agent.played(name)
        words, wrong = agent.kept(run["id"])
        written = [int(detail[1][:4]) for (_, what, detail), _ in zip(script.parts("stop", name), model["stamps"]) if what == "piece"]
        if missing := len(set(written) - words.keys()):
            wrong.append(f"{missing} pieces of text written before the stop are not in the hub's database")
        if len(runs) != 1 or runs[0]["state"] in ("completed", "done", "succeeded") or model["status"] != "interrupted":
            wrong.append(f"the stopped turn ended as {[one['state'] for one in runs]}, the model's as {model['status']}")
        after = agent.post("short", name + "n")
        return dict(times=dict(stopped=[(shown - pressed) / MS], tool_gone=[(ended[0] - pressed) / MS]), after=after, wrong=wrong,
                    press=(run["id"], pressed, ended[0]))

    def steer(self, agent, number):
        """A person sends three messages while a turn runs. How soon does the agent have each?"""
        name = f"t{self.worker}x{number}"
        row = agent.begin("steady", name)
        asked, pick = int(appears(self.computer.root / f"turns/{name}.asked", "the model was never asked")[0]), random.Random(name)
        waits, wrong, into, sent = [], [], 0, []
        for at in (2, 5, 8):
            time.sleep(max(0, asked / 1e9 + at + pick.uniform(0, 1) - time.monotonic()))
            sent.append(agent.begin("short", f"{name}s{at}", delivery="steer"))
        row = agent.finish(row)
        for one in sent:
            path = self.computer.root / f"turns/{one['name']}"
            steered, new = path.with_suffix(".steered"), path.with_suffix(".asked")
            end = time.monotonic() + PATIENCE
            while not steered.exists() and not new.exists():
                assert time.monotonic() < end, "a message sent in a turn never reached the agent"
                time.sleep(.01)
            got = [int(line) for file in (steered, new) if file.exists() for line in file.read_text().split()]
            into += steered.exists()
            waits.append((min(got) - one["posted"]) / MS)
            agent.settled(one["message"])
            time.sleep(.5)
            got = [line for file in (steered, new) if file.exists() for line in file.read_text().split()]
            if len(got) != 1:
                wrong.append(f"the agent got one message {len(got)} times")
        return dict(times=dict(got=waits), row=row, into=into, sent=len(sent), wrong=wrong)

    def leave(self, how):
        """Send the runner a signal and start it again the moment it has ended. (asked, ended)."""
        computer, asked = self.computer, now()
        computer.leave_probe()
        os.kill(computer.pid, how)
        end = time.monotonic() + PATIENCE
        while computer.process.poll() is None:
            assert time.monotonic() < end, "the runner did not end"
            time.sleep(.002)
        ended, computer.process = now(), None
        computer.start()
        return asked, ended

    def update(self, agent, other, number):
        """The runner is asked to end for a newer one while a turn runs, and another agent gets a message meanwhile."""
        name = f"p{self.worker}x{number}"
        row = dict(before=agent.replies("steady", name)) | agent.begin("steady", name)
        asked = int(appears(self.computer.root / f"turns/{name}.asked", "the model was never asked")[0])
        time.sleep(max(0, asked / 1e9 + 4 + random.Random(name).uniform(0, 1) - time.monotonic()))
        with ThreadPoolExecutor(1) as pool:
            second = pool.submit(lambda: (time.sleep(.3), other.post("short", name + "o", OVER))[1])
            told, ended = self.leave(signal.SIGTERM)
            reply, wrong, shown = self.reply_after(agent, row), [], agent.shown(row["since"])
            second = second.result()
        runs = agent.settled(row["message"], OVER)
        again = len((self.computer.root / f"turns/{name}.log").read_text().split("asked")) - 2
        self.check_runs(agent, row, runs, wrong)
        moments = [at for at, _ in shown if at > told] + [reply]
        return dict(times=dict(away=[(ended - told) / MS], silence=[max(b - a for a, b in zip([told] + moments, moments)) / MS],
                               reply=[(reply - told) / MS]), other=second, again=again, runs=len(runs), wrong=wrong,
                    shown_twice=len(shown) - len({word for _, word in shown}))

    def crash(self, agent, number):
        """The runner is killed in the middle of a turn and started again at once."""
        name = f"c{self.worker}x{number}"
        row = dict(before=agent.replies("steady", name)) | agent.begin("steady", name)
        asked = int(appears(self.computer.root / f"turns/{name}.asked", "the model was never asked")[0])
        time.sleep(max(0, asked / 1e9 + 4 + random.Random(name).uniform(0, 1) - time.monotonic()))
        killed, _ = self.leave(signal.SIGKILL)
        reply, wrong = self.reply_after(agent, row), []
        runs = agent.settled(row["message"], OVER)
        first, *later = (self.computer.root / f"turns/{name}.log").read_text().split("asked")[1:]
        written = dict(map(int, line.split()) for line in first.splitlines()[1:] if len(line.split()) == 2)
        words, _ = agent.kept(runs[0]["id"])
        lost = [at for number, at in written.items() if number not in words and at <= killed]
        self.check_runs(agent, row, runs, wrong)
        shown = agent.shown(row["since"])
        after = [at for at, _ in shown if at > killed + 2e8] + [reply]
        return dict(times=dict(text_again=[(after[0] - killed) / MS], reply=[(reply - killed) / MS]), again=len(later), runs=len(runs),
                    lost=len(lost), lost_ms=(killed - min(lost)) / MS if lost else 0, wrong=wrong,
                    shown_twice=len(shown) - len({word for _, word in shown}))

    def reply_after(self, agent, row):
        """When the finished reply was on the stream, whichever run wrote it."""
        wanted = script.answer(row["work"], row["name"]).strip()
        return agent.watch.until(lambda: next((at for at, topic, data in agent.watch.events[row["since"]:] if topic == "messages"
                                               and ((data.get("message") or {}).get("body") or "").strip() == wanted
                                               and str(data["message"].get("sender_id", "")).startswith("bot:")), None),
                                 row["since"], "the finished reply after a restart", OVER)

    def check_runs(self, agent, row, runs, wrong):
        """Any number of runs may have tried. The last ended well and has all the text, and the person has one reply."""
        whole = {int(detail[1][:4]) for _, what, detail in script.parts(row["work"], row["name"]) if what == "piece"}
        if runs[-1]["state"] not in ("completed", "done", "succeeded"):
            wrong.append(f"the runs ended as {[run['state'] for run in runs]}")
        elif missing := len(whole - agent.kept(runs[-1]["id"])[0].keys()):
            wrong.append(f"{missing} pieces of the run that ended well are not in the hub's database")
        for run in runs:
            wrong += agent.kept(run["id"])[1]
            twice = tico.found_words((at, f"{word:04d}-") for at, word in agent.shown(row["since"], run["id"]))[1]
            if twice:
                wrong.append(f"{twice} pieces of one run reached the person twice or out of order")
        if (count := agent.replies(row["work"], row["name"]) - row["before"]) != 1:
            wrong.append(f"the finished reply is there {count} times")

    def things(self):
        """The single things, one after another. One row for each."""
        count, rows = self.config["things"], []
        agent, other = self.open("e", 2)

        def row(case, made, **more):
            """`row`, `after` and `other` in what a thing gives are whole turns, checked like any other."""
            time.sleep(tico.QUIET)
            requests = self.relay.take()[0]
            for one in made:
                if "press" in one:
                    run, pressed, gone = one.pop("press")
                    told = [request["answered"] for request in requests if request["path"].endswith(f"/attempts/{run}/renew") and request["arrived"] > pressed]
                    one["times"]["obeyed"] = [(gone - min(told)) / MS] if told and min(told) < gone else []
                for key, who in (("row", agent), ("after", agent), ("other", other)):
                    if key in one:
                        found = who.measured(one.pop(key), requests)
                        one["wrong"] += [f"{key}: {line}" for line in found["wrong"]]
                        if key != "row":
                            one["times"][f"{key}_first"] = found["times"]["added"]
            rows.append(dict(case=case, turns=len(made), times=pooled(made), wrong=[line for one in made for line in one["wrong"]],
                             counts={key: [one[key] for one in made] for key in made[0] if key not in ("times", "wrong")}, **more))

        row("stop", [self.stop(agent, number) for number in range(count)])
        row("steer", [self.steer(agent, number) for number in range(max(1, count - 1))])
        before, big = self.computer.mark(), [agent.post("big", f"g{self.worker}x{number}") for number in range(count)]
        after = self.computer.mark()
        time.sleep(tico.QUIET)
        requests, _, up, _ = self.relay.take()
        found = [agent.measured(one, requests) for one in big]
        used = after["cpu_ms"] + after["gone_ms"] - before["cpu_ms"] - before["gone_ms"]
        rows.append(dict(case="big", turns=count, times=pooled(found), wrong=[line for one in found for line in one["wrong"]], counts={},
                         totals=dict(cpu_ms=used / count, up_kb=up / 1000 / count), between=(before["at"], after["at"]),
                         samples=self.computer.seen()))
        row("update", [self.update(agent, other, number) for number in range(max(1, count - 1))])
        row("crash", [self.crash(agent, number) for number in range(max(1, count // 2))])
        return rows


def halves():
    """(the hub's processors, the runner's). Two that share a core stay together where the kernel names them."""
    have = sorted(os.sched_getaffinity(0))
    assert len(have) >= 4, "a use case needs four processors"
    text = Path(f"/sys/devices/system/cpu/cpu{have[-1]}/topology/thread_siblings_list").read_text()
    pair = [number for number in map(int, re.findall(r"\d+", text)) if number in have]
    pair = sorted(pair) if len(set(pair)) == 2 else have[-2:]
    return [number for number in have if number not in pair], pair


def memory(row, samples):
    """The highest memory between the two moments of a row, in MiB, and how busy the whole machine was."""
    begin, end = row.pop("between")
    inside = [one for one in samples if begin <= one["at"] <= end]
    sizes = [one for one in inside if "pss_kib" in one]
    row["totals"] |= dict(peak_pss_mib=max(one["pss_kib"] for one in sizes) / 1024,
                          peak_total_pss_mib=max(one["pss_kib"] + one["provider_pss_kib"] for one in sizes) / 1024,
                          machine_busy_percent=100 * (inside[-1]["busy"] - inside[0]["busy"]) / (inside[-1]["whole"] - inside[0]["whole"]))


def main():
    worker, folder, out, parts = int(sys.argv[1]), Path(sys.argv[2]).resolve(), Path(sys.argv[3]), sys.argv[4].split(",")
    config = settings.load()
    plan = config["cases"]
    builds = [dict(build, folder=folder / build["label"]) for build in config["builds"]]
    hub_side, link.CPUS = halves()
    os.sched_setaffinity(0, hub_side)
    import real_hub  # it reads TICO_SOURCE and TICO_PYTHON as it is imported
    root = Path(tempfile.mkdtemp(prefix="acme-", dir=os.environ["RUNNER_TEMP"]))
    python = root / "scripted-model"
    shutil.copy(Path("/usr/bin/python3").resolve(), python)
    out.mkdir(parents=True, exist_ok=True)
    cpu = re.search(r"model name\s*: (.*)", Path("/proc/cpuinfo").read_text())
    rows, failed = [], 0
    keep = lambda: (out / f"worker-{worker}.json").write_text(json.dumps(rows, indent=1))
    print("worker", worker, cpu and cpu[1], "hub on", hub_side, "runner on", link.CPUS, flush=True)
    link.build()
    company = real_hub.Company(root, builds[0]["folder"] / "runner", None)
    relay = tico.Relay(company.hub)
    computers = {}
    try:
        rows.append(dict(tico.free_threaded(company.hub), worker=worker))
        link.choose("near")
        for build in builds:
            computer = tico.computer_of(real_hub, company, build, python).enrol()
            computer.env["TICO_STOP_DRAIN"] = "1"  # a stop lets running turns end, as an update does
            computer.start()
            computers[build["label"]] = computer, [computer.bot(f"{build['label']}-{index}") for index in range(AGENTS + 1)]
            tico.reported(company.hub, computer, build)
            assert computer.stop() == 0, "the runner did not stop cleanly"
        places = orders(len(builds))
        for step, case in enumerate(parts):
            road = MIXES[case][1] if case in MIXES else "far"
            for place, index in enumerate(places[(worker + step) % len(places)]):
                label, began = builds[index]["label"], time.monotonic()
                computer, bots = computers[label]
                where = dict(worker=worker, build=label, kind="case", road=road, place=place, cpu=cpu and cpu[1])
                running = Case(company, relay, computer, bots, road, plan, worker)
                try:
                    link.choose(road)
                    seen = link.check(road)
                    computer.start()
                    made = running.things() if case == "things" else [dict(running.mix(case), case=case)]
                    running.close()
                    assert computer.stop() == 0, "the runner did not stop cleanly"
                    for row in made:
                        if "between" in row:
                            memory(row, row.pop("samples", computer.samples))
                        failed += bool(row["wrong"])
                        rows.append(where | dict(road_seen=seen) | row)
                        print(f"  {label} {row['case']}", json.dumps(row.get("totals") or row.get("counts"))[:400],
                              {kind: round(statistics.median(times["first"])) for kind, times in row.get("kinds", {}).items()},
                              {name: [round(value) for value in values][:6] for name, values in row.get("times", {}).items()},
                              *row["wrong"][:5], flush=True)
                except Exception as error:
                    failed += 1
                    traceback.print_exc()
                    if computer.log.exists():
                        print(computer.log.read_text(errors="replace")[-3000:], flush=True)
                    rows.append(where | dict(case=case, failed=str(error)[:800] or repr(error)))
                    running.close()
                    if computer.process is not None:
                        computer.kill()
                finally:
                    # A build whose runner died would go on by itself.
                    for path in (computer.root / "turns").glob("*.tools"):
                        for pid in map(int, path.read_text().split()):
                            if Path(f"/proc/{pid}/comm").exists() and Path(f"/proc/{pid}/comm").read_text().strip() in ("sh", "sleep"):
                                os.kill(pid, signal.SIGKILL)
                        path.unlink()
                keep()
                print(f"{case} {label} {time.monotonic() - began:.0f} s", flush=True)
        failed += not tico.still_free(company.hub)
    finally:
        company.close_computers()
        relay.close()
        company.hub.stop()
    raise SystemExit(1 if failed else 0)


if __name__ == "__main__":
    main()
