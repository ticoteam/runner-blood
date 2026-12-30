"""One hosted worker's share of the headline case: twenty people write to twenty agents within one second.

Usage: rush.py WORKER BUILDS OUT, with TICO_SOURCE and TICO_PYTHON as tests/real_hub.py takes them, and CODEX_FOLDER,
where npm put the published Codex.

The path is that of cases.py: Tico's own server, the `far` road, and two processors for the runner and all it starts.
The provider is the published Codex, so its start and its memory count as they do for people. Only the model behind it
is a script (model.py), on the hub's side of the machine, as a real model is somewhere else. Codex really runs the ten
commands of each turn in the agent's own checkout, the last of which commits.

Each build has two rushes: `rush` right after the runner started, when no provider is kept, and `rush-warm`, the same
twenty agents again. A rush that breaks a check has no time at all. After the rushes of all builds come their pings
(pings.py), on the same hub and with computers of their own."""
import base64
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import json
import os
from pathlib import Path
import random
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import traceback

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent.parent / "tests")]
import cases  # noqa: E402
import link  # noqa: E402
import script  # noqa: E402
import settings  # noqa: E402
import tico  # noqa: E402
from orders import orders  # noqa: E402
from tico import now  # noqa: E402
from tico_table import rank  # noqa: E402

AGENTS = 20
# Turns at once, set for every computer so that no runner's own sizing decides: at the hub, which gives out the work, and
# in the runner's own settings, by which it keeps idle providers. More than the rush needs, because the agent that
# shows that the runner is up has a provider too.
PLACES = 24
PATIENCE = 180
# Five minutes after its start the hub renews its database's statistics, table by table, and again every hour. That
# takes about five seconds in which requests wait, and would always fall on the build whose turn is last.
SETTLED = 330
MS = 1e6
GOOD = ("completed", "done", "succeeded")
ID = re.compile(r"/(?:[0-9a-f]{8}-[0-9a-f-]{27}|[a-z]+_[0-9A-Za-z]{8,}|[0-9a-f]{16,})(?=/|$)")


class Agent(cases.Agent):
    def __init__(self, models, *words):
        super().__init__(*words)
        self.models = models
        self.folder = self.computer.projects / f"bot-{self.bot.slug}"
        self.origin = self.computer.root / f"origins/{self.bot.slug}.git"

    def played(self, name):
        """The model's own account of a turn."""
        path, end = self.models / f"{name}.json", time.monotonic() + 10
        while not path.exists():
            assert time.monotonic() < end, "the model never ended the turn"
            time.sleep(.01)
        return json.loads(path.read_text())


def sign_in():
    """What `codex login` leaves for a person with a plan, in shape only. Codex 0.180.0 no longer says "Logged in" of an
    API key, and a runner that waits for those words takes no work for it, so a key would not do."""
    claims = {"iat": int(time.time()), "exp": int(time.time()) + 5 * 86400, "email": "ana@acme.example",
              "https://api.openai.com/auth": dict(chatgpt_account_id="acct-synthetic", chatgpt_plan_type="pro",
                                                  chatgpt_user_id="user-synthetic")}
    parts = json.dumps(dict(alg="RS256", typ="JWT")), json.dumps(claims), "synthetic-signature"
    token = ".".join(base64.urlsafe_b64encode(part.encode()).decode().rstrip("=") for part in parts)
    return json.dumps(dict(auth_mode="chatgpt", OPENAI_API_KEY=None, last_refresh=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                           tokens=dict(id_token=token, access_token=token, refresh_token="synthetic-refresh", account_id="acct-synthetic")))


def git(folder, *words):
    done = subprocess.run(["git", "-C", str(folder), *words], capture_output=True, text=True, timeout=30,
                          env=dict(PATH="/usr/bin:/bin", HOME="/nonexistent", GIT_CONFIG_NOSYSTEM="1"))
    assert done.returncode == 0, done.stderr[-300:]
    return done.stdout.strip()


def agent_with_files(real_hub, computer, slug):
    """An agent with ordinary files in its checkout, and a remote that has them too."""
    (computer.root / "origins").mkdir(exist_ok=True)
    bot = computer.bot(slug, origin=computer.root / f"origins/{slug}.git")
    folder = computer.projects / f"bot-{slug}"
    (folder / "notes").mkdir()
    for name, text in script.notes().items():
        (folder / name).write_text(text)
    for words in (("config", "user.name", "Ana"), ("config", "user.email", "ana@acme.example"), ("add", "-A"),
                  ("commit", "-q", "-m", "Notes"), ("push", "-q")):
        real_hub.git(*words, cwd=folder)
    return bot


def with_codex(real_hub, company, build, root, places):
    """A computer of this build with the published Codex, signed in to the model of this machine."""
    clis, node = Path(os.environ["CODEX_FOLDER"]).resolve(), Path(shutil.which("node")).resolve()
    # npm's `codex` is a small Node program that starts the real one, and both are the provider.
    codex = [path.resolve() for path in clis.rglob("codex") if path.is_file() and path.open("rb").read(4) == b"\x7fELF"]
    assert codex, "npm brought no Codex program"
    computer = tico.computer_of(real_hub, company, build, None, [node, *codex]).enrol()
    (computer.bin / "codex").unlink()
    (computer.bin / "codex").symlink_to(clis / "node_modules/.bin/codex")
    (computer.bin / "node").symlink_to(node)
    computer.env.pop("OPENAI_API_KEY")
    computer.env["SSL_CERT_FILE"] = str(root / "model/authority/ca.pem")
    home = computer.home / ".codex"
    home.mkdir(mode=0o700)
    (home / "auth.json").write_text(sign_in())
    (home / "auth.json").chmod(0o600)
    company.hub.call("POST", f"computers/{computer.id}/turns-at-once", dict(turns_at_once=places))
    computer.config.write_text(json.dumps(computer.settings() | dict(capacity=places, capacity_auto=True)))
    return computer


def busy(processors):
    """(ticks at work, all ticks) of these processors, from the kernel."""
    rows = [list(map(int, line.split()[1:9])) for line in Path("/proc/stat").read_text().splitlines()
            if re.match(r"cpu\d", line) and int(line.split()[0][3:]) in processors]
    return sum(sum(row) - row[3] - row[4] for row in rows), sum(map(sum, rows))


def moments(worker, heat):
    """When each person writes, in seconds. The first writes at once."""
    pick = random.Random(f"rush {worker} {heat}")
    first, *rest = sorted(pick.uniform(0, 1) for _ in range(AGENTS))
    found = [0, *(at - first for at in rest)]
    pick.shuffle(found)
    return found


def at_once(played):
    """The most turns the model had open at the same moment, from its first request of a turn to its last word."""
    running = most = 0
    for _, step in sorted([(model["asked"], 1) for model in played] + [(model["ended"], -1) for model in played]):
        running += step
        most = max(most, running)
    return most


def committed(agent, name, names, head, pushed):
    """What is wrong with the commit of this turn: one, with its own file, on the agent's branch and at the remote."""
    made = [line.split(" ", 1) for line in git(agent.folder, "log", "--format=%H %s", f"{head}..main").splitlines()]
    mine = [commit for commit, subject in made if subject == name]
    others = [subject for _, subject in made if subject in names and subject != name]
    said = []
    if len(mine) != 1 or others:
        said.append(f"{len(mine)} commits of this turn and {len(others)} of others are in its checkout")
    elif git(agent.folder, "show", "--format=", "--name-only", mine[0]) != f"work/{name}.txt":
        said.append("the commit does not have the file of this turn alone")
    elif not pushed or mine[0] not in git(agent.origin, "log", "--format=%H", "main").splitlines():
        said.append("the commit is not at the remote")
    if git(agent.folder, "status", "--porcelain", "--untracked-files=no"):
        said.append("the checkout was left with changes nobody committed")
    return said


def checked(hub, agents, agent, row, model):
    """What is wrong with the words of this turn, in the hub's database, on the person's stream and in the reply."""
    name, said = row["name"], list(model["wrong"])
    whole = {int(detail[1][:4]) for _, what, detail in script.parts(row["work"], name) if what == "piece"}
    if sorted(int(number) for number, _ in model["stamps"]) != sorted(whole):
        said.append(f"the model wrote {len(model['stamps'])} pieces and not its {len(whole)}, once each")
    words, lines = agent.kept(row["run"])
    said += lines
    if whole != words.keys():
        said.append(f"{len(whole - words.keys())} pieces are missing in the hub's database, {len(words.keys() - whole)} are nobody's")
    if twice := tico.found_words((at, f"{word:04d}-") for at, word in agent.shown(row["since"], row["run"]))[1]:
        said.append(f"{twice} pieces reached the person twice or out of order")
    marks = ",".join("?" * len(agents))
    found = hub.rows(f"SELECT conversation_id FROM messages WHERE conversation_id IN ({marks}) AND trim(body)=? AND sender_id LIKE 'bot:%'",
                     *(one.conversation for one in agents), script.answer(row["work"], name).strip())
    if [one["conversation_id"] for one in found] != [agent.conversation]:
        said.append(f"the finished reply is there {len(found)} times, "
                    f"{sum(one['conversation_id'] != agent.conversation for one in found)} of them in another conversation")
    runs = agent.settled(row["message"])
    if len(runs) != 1 or runs[0]["state"] not in GOOD:
        said.append(f"the runs ended as {[run['state'] for run in runs]}")
    return said


class Pulse:
    """The hub's own processor time, second by second, from its one line in /proc."""

    def __init__(self, hub):
        self.stat, self.seen, self.over = Path(f"/proc/{hub.process.pid}/stat"), [], threading.Event()
        self.thread = threading.Thread(target=self.watch, daemon=True)
        self.thread.start()

    def fields(self):
        return self.stat.read_text().rsplit(")", 1)[1].split()

    def watch(self):
        while True:
            self.seen.append((now(), sum(map(int, self.fields()[11:13])) * 1000 / tico.TICK))
            if self.over.wait(1):
                return

    def close(self):
        self.over.set()
        self.thread.join()


def age(hub, at):
    """Seconds since the hub's start."""
    return at / 1e9 - int(Path(f"/proc/{hub.process.pid}/stat").read_text().rsplit(")", 1)[1].split()[19]) / tico.TICK


def late_renewals(requests):
    """The refused renewals of turns whose end the hub already had, by their place in the list, each with how many ms
    before its answer that end had arrived. A runner renews by a clock of its own, so one may cross the end."""
    turn = lambda one: one["path"].rsplit("/", 1)[0]
    ends = {turn(one): one["arrived"] for one in requests if one["path"].endswith("/complete") and one["status"] < 300}
    refused = {place: one for place, one in enumerate(requests) if one["status"] == 409 and one["path"].endswith("/renew")}
    return {place: (one["answered"] - ends[turn(one)]) / MS for place, one in refused.items() if one["answered"] > ends.get(turn(one), 1 << 63)}


def work_of_hub(hub, pulse, requests, first):
    """Whose work the hub did: what it was asked, and its own (SETTLED)."""
    asked, seconds = {}, []
    for one in requests:
        took = (one["answered"] - one["arrived"]) / MS
        asked.setdefault(f"{one['status']} {one['method']} {ID.sub('/ID', one['path'].split('?')[0])}", []).append((took, len(one["body"])))
    for (since, before), (until, after) in zip(pulse.seen, pulse.seen[1:]):
        mine = [(one["answered"] - one["arrived"]) / MS for one in requests if since <= one["arrived"] < until and "/claim" not in one["path"]]
        seconds.append((round((since - first) / 1e9, 1), round(after - before), len(mine), round(max(mine, default=0))))
    kept = hub.rows("SELECT value FROM registry_metadata WHERE key='planner_stats.tables'")
    began = sorted({one["at"] for one in json.loads(kept[0]["value"]).values()}) if kept else []
    wall = time.time() - (now() - first) / 1e9
    return dict(
        age_s=age(hub, first), database_mb=(hub.data / "hub.sqlite").stat().st_size / 1e6,
        statistics=dict(tables=len(json.loads(kept[0]["value"])) if kept else 0,
                        began_s=[round(datetime.fromisoformat(at).timestamp() - wall, 1) for at in began]),
        # second since the first message, the hub's processor ms, requests that arrived, the longest answer in ms
        seconds=seconds,
        asked={what: dict(count=len(them), bytes=sum(size for _, size in them), p50_ms=round(rank([ms for ms, _ in them], 50), 1),
                          p95_ms=round(rank([ms for ms, _ in them], 95), 1), sum_ms=round(sum(ms for ms, _ in them)))
               for what, them in sorted(asked.items())})


def rush(session, heat):
    """Twenty messages, and the wait for the last finished reply."""
    hub, relay, computer, agents = (session[key] for key in ("hub", "relay", "computer", "agents"))
    names = [f"{session['letter']}{session['worker']}x{heat}x{index}" for index in range(AGENTS)]
    heads = [git(agent.folder, "rev-parse", "main") for agent in agents]
    time.sleep(tico.QUIET)
    relay.take()
    before, hub_before = computer.mark(), tico.hub_cpu(hub)
    there_before, here_before = busy(session["hub_side"]), busy(link.CPUS)
    pulse, begun = Pulse(hub), time.monotonic() + .2

    def person(agent, at, name):
        time.sleep(max(0, begun + at - time.monotonic()))
        return agent.finish(agent.begin("rush", name), PATIENCE)

    with ThreadPoolExecutor(AGENTS) as pool:
        rows = list(pool.map(person, agents, moments(session["worker"], heat), names))
    hub_after, there_after, here_after = tico.hub_cpu(hub), busy(session["hub_side"]), busy(link.CPUS)
    first, last = min(row["posted"] for row in rows), max(row["done"] for row in rows)

    # What a turn still owes when its reply is there: its commit goes to the remote.
    pushed, end = {}, time.monotonic() + 30
    while len(pushed) < AGENTS and time.monotonic() < end:
        for agent in agents:
            if agent not in pushed and git(agent.origin, "rev-parse", "main") == git(agent.folder, "rev-parse", "HEAD"):
                pushed[agent] = now()
        time.sleep(.1)
    time.sleep(tico.QUIET)
    after = computer.mark()
    requests, opened, up, down = relay.take()
    pulse.close()
    served = work_of_hub(hub, pulse, requests, first)
    late = late_renewals(requests)
    served["late_renewals_ms"] = [round(ms, 1) for ms in late.values()]

    wrong, played, times, tools = [], [], {}, []
    for agent, row, name, head in zip(agents, rows, names, heads, strict=True):
        model = agent.played(name)
        wrong += [f"{name}: {line}" for line in checked(hub, agents, agent, row, model) + committed(agent, name, names, head, agent in pushed)]
        steps = [(at, data["output"]) for at, topic, data in agent.watch.events[row["since"]:]
                 if topic == "runs" and data.get("run_id") == row["run"] and data.get("output")]
        shown = min([at for at, step in steps if step["kind"] == "delta" and script.WORD.search(step["payload"].get("text") or "")] + [row["done"]])
        tools.append(sum(step["kind"] == "tool" for _, step in steps))
        played.append(model)
        for key, value in dict(asked=model["asked"] - row["posted"], first=shown - row["posted"],
                               added=shown - row["posted"] - (model["stamps"][0][1] - model["asked"]),
                               complete=row["done"] - row["posted"], ending=row["done"] - model["ended"]).items():
            times.setdefault(key, []).append(value / MS)
        if agent in pushed:
            times.setdefault("pushed", []).append(max(0, pushed[agent] - row["done"]) / MS)
    refused = {place: f"{one['status']} {one['method']} {one['path'][:90]}" for place, one in enumerate(requests) if one["status"] >= 400}
    if turned := [line for place, line in refused.items() if place not in late and ("/attempts/" in line or "/jobs/" in line)]:
        wrong.append(f"the hub refused {len(turned)} requests about turns: {turned[0]}")

    # When the last reply would be there if everything but the model took no time at all.
    alone = max(row["posted"] + script.parts("rush", row["name"])[-1][0] * MS for row in rows) - first
    # A claim waits at the hub for work, so it says nothing about how busy the hub is.
    waits = [(one["answered"] - one["arrived"]) / MS for one in requests if first <= one["arrived"] <= last and "/claim" not in one["path"]]
    ended = after["provider_ended_ms"] - before["provider_ended_ms"]
    used = after["cpu_ms"] + after["gone_ms"] - before["cpu_ms"] - before["gone_ms"]
    share = lambda a, b: 100 * (b[0] - a[0]) / max(1, b[1] - a[1])
    totals = dict(
        all_ms=(last - first) / MS, overhead_ms=(last - first - alone) / MS, script_ms=alone / MS,
        # What an ended provider had used is among the runner's ended children.
        cpu_s=(used - ended) / 1000, total_cpu_s=(used + after["provider_ms"] - before["provider_ms"]) / 1000,
        posted_ms=(max(row["posted"] for row in rows) - first) / MS, most_at_once=at_once(played),
        provider_starts=after["provider_starts"] - before["provider_starts"], requests=len(requests), connections=opened,
        up_mb=up / 1e6, down_mb=down / 1e6, hub_cpu_s=(hub_after - hub_before) / 1000,
        hub_busy_percent=share(there_before, there_after), runner_busy_percent=share(here_before, here_after),
        hub_p50_ms=rank(waits, 50), hub_p95_ms=rank(waits, 95), hub_max_ms=max(waits),
        model_late_ms=max(model["late_ms"] for model in played))
    row = dict(case="rush-warm" if heat else "rush", turns=AGENTS, times=times, wrong=wrong, refused=list(refused.values()),
               counts=dict(tool_steps=tools), between=(before["at"], last), totals=totals, hub=served)
    if wrong:
        row["failed"] = f"{len(wrong)} checks failed: " + "; ".join(wrong)[:700]
    return row


def main():
    worker, folder, out, parts = int(sys.argv[1]), Path(sys.argv[2]).resolve(), Path(sys.argv[3]), sys.argv[4].split(",")
    config = settings.load()
    builds = [dict(build, folder=folder / build["label"]) for build in config["builds"]]
    hub_side, link.CPUS = cases.halves()
    os.sched_setaffinity(0, hub_side)
    import real_hub  # it reads TICO_SOURCE and TICO_PYTHON as it is imported
    root = Path(tempfile.mkdtemp(prefix="acme-", dir=os.environ["RUNNER_TEMP"]))
    out.mkdir(parents=True, exist_ok=True)
    cpu = re.search(r"model name\s*: (.*)", Path("/proc/cpuinfo").read_text())
    rows, failed, sessions = [], 0, {}
    print("worker", worker, cpu and cpu[1], "hub on", hub_side, "runner on", link.CPUS, flush=True)
    link.build()
    link.root("ip", "netns", "exec", link.SPACE, "sysctl", "-qw", "net.ipv4.ip_unprivileged_port_start=0")
    models = root / "model"
    models.mkdir()
    model = link.inside([sys.executable, "-B", HERE / "model.py", models], dict(PATH="/usr/bin:/bin", HOME=str(models)), root,
                        cpus=hub_side, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    assert model.stdout.readline() == "ready\n", "the model did not start"
    company = real_hub.Company(root, builds[0]["folder"] / "runner", None)
    relay = tico.Relay(company.hub)

    def explain(computer):
        """For whoever reads the failure. All of it is synthetic."""
        traceback.print_exc()
        if computer.log.exists():
            print(computer.log.read_text(errors="replace")[-4000:], flush=True)
        for one in company.hub.rows("SELECT id, state, outcome, final_text FROM attempts ORDER BY rowid DESC LIMIT 25"):
            if one["state"] not in GOOD:
                print("run", json.dumps(one, default=str)[:600], flush=True)
        for one in company.hub.rows("SELECT * FROM jobs WHERE state NOT IN ('completed','done','succeeded') ORDER BY rowid DESC LIMIT 3"):
            print("job", json.dumps(one, default=str)[:900], flush=True)
        for one in company.hub.rows("SELECT * FROM runner_states WHERE runner_id=?", computer.id):
            print("computer", json.dumps(one, default=str)[:6000], flush=True)
        for one in relay.take()[0][-30:]:
            print("request", one["status"], one["method"], one["path"][:120], flush=True)

    try:
        rows.append(dict(tico.free_threaded(company.hub), worker=worker))
        link.choose("near")
        for index, build in enumerate(builds if "rush" in parts else ()):
            began, letter = time.monotonic(), chr(ord("a") + index)
            computer = with_codex(real_hub, company, build, root, PLACES)
            bots = [agent_with_files(real_hub, computer, f"{build['label']}-{number}") for number in range(AGENTS + 1)]
            computer.start()
            agents = [Agent(models, relay, computer, bot, f"{letter}o{number}x", "far") for number, bot in enumerate(bots)]
            try:
                # Everyone has written to their agent before, so there is a conversation to go on with.
                with ThreadPoolExecutor(7) as pool:
                    list(pool.map(Agent.open, agents))
                tico.reported(company.hub, computer, build)
                assert computer.stop() == 0, "the runner did not stop cleanly"
            except Exception:
                explain(computer)
                raise
            for agent in agents:
                agent.watch.close()
            sessions[build["label"]] = dict(hub=company.hub, relay=relay, computer=computer, letter=letter, worker=worker,
                                            hub_side=hub_side, agents=agents[:AGENTS], ready=agents[AGENTS])
            print(f"set up {build['label']} {time.monotonic() - began:.0f} s", flush=True)
        # The hub makes everyone wait here in any case, so the pings' computers cost no time.
        pinged = pings.Pings(config["pings"], parts, real_hub, company, relay, builds, root, worker, hub_side) if {"bursts", "steady"} & set(parts) else None
        time.sleep(max(0, SETTLED - age(company.hub, now())))
        link.choose("far")
        seen, places = link.check("far"), orders(len(builds))
        for place, index in enumerate(places[worker % len(places)] if "rush" in parts else ()):
            label, began, made = builds[index]["label"], time.monotonic(), []
            session = sessions[label]
            computer, everyone = session["computer"], [*session["agents"], session["ready"]]
            where = dict(worker=worker, build=label, kind="case", road="far", place=place, cpu=cpu and cpu[1], road_seen=seen)
            try:
                computer.start()
                for agent in everyone:
                    agent.watch = tico.Watch(company.hub, agent.conversation)
                session["ready"].post("short", f"{session['letter']}{worker}ready")
                for heat in range(2):
                    made.append(rush(session, heat))
                assert computer.stop() == 0, "the runner did not stop cleanly"
            except Exception as error:
                explain(computer)
                failed += 1
                rows.append(where | dict(case="rush-warm" if made else "rush", failed=str(error)[:800] or repr(error)))
                if computer.process is not None:
                    computer.samples = computer.seen()
                    computer.kill()
            for agent in everyone:
                agent.watch.close()
            for row in made:
                cases.memory(row, computer.samples)
                failed += "failed" in row
                rows.append(where | row)
                print(f"  {label} {row['case']}", json.dumps({name: round(value, 1) for name, value in row["totals"].items()}),
                      {name: (round(rank(values, 50)), round(max(values))) for name, values in row["times"].items()},
                      "tool steps", sorted(set(row["counts"]["tool_steps"])), *row["wrong"][:8], *sorted(set(row["refused"]))[:5], flush=True)
                print("    the hub", json.dumps({name: value for name, value in row["hub"].items() if name != "asked"}), flush=True)
            (out / f"worker-{worker}.json").write_text(json.dumps(rows, indent=1))
            print(f"rush {label} {time.monotonic() - began:.0f} s", flush=True)
        for place, index in enumerate(places[worker % len(places)] if pinged else ()):
            where = dict(worker=worker, build=builds[index]["label"], kind="ping", place=place, cpu=cpu and cpu[1])
            made, error = pinged.of(builds[index]["label"])
            rows += [where | row for row in made]
            if error:
                explain(pinged.computers[builds[index]["label"]])
                rows.append(where | dict(failed=error))
            failed += sum("failed" in row for row in made) + bool(error)
            (out / f"worker-{worker}.json").write_text(json.dumps(rows, indent=1))
        failed += not tico.still_free(company.hub)
    finally:
        company.close_computers()
        relay.close()
        company.hub.stop()
        model.stdin.close()
        model.wait(20)
    raise SystemExit(1 if failed else 0)


if __name__ == "__main__":
    # pings.py takes what it shares with the rush from here, by this module's own name.
    sys.modules["rush"] = sys.modules["__main__"]
    import pings
    main()
