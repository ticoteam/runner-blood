"""How long a person waits for an agent when the model takes no time: short messages to agents on one computer.

rush.py runs this after its rushes, on the same hub, road and processors, with the same published Codex. The model
answers a ping at once with a few words, so what is left is Tico's own time, the runner's, Codex's and the road's. Here
the person is far away too: their messages and their live stream cross 40 ms there and back, as the runner's do.

A ping has one of three temperatures, and the kernel's list of Codex processes proves which:

  computer   the runner has just started, and no Codex runs for anybody
  agent      the runner is at work, but no Codex runs for this agent
  warm       the agent's Codex was kept from its last turn

BURSTS of 1, 5, 20 and 40 agents are pinged within a second, in all three. Then comes a steady stream: pings at random
moments, one in four to an agent that was quiet, while CODERS other agents do the coding turns of the rush."""
from concurrent.futures import ThreadPoolExecutor
import copy
import http.client
import json
import os
import random
import secrets
import threading
import time
import traceback

import hubtrace
import link
import rush
import script
import tico
from tico import now
from tico_table import rank

PLACES = 20  # turns at once, as the runners' own rule gives an ordinary computer
BURSTS = (5, 20, 40)
PEOPLE = 20
SHAPES = "two people", "twenty people"
MANY, CODERS, REGULARS = max(BURSTS), 10, 8
SPREAD = 21  # seconds that each coding turn lasts at least, by its script
APART = 3  # seconds between two pings to one agent of the steady stream, at least
PATIENCE = 180
MS = 1e6
WAY = link.ROADS["far"][0] * MS
# The steps from a message to its first words. Each ends where the next begins, so they add up.
STEPS = ("hub_has", "told", "claimed", "running", "asked", "uploaded", "shown")


class Agent(rush.Agent):
    """An agent whose person is far away."""
    looks = False

    def meet(self):
        """The first message, long before. It opens the conversation and nobody measures it."""
        self.open()
        self.watch.close()
        return self

    def sit_down(self):
        if self.looks:
            return self
        self.watch = tico.Watch(self.bot.hub, self.conversation, link.PERSON)
        self.line = http.client.HTTPConnection("127.0.0.1", self.bot.hub.port, timeout=60, source_address=(link.PERSON, 0))
        self.looks = True
        return self

    def leave(self):
        """Close the page. What was on it stays, to be judged."""
        if self.looks:
            self.watch.close()
            self.line.close()
        self.looks = False

    def ask(self, method, path, body=None, **headers):
        self.line.request(method, path, body, {"Authorization": "Bearer " + self.bot.hub.owner, **headers})
        answer = self.line.getresponse()
        said = answer.read()
        assert answer.status < 300, f"{method} {path}: {answer.status} {said[:300]}"
        return said

    def ping(self, name, at):
        """Write at that moment, and wait for the finished answer. The web app has its connection open by then."""
        time.sleep(max(0, at - .5 - time.monotonic()))
        self.line.close()  # the hub closes a line that was quiet for five seconds, so begin a new one
        self.ask("GET", "/healthz")
        time.sleep(max(0, at - time.monotonic()))
        body, headers = json.dumps(dict(text=f"bench-do {name} ping")), {"Content-Type": "application/json", "Idempotency-Key": secrets.token_hex(12)}
        since, posted = len(self.watch.events), now()
        message = json.loads(self.ask("POST", "/api/v2/chat/" + self.bot.slug, body, **headers))["message"]
        return self.finish(dict(work="ping", name=name, since=since, posted=posted, stored=now(), message=message, late=(posted / 1e9 - at) * 1000), PATIENCE)


def line_of(hub):
    """Milliseconds to connect to the hub from the person's address. Any other length ends the pings."""
    found = []
    for _ in range(5):
        line, begin = http.client.HTTPConnection("127.0.0.1", hub.port, timeout=10, source_address=(link.PERSON, 0)), time.monotonic()
        line.connect()
        found.append((time.monotonic() - begin) * 1000)
        line.close()
    trip = sorted(found)[2]
    assert 2 * WAY / MS <= trip <= 2 * WAY / MS + 3, f"the person's line takes {trip:.1f} ms there and back"
    return trip


def plan(worker, count, turns):
    """[(second, a regular agent's number, or None for one that was quiet)] of a steady stream as long as `turns` coding turns."""
    pick = random.Random(f"pings {worker}")
    quiet, last, made = set(pick.sample(range(count), count // 4)), [-APART] * REGULARS, []
    for number, at in enumerate(sorted(pick.uniform(1, SPREAD * turns) for _ in range(count))):
        if number in quiet:
            made.append((at, None))
            continue
        free = [one for one in range(REGULARS) if at - last[one] >= APART] or [min(range(REGULARS), key=last.__getitem__)]
        chosen = pick.choice(free)
        last[chosen] = at
        made.append((at, chosen))
    return made


def asks(claims, since):
    """How a runner asked for work, from the first message to the last turn that was given out."""
    claims = sorted(claims, key=lambda one: one["arrived"])
    gave = [one for one in claims if one["status"] == 200 and json.loads(one["answer"]).get("attempt")]
    if not gave:
        return {}
    last = max(one["answered"] for one in gave)
    during = [one for one in claims if one["answered"] >= since and one["arrived"] < last]
    # Only between two asks of which the first got a turn: after an empty answer nobody needs to hurry.
    gaps = [(two["arrived"] - one["answered"] - 2 * WAY) / MS for one, two in zip(during, during[1:]) if one in gave]
    return dict(claims=len(during), claims_empty=sum(one not in gave for one in during), hub_claim_ms=sum(one["answered"] - one["arrived"] for one in gave) / len(gave) / MS,
                claim_gap_ms=sum(gaps) / max(1, len(gaps)), claims_open=max(sum(one["arrived"] <= other["arrived"] < one["answered"] for one in during) for other in during))


class Pings:
    def __init__(self, config, real_hub, company, relay, builds, root, worker, hub_side):
        self.config, self.hub, self.relay, self.worker, self.hub_side = config, company.hub, relay, worker, hub_side
        self.computers, self.agents, self.letters = {}, {}, {}
        quiet = config["count"] // 4
        self.open = bool(os.environ.get("PEOPLE_OPEN"))
        # Tico lets one person have 24 requests open, so two people share the agents. Neither ever writes to more than 20 at once.
        self.hub.call("POST", "access/humans", dict(name="Ben", email="ben@acme.example"))
        ben = copy.copy(self.hub)
        ben.owner = self.hub.second
        self.members()
        assert quiet <= 2 * MANY - CODERS - REGULARS, "the steady stream needs more quiet agents than there are"
        for index, build in enumerate(builds):
            began, label, letter = time.monotonic(), build["label"], chr(ord("a") + index)
            computer = self.computers[label] = rush.with_codex(real_hub, company, dict(build, label=label + "-p"), root, PLACES)

            def hire(number):
                slug = f"{label}-p{number}"
                bot = computer.bot(slug)
                if number >= MANY:
                    self.give(bot, number - MANY)
                elif number % 2:
                    bot.hub = ben
                return Agent(root / "model", relay, computer, bot, f"{letter}m{number}x", "far")

            with ThreadPoolExecutor(4) as pool:
                (computer.root / "origins").mkdir()
                agents = list(pool.map(hire, range(2 * MANY)))
            computer.start()
            with ThreadPoolExecutor(14) as pool:
                list(pool.map(Agent.meet, agents))
            tico.reported(company.hub, computer, build)
            assert computer.stop() == 0, "the runner did not stop cleanly"
            self.agents[label], self.letters[label] = agents, letter
            print(f"set up the pings of {label} {time.monotonic() - began:.0f} s", flush=True)
        self.closed()
        self.ids = {row["slug"]: row["id"] for row in self.hub.rows("SELECT id, slug FROM bots")}

    def members(self):
        """Twenty made-up members of the company: five in no group, five in one, five in a group within it, five in another."""
        self.people = [self.hub.call("POST", "access/humans", dict(name=f"Person {number:02}", email=f"person{number:02}@acme.example"))["person"]
                       for number in range(PEOPLE)]
        self.seats, self.groups = [], [None]
        for number in range(PEOPLE):
            seat = copy.copy(self.hub)
            seat.owner = f"{self.hub.second}-{number:02}"
            self.seats.append(seat)
        for place, name, parent in ((1, "Field", None), (2, "Field North", 1), (3, "Desk", None)):
            group = self.hub.call("POST", "groups", dict(name=name, add=dict(people=self.people[place::4]), **({"parent": self.groups[parent]} if parent else {})))
            self.groups.append(group["id"])

    def give(self, bot, number):
        """An agent to one of the twenty. Unless all are open: a fifth stay open to everyone, two fifths are only for that
        person, a fifth only for their group, and a fifth can be seen by everyone and read by the wider group."""
        person, kind = number % PEOPLE, number % 5
        bot.hub = self.seats[person]
        bot.person, bot.kind, bot.secret = person, kind, False
        if self.open or not kind:
            return
        group = self.groups[person % 4]
        if group is None or kind in (1, 4):
            named = dict(people=[self.people[person]])
        else:
            named = dict(teams=[self.groups[1] if kind == 3 and person % 4 == 2 else group])
        bot.secret = not (kind == 3 and group)
        was = self.hub.call("GET", f"bots/{bot.slug}/access")
        self.hub.call("PUT", f"bots/{bot.slug}/access", dict(see=named if bot.secret else dict(everyone=True), read=named, write=named, revision=was["revision"]))

    def closed(self):
        """Nobody reads the chat of another, and everyone their own. So a page without it is no page that failed."""
        for agents in self.agents.values():
            mine = agents[MANY:]
            for number, agent in enumerate(mine):
                other = mine[(number + 1) % len(mine)]
                assert agent.bot.hub.call("GET", f"conversations/{agent.conversation}/messages")["messages"], "a person cannot read their own chat"
                try:
                    agent.bot.hub.call("GET", f"conversations/{other.conversation}/messages")
                except Exception as refusal:
                    assert getattr(refusal, "status", 0) in (403, 404), refusal
                else:
                    raise AssertionError("a person reads the chat of another")
        print("nobody of the twenty reads the chat of another", flush=True)

    def leaked(self, agents, agent):
        """What a page showed that its person may not see: another's chat, or an agent that is hidden from them."""
        if not hasattr(agent.bot, "person"):
            others, hidden = [one for one in agents if one.bot.hub.owner != agent.bot.hub.owner and agent.bot.hub.owner != self.hub.owner], []
        else:
            others = [one for one in self.agents[self.label] if one.bot.hub.owner != agent.bot.hub.owner]
            me = self.people[agent.bot.person]
            hidden = [one for one in others if getattr(one.bot, "secret", False) and self.apart(one.bot, me)]
        told = json.dumps([(topic, data) for _, topic, data in agent.watch.events])
        return [f"its page showed the chat of {one.bot.slug}" for one in others if one.conversation in told] + \
               [f"its page showed the hidden agent {one.bot.slug}" for one in hidden if f'"{one.bot.slug}"' in told or self.ids[one.bot.slug] in told]

    def apart(self, bot, me):
        """Whether this person is outside the audience of a hidden agent, as `give` set it."""
        number = self.people.index(me)
        if bot.kind == 2 and bot.person % 4:
            return number % 4 not in ((1, 2) if bot.person % 4 == 1 else (bot.person % 4,))  # Field North is within Field
        return number != bot.person

    def of(self, label):
        """(the rows of one build, what stopped it)."""
        computer, agents, began, made, error = self.computers[label], self.agents[label], time.monotonic(), [], None
        self.label, self.computer, self.name = label, computer, f"{self.letters[label]}{self.worker}p"
        try:
            link.person(True)
            trip = line_of(self.hub)
            # One shape at a time has its pages open and its providers warm, and they take turns: a b b a.
            for turn, load in enumerate(BURSTS):
                for round_, shape in enumerate((0, 1, 1, 0) if (self.worker + turn) % 2 else (1, 0, 0, 1)):
                    self.shape = SHAPES[shape]
                    agents_ = agents[MANY * shape:][:load]
                    made += self.life([("computer", agents_)] + [("warm", agents_)] * 3, f"{turn}{round_}")
            for row in made:
                row["person_ms"] = trip
        except Exception as problem:
            traceback.print_exc()
            error = str(problem)[:800] or repr(problem)
        finally:
            link.person(False)
            for agent in agents:
                agent.leave()
        if error and computer.process is not None:
            # What was measured before it is thrown away with it: the runner that did it is gone.
            computer.samples = computer.seen()
            computer.kill()
        for row in made:
            said = {name: (round(rank(values, 50)), round(max(values))) for name, values in row["times"].items() if values}
            steps = {name: round(sum(values) / len(values)) for name, values in row["steps"].items() if values}
            print(f"  {label} {row['shape']} {row['case']} {row['load']}", said, "steps", steps, "had", row["had"], "waited", [round(ms) for ms in row["waited"]][:20],
                  json.dumps({name: round(value, 1) for name, value in row["totals"].items()}),
                  "LIVE", json.dumps({name: round(value, 1) for name, value in row["live"].items() if isinstance(value, (int, float))}), *row["wrong"][:6], flush=True)
        print(f"pings {label} {time.monotonic() - began:.0f} s", flush=True)
        return made, error

    def up(self):
        """Start the runner, and wait until it listens to the hub and the hub has heard from it."""
        self.relay.take()
        self.relay.reader.told.clear()
        self.computer.start()
        end, heard, listens = time.monotonic() + 40, False, False
        while not (heard and listens):
            assert time.monotonic() < end, "the runner never came up"
            time.sleep(.05)
            heard = heard or any("/heartbeat" in one["path"] and one["status"] < 300 for one in self.relay.take()[0])
            listens = listens or any(what == "ready" for _, what, _ in self.relay.reader.told)
        time.sleep(.5)

    def down(self, found):
        assert self.computer.stop() == 0, "the runner did not stop cleanly"
        return [self.judged(one) for one in found]

    def life(self, bursts, mark):
        """One runner from its start to its end, and the bursts it gets."""
        everyone, found = list(dict.fromkeys(agent for _, agents in bursts for agent in agents)), []
        with ThreadPoolExecutor(MANY) as pool:
            for agent in everyone:
                agent.leave()
            self.up()
            for number, (heat, agents) in enumerate(bursts):
                # Only the people of this burst look at their agents.
                list(pool.map(Agent.sit_down, agents))
                time.sleep(tico.QUIET)
                pick = random.Random(f"pings {self.worker} {mark[0]} {heat} {number}")
                moments = [0] + [pick.uniform(0, 1) for _ in agents[1:]]
                pick.shuffle(moments)
                names = [f"{self.name}{mark}x{number}x{index}" for index in range(len(agents))]
                begun = time.monotonic() + .8
                found.append(self.watched(heat, len(agents), lambda: list(zip(agents, pool.map(
                    lambda agent, name, at: agent.ping(name, begun + at), agents, names, moments), strict=True))))
                if number + 1 < len(bursts):
                    for agent in set(agents) - set(bursts[number + 1][1]):
                        agent.leave()
        rows = self.down(found)
        for agent in everyone:
            agent.leave()
        return rows

    def watched(self, heat, load, work):
        """Do it, with everything written down that is needed to judge it later."""
        self.relay.take()
        self.relay.reader.told.clear()
        kept = self.computer.starts()
        before, there, here, hub = self.computer.mark(), rush.busy(self.hub_side), rush.busy(link.CPUS), tico.hub_cpu(self.hub)
        trace = hubtrace.Trace(self.hub)
        pairs = work()
        ended, hub = now(), tico.hub_cpu(self.hub) - hub
        there, here = (there, rush.busy(self.hub_side)), (here, rush.busy(link.CPUS))
        # The last requests about a turn come after its answer.
        time.sleep(tico.QUIET)
        after, starts = self.computer.mark(), self.computer.starts()
        requests, _, up, down = self.relay.take()
        live = trace.told(min(row["posted"] for _, row in pairs), max(row["done"] for _, row in pairs), len(pairs))
        told, self.relay.reader.told[:] = list(self.relay.reader.told), []
        return dict(heat=heat, load=load, pairs=pairs, before=before, after=after, there=there, here=here, kept=kept, starts=starts,
                    requests=requests, told=told, up=up, down=down, ended=ended, hub_ms=hub, live=live, shape=self.shape)

    def steady(self):
        agents, turns = self.agents[self.label], self.config["turns"]
        coders, regulars = agents[:CODERS], agents[CODERS:CODERS + REGULARS]
        moments = plan(self.worker, self.config["count"], turns)
        quiet = iter(agents[MANY:] + agents[CODERS + REGULARS:MANY])
        chosen = [regulars[number] if number is not None else next(quiet) for _, number in moments]
        everyone = list(dict.fromkeys(coders + regulars + chosen))
        heads = [rush.git(agent.folder, "rev-parse", "main") for agent in coders]
        locks = {agent: threading.Lock() for agent in everyone}
        for agent in everyone:
            agent.leave()
        with ThreadPoolExecutor(CODERS + len(chosen)) as pool:
            self.up()
            list(pool.map(Agent.sit_down, everyone))
            begun = time.monotonic() + .8
            list(pool.map(lambda agent, number: agent.ping(f"{self.name}before{number}", begun), regulars, range(REGULARS)))
            time.sleep(tico.QUIET)
            begun, pick = time.monotonic() + .8, random.Random(f"coders {self.worker}")
            late = [pick.uniform(0, 1) for _ in coders]

            def code(agent, number):
                time.sleep(max(0, begun + late[number] - time.monotonic()))
                return [(agent, agent.post("rush", f"{self.name}codes{number}x{turn}", PATIENCE)) for turn in range(turns)]

            def ping(agent, number):
                # Its person waits for an answer before writing again.
                with locks[agent]:
                    return agent, agent.ping(f"{self.name}steady{number}", begun + moments[number][0])

            def both():
                coding = [pool.submit(code, agent, number) for number, agent in enumerate(coders)]
                pinging = [pool.submit(ping, agent, number) for number, agent in enumerate(chosen)]
                self.coded = [row for one in coding for row in one.result()]
                return [one.result() for one in pinging]

            found = self.watched("steady", len(chosen), both)
        found["coded"], found["heads"] = self.coded, dict(zip(coders, heads))
        end = time.monotonic() + 30
        while (open_ := [agent for agent in coders if rush.git(agent.origin, "rev-parse", "main") != rush.git(agent.folder, "rev-parse", "HEAD")]) \
                and time.monotonic() < end:
            time.sleep(.2)
        found["open"] = open_
        return self.down([found])

    def judged(self, found):
        """The row of one burst or stream, from what was written down."""
        requests, wrong, steps, times = found["requests"], [], {}, {}
        agents = list(dict.fromkeys(agent for agent, _ in found["pairs"] + found.get("coded", [])))
        first_ping = min(row["posted"] for _, row in found["pairs"])
        claims = [one for one in requests if one.get("answer") and one["status"] == 200]
        had, all_first, all_complete, placed, late = {}, [], [], [], []
        for agent, row in found["pairs"]:
            model, name = agent.played(row["name"]), row["name"]
            wrong += [f"{name}: {line}" for line in rush.checked(self.hub, agents, agent, row, model) + self.leaked(agents, agent)]
            # The provider that answered is the youngest of this agent that ran when the model was asked.
            mine = [one for one in found["starts"] if one["agent"] in (agent.bot.slug, self.ids.get(agent.bot.slug)) and one["began"] <= model["asked"]]
            serving = max(mine, key=lambda one: one["began"], default=None)
            claim = min((one for one in claims if row["run"].encode() in one["answer"]), key=lambda one: one["answered"], default=None)
            if serving is None or serving.get("seen", 0) < model["asked"] - 1.5e9 or claim is None:
                wrong.append(f"{name}: " + ("no claim gave out its run" if claim is None else "its provider was never seen"))
                continue
            heat = "warm" if serving["began"] < row["posted"] else "agent"
            if found["heat"] == "computer":
                if heat == "warm" or any(one["began"] < first_ping and one["agent"] for one in found["starts"]):
                    wrong.append(f"{name}: a provider ran before the first ping, so the computer was not cold")
                heat = "computer"
            elif found["heat"] == "agent" and heat == "warm":
                wrong.append(f"{name}: a provider of this agent ran already, so it was not cold")
            had[heat] = had.get(heat, 0) + 1
            marks, done = self.marks(agent, row, model, serving if heat != "warm" else None, claim, found)
            all_first.append((marks[-1] - marks[0]) / MS)
            all_complete.append((done - marks[0]) / MS)
            placed.append((marks[3], (marks[3] - marks[1]) / MS))
            late.append(row["late"])
            if found["heat"] == "steady" or heat == found["heat"]:
                part = heat if found["heat"] == "steady" else ""
                for step, since, until in zip(STEPS, marks, marks[1:]):
                    steps.setdefault(part + step, []).append((until - since) / MS)
                times.setdefault(part + "first", []).append(all_first[-1])
                times.setdefault(part + "complete", []).append(all_complete[-1])
        names = {row["name"]: agent for agent, row in found.get("coded", [])}
        for agent, row in found.get("coded", []):
            others = [name for name, owner in names.items() if owner is not agent] + [row["name"]]
            wrong += [f"{row['name']}: {line}" for line in rush.checked(self.hub, agents, agent, row, agent.played(row["name"]))
                      + rush.committed(agent, row["name"], others, found["heads"][agent], agent not in found["open"])]
        crossed = rush.late_renewals(requests)
        refused = [f"{one['status']} {one['method']} {one['path'][:90]}" for place, one in enumerate(requests)
                   if one["status"] >= 400 and place not in crossed and ("/attempts/" in one["path"] or "/jobs/" in one["path"])]
        if refused:
            wrong.append(f"the hub refused {len(refused)} requests about turns: {refused[0]}")
        before, after = found["before"], found["after"]
        used = after["cpu_ms"] + after["gone_ms"] - before["cpu_ms"] - before["gone_ms"]
        ended = after["provider_ended_ms"] - before["provider_ended_ms"]
        sizes = [before, after, *(one for one in self.computer.samples if "pss_kib" in one and before["at"] <= one["at"] <= after["at"])]
        share = lambda pair: 100 * (pair[1][0] - pair[0][0]) / max(1, pair[1][1] - pair[0][1])
        waits = [(one["answered"] - one["arrived"]) / MS for one in requests if "/claim" not in one["path"]]
        totals = dict(cpu_ms=used - ended, total_cpu_s=(used + after["provider_ms"] - before["provider_ms"]) / 1000,
                      peak_pss_mib=max(one["pss_kib"] for one in sizes) / 1024,
                      peak_total_pss_mib=max(one["pss_kib"] + one["provider_pss_kib"] for one in sizes) / 1024,
                      provider_starts=after["provider_starts"] - before["provider_starts"], requests=len(requests), up_mb=found["up"] / 1e6,
                      hub_busy_percent=share(found["there"]), runner_busy_percent=share(found["here"]), hub_p95_ms=rank(waits, 95),
                      hub_cpu_s=found["hub_ms"] / 1000, hub_processors=found["hub_ms"] / ((found["ended"] - first_ping) / MS),
                      late_ms=max(late, default=0))
        totals |= asks([one for one in requests if "/claim" in one["path"]], first_ping)
        # What the Codex of others used meanwhile, which were there before.
        used = {one["pid"]: one["used_ms"] for one in found["starts"]}
        totals["others_cpu_s"] = sum(max(0, used[one["pid"]] - one["used_ms"]) for one in found["kept"] if one["used_ms"] is not None and used[one["pid"]] is not None) / 1000
        # Those who had to wait for one of the places at once, by when their turn was given out.
        waited = [ms for _, ms in sorted(placed)[PLACES:]] if found["heat"] != "steady" else []
        row = dict(case=found["heat"], load=found["load"], turns=len(found["pairs"]), times=times | dict(all_first=all_first, all_complete=all_complete),
                   shape=found["shape"], live=found["live"], steps=steps, had=had, waited=waited, totals=totals, wrong=wrong)
        if wrong:
            row["failed"] = f"{len(wrong)} checks failed: " + "; ".join(wrong)[:700]
        return row

    def marks(self, agent, row, model, started, claim, found):
        """(the moments of one ping, the first and last at the person, and when the finished answer was there)."""
        steps = [(at, data["output"]) for at, topic, data in agent.watch.events[row["since"]:]
                 if topic == "runs" and data.get("run_id") == row["run"] and data.get("output")]
        shown = min([at for at, step in steps if step["kind"] == "delta" and script.WORD.search(step["payload"].get("text") or "")] + [row["done"]])
        # The first text at the hub, by itself or in the finished answer.
        there = [one["arrived"] for one in found["requests"] if one["status"] < 300 and f"/attempts/{row['run']}/" in one["path"] and (
            one["path"].endswith("/complete") or one["path"].endswith("/events") and any(
                event["kind"] == "delta" for event in json.loads(one["body"])["events"]))]
        known = {agent.bot.slug, self.ids.get(agent.bot.slug)}
        hints = [at for at, what, data in found["told"] if what == "runner" and data.get("kind") == "work" and at > row["posted"] and known & set(data["bots"])]
        hint = min(hints, default=1 << 63)
        # A runner may look for work by a clock of its own before it was told.
        told = min(hint + WAY, claim["arrived"] - WAY)
        marks = [row["posted"], min(row["stored"] - WAY, hint), told, claim["answered"] + WAY, started["began"] if started else 0, model["asked"],
                 min(there, default=0), shown]
        for index in range(1, len(marks)):
            marks[index] = min(max(marks[index], marks[index - 1]), shown)
        return marks, row["done"]
