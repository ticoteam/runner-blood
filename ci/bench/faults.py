"""One hosted worker's share of the faults: what is lost, repeated or refused when something breaks in the middle of work.

Usage: faults.py WORKER BUILDS OUT PARTS, with TICO_SOURCE and TICO_PYTHON as tests/real_hub.py takes them.

The path and the processors are those of cases.py. Some agents get a coding turn of about 12 seconds in the same moment,
and once every model was asked, one thing happens to all of them at once:

  killed    the runner gets SIGKILL and is started again at once
  cut       the road loses every packet for a while, and nobody is told
  garbled   the provider prints junk between its good lines (JUNK in script.py)
  bytes     the same, but the junk is bytes that are no UTF-8
  hub       Tico's server gets SIGKILL and is started again after a while. It comes last, as it leaves a fresh server

The second round of each comes at another moment of the turn, or lasts longer. Every build gets the same turns and the
same faults at the same moments. What counts is what is in Tico in the end, as anyone who opens the conversation later
sees it, so nobody watches the live stream here. A turn is

  lost      if its finished answer never came, or the run that ended well lacks text the model wrote
  repeated  if its answer is there twice, or text twice in one run, or if the model did the work again without need. A
            killed runner takes its model with it, so there, and only there, asking once more is no repeat

`refused` counts requests about turns that the server turned down, but for a renewal that crossed the turn's own end."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import re
import shutil
import signal
import sys
import tempfile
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
from rush import late_renewals  # noqa: E402
from tico import now  # noqa: E402

GOOD = ("completed", "done", "succeeded")
MS = 1e6
SILENT = 20  # seconds after which a turn that is over and has no answer will not get one
# The same when its run is over and its job `uncertain`: Tico then waits for a person. A runner that was killed gives such
# work back within 20 s of its start, or its lease runs out, and until then the run is not over.
UNSURE = 40
# Of each fault: the letter of its names, and for each round (seconds after the last model was asked, seconds it lasts).
FAULTS = dict(killed=("k", ((3, 0), (8, 0))), cut=("l", ((3, 5), (3, 12))), garbled=("g", ((0, 0), (0, 0))),
              bytes=("b", ((0, 0), (0, 0))), hub=("u", ((3, 2), (3, 9), (3, 9), (3, 9))))


def finish(agent, row):
    """(when the turn was over and its answer there, or None, its runs)."""
    end, over = time.monotonic() + cases.OVER, None
    while time.monotonic() < end:
        jobs, runs = agent.bot.hub.rows("SELECT state FROM jobs WHERE message_id=?", row["message"]["id"]), agent.runs(row["message"])
        ended = runs and all(one["state"] not in cases.STILL for one in runs)
        if jobs and all(one["state"] not in cases.STILL for one in jobs + runs):
            if agent.replies(row["work"], row["name"]) > row["before"]:
                return now(), runs
            over = over or time.monotonic()
            if time.monotonic() > over + SILENT:
                return None, runs
        elif ended and all(one["state"] == "uncertain" for one in jobs):
            over = over or time.monotonic()
            if time.monotonic() > over + UNSURE:
                return None, runs
        else:
            over = None
        time.sleep(.1)
    return None, agent.runs(row["message"])


def judge(work, name, finals, runs, kept, asked, killed):
    """(lines about lost work, lines about repeated work) of one turn. `kept` has, for each run, its pieces of text in Tico
    and how many of them came twice or out of order."""
    lost, repeated = [], []
    good = [run for run in runs if run["state"] in GOOD]
    whole = {int(detail[1][:4]) for _, what, detail in script.parts(work, name) if what == "piece"}
    if finals < 1:
        lost.append(f"no finished answer; its runs ended as {[run['state'] for run in runs]}")
    elif not good:
        lost.append(f"an answer, but no run ended well: {[run['state'] for run in runs]}")
    elif missing := len(whole - kept[good[-1]["id"]][0].keys()):
        lost.append(f"{missing} pieces of text of the run that ended well are not in Tico")
    if finals > 1:
        repeated.append(f"the finished answer is there {finals} times")
    if len(good) > 1:
        repeated.append(f"{len(good)} runs of one message ended well")
    if twice := sum(kept[run["id"]][1] for run in runs):
        repeated.append(f"{twice} pieces of one run are in Tico twice or out of order")
    if asked > (2 if killed else 1):
        repeated.append(f"the model was asked {asked} times")
    return lost, repeated


def strike(fault, lasts, case):
    """Do it. (when it began, when it was over)."""
    if fault in script.JUNK:
        return None, None
    if fault == "killed":
        begun, _ = case.leave(signal.SIGKILL)
        return begun, begun
    begun = now()
    if fault == "cut":
        try:
            link.cut(case.road, True)
            time.sleep(lasts)
        finally:
            link.cut(case.road, False)
    else:
        case.company.hub.kill()
        time.sleep(lasts)
        case.company.hub.start()
    return begun, now()


def round_of(case, fault, number, pool):
    letter, rounds = FAULTS[fault]
    after, lasts = rounds[number]
    work = fault if fault in script.JUNK else "steady"
    names = [f"{letter}{case.worker}x{number}x{index}" for index in range(len(case.agents))]
    turns = case.computer.root / "turns"
    time.sleep(tico.QUIET)
    case.relay.take()
    before = list(pool.map(lambda agent, name: agent.replies(work, name), case.agents, names))
    rows = list(pool.map(lambda agent, name, count: dict(agent.begin(work, name), before=count), case.agents, names, before))
    last = max(int(cases.appears(turns / f"{name}.asked", "a model was never asked")[0]) for name in names)
    time.sleep(max(0, last / 1e9 + after - time.monotonic()))
    opens, read = [], case.relay.reader.read
    def keep(rows):
        opens.extend(at for at, _, what, _ in rows if what == "open")
        return read(rows)
    case.relay.reader.read = keep
    begun, over = strike(fault, lasts, case)
    ends = list(pool.map(finish, case.agents, rows))
    time.sleep(3)  # whatever would come twice has come by now
    requests = case.relay.take()[0]
    case.relay.reader.read = read
    seen = [[round((one["arrived"] - over) / MS), one["path"].split("?")[0], one["status"], round((one["answered"] - one["arrived"]) / MS), one["connection"]]
            for one in requests if over and one["answered"] >= begun]
    found = dict(case=fault, round=number, turns=len(names), seen=seen, opens=[round((at - over) / MS) for at in opens if at >= begun] if over else [], began_ms=(begun - over) / MS if over else 0, lost=0, repeated=0, asked_again=0, runs=0, text_gone=0,
                 lasted_ms=(over - begun) / MS if over else 0, times=dict(recovered=[]), wrong=[])
    for agent, row, (done, runs) in zip(case.agents, rows, ends, strict=True):
        name = row["name"]
        logs = (turns / f"{name}.log").read_text().split("asked")[1:]
        kept = {}
        for run in runs:
            stored = agent.bot.hub.rows("SELECT payload FROM attempt_events WHERE attempt_id=? AND kind='delta' ORDER BY seq", run["id"])
            kept[run["id"]] = tico.found_words((0, json.loads(one["payload"]).get("text") or "") for one in stored)
        lost, repeated = judge(work, name, agent.replies(work, name) - row["before"], runs, kept, len(logs), fault == "killed")
        found["lost"] += bool(lost)
        found["repeated"] += bool(repeated)
        found["asked_again"] += len(logs) - 1
        found["runs"] += len(runs)
        found["wrong"] += [f"{name} lost: {line}" for line in lost] + [f"{name} repeated: {line}" for line in repeated]
        if fault == "killed" and runs:
            # The next run writes all of it again, so the answer has it. Until then the person misses it.
            written = dict(map(int, line.split()) for line in logs[0].splitlines()[1:] if len(line.split()) == 2)
            found["text_gone"] += sum(piece not in kept[runs[0]["id"]][0] and at <= begun for piece, at in written.items())
        if done:
            # The model may write on after the fault is over. That time is not the runner's.
            since = begun if fault == "killed" else max(over or 0, agent.played(name)["ended"])
            found["times"]["recovered"].append(max(0, done - since) / MS)
    late = late_renewals(requests)
    turned = [f"{one['status']} {one['method']} {one['path'].rsplit('/', 1)[-1]}" for place, one in enumerate(requests)
              if 400 <= one["status"] < 500 and place not in late and ("/attempts/" in one["path"] or "/jobs/" in one["path"])]
    return found | dict(refused=len(turned), refusals={line: turned.count(line) for line in sorted(set(turned))})


def main():
    worker, folder, out = int(sys.argv[1]), Path(sys.argv[2]).resolve(), Path(sys.argv[3])
    config = settings.load()
    plan = config["faults"]
    builds = [dict(build, folder=folder / build["label"]) for build in config["builds"]]
    hub_side, link.CPUS = cases.halves()
    os.sched_setaffinity(0, hub_side)
    import real_hub  # it reads TICO_SOURCE and TICO_PYTHON as it is imported
    root = Path(tempfile.mkdtemp(prefix="acme-", dir=os.environ["RUNNER_TEMP"]))
    python = root / "scripted-model"
    shutil.copy(Path("/usr/bin/python3").resolve(), python)
    out.mkdir(parents=True, exist_ok=True)
    cpu = re.search(r"model name\s*: (.*)", Path("/proc/cpuinfo").read_text())
    rows, failed, computers = [], 0, {}
    print("worker", worker, cpu and cpu[1], "hub on", hub_side, "runner on", link.CPUS, flush=True)
    link.build()
    company = real_hub.Company(root, builds[0]["folder"] / "runner", None)
    relay = tico.Relay(company.hub)
    try:
        rows.append(dict(tico.free_threaded(company.hub), worker=worker))
        link.choose("near")
        for build in builds:
            computer = tico.computer_of(real_hub, company, build, python).enrol().start()
            computers[build["label"]] = computer, [computer.bot(f"{build['label']}-{index}") for index in range(plan["agents"])]
            tico.reported(company.hub, computer, build)
            assert computer.stop() == 0, "the runner did not stop cleanly"
        places = orders(len(builds))
        for place, index in enumerate(places[worker % len(places)]):
            label, began = builds[index]["label"], time.monotonic()
            computer, bots = computers[label]
            where = dict(worker=worker, build=label, kind="fault", road="far", place=place, cpu=cpu and cpu[1])
            case = cases.Case(company, relay, computer, bots, "far", plan, worker)
            fault = "start"
            try:
                link.choose("far")
                link.check("far")
                computer.start()
                case.open("f", plan["agents"])
                case.close()
                with ThreadPoolExecutor(plan["agents"]) as pool:
                    for fault in FAULTS:
                        for number in range(len(FAULTS[fault][1])):
                            row = where | round_of(case, fault, number, pool)
                            rows.append(row)
                            failed += bool(row["wrong"])
                            print(f"  {label} {fault} {number}", json.dumps({name: row[name] for name in (
                                "turns", "lost", "repeated", "refused", "refusals", "asked_again", "runs", "text_gone", "lasted_ms", "times")}),
                                *row["wrong"][:8], flush=True)
                assert computer.stop() == 0, "the runner did not stop cleanly"
            except Exception as error:
                failed += 1
                traceback.print_exc()
                print(computer.log.read_text(errors="replace")[-3000:], company.hub.tail(20), flush=True)
                rows.append(where | dict(case=fault, failed=str(error)[:800] or repr(error)))
                case.close()
                if computer.process is not None:
                    computer.kill()
                if company.hub.process is None:
                    company.hub.start()
            (out / f"worker-{worker}.json").write_text(json.dumps(rows, indent=1))
            print(f"faults {label} {time.monotonic() - began:.0f} s", flush=True)
        failed += not tico.still_free(company.hub)
    finally:
        company.close_computers()
        relay.close()
        company.hub.stop()
    raise SystemExit(1 if failed else 0)


if __name__ == "__main__":
    main()
