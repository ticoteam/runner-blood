"""Applies ci/bench-verdict.md to the raw results: one line for each measure, better, same or worse than the old runner,
and one word for each new build. table.py prints it first. The rule was written before there was any result: change
neither it nor this file once a full run has begun."""
import re
from statistics import mean, median

import front
import ping_table
from tico_table import rank

ENOUGH = 6  # machines with a number of the build and of both old copies, for a word about the build
FAULTS = {"killed": "Runner killed", "hub": "Tico's server down", "cut": "Connection cut", "garbled": "Garbled provider output",
          "bytes": "Provider output that is no UTF-8"}
# Checks of the harness on its own conditions. Such a ping has no time, but nothing happened to its work.
CONDITION = re.compile(r"so the computer was not cold|so it was not cold|its provider was never seen|no claim gave out its run")
WORDS = {None: "cannot tell", 0: "same", 1: "**worse**", -1: "better"}
MS, S, MIB, MB, COUNT, SHARE = (front.MS[3], front.CPU[3], front.SIZE[3], front.SENT[3], front.COUNT[3], front.SHARE[3])
# Section, title, where the rows are (as in front.py's PAGE, or a size and kind of the runner alone), name, percentile, digits, text.
MEASURES = [
    ("Restart", "Computer starts: until the waiting question is taken", "cold", "cold_claim_ms", None, 0, MS),
    ("Restart", "Computer starts: until the agent's model runs", "cold", "cold_provider_ms", None, 0, MS),
    ("Restart", "After a kill: until the runner asks for work", "crash-alone", "crash_claim_ms", None, 0, MS),
    ("Restart", "After a kill: until a new question is taken", "crash-alone", "crash_turn_claimed_ms", None, 0, MS),
    ("Restart", "After a kill: until every cut turn is ended", "crash-alone", "crash_settled_ms", None, 0, MS),
    ("Restart", "After a kill: until text flows again", "crash", "text_again", 50, 0, MS),
    ("Restart", "Replaced by a newer runner: longest silence in a turn", "update", "silence", 100, 0, MS),
    ("CPU", "Runner, a working hour", "hour", "cpu_s", None, 1, S),
    ("CPU", "Runner, the hour on a busy computer", "busy", "cpu_s", None, 1, S),
    ("CPU", "Runner, the hour on a home line", "home", "cpu_s", None, 1, S),
    ("CPU", "Runner, 20 people at once", "rush", "cpu_s", None, 1, S),
    ("CPU", "Runner and agents, 20 people at once", "rush", "total_cpu_s", None, 1, S),
    ("CPU", "Runner, one turn of thirty with text", (30, "text"), "cpu_ms_per_turn", None, 0, MS),
    ("CPU", "Runner, one turn of thirty with tools", (30, "tools"), "cpu_ms_per_turn", None, 0, MS),
    ("CPU", "Idle with thirty agents", "idle", "idle_cpu_percent", None, 2, SHARE),
    ("Memory", "Runner at its peak, a working hour", "hour", "peak_pss_mib", None, 1, MIB),
    ("Memory", "Runner at its peak, 20 people at once", "rush", "peak_pss_mib", None, 1, MIB),
    ("Memory", "Runner and agents at their peak, 20 people at once", "rush", "peak_total_pss_mib", None, 1, MIB),
    ("Memory", "Runner at its peak, thirty turns at once", (30, "text"), "peak_pss_mib", None, 1, MIB),
    ("Memory", "Runner, idle with thirty agents", "idle", "idle_30_pss_mib", None, 1, MIB),
    ("Uploads", "Sent, a working hour", "hour", "up_mb", None, 1, MB),
    ("Uploads", "Requests, a working hour", "hour", "requests", None, 0, COUNT),
    ("Uploads", "Uploads a turn, one turn alone with text", (1, "text"), "uploads_per_turn", None, 1, COUNT),
    ("Uploads", "Uploads a turn, thirty at once with tools", (30, "tools"), "uploads_per_turn", None, 1, COUNT),
    ("Uploads", "Requests a minute, idle with thirty agents", "idle", "idle_requests_per_minute", None, 0, COUNT)]


def broken(rows, label):
    """(what was lost or repeated or did not finish, failed checks that are no fault of the build)."""
    work, conditions = [], []
    for row in rows:
        if row.get("build") != label or not (row.get("wrong") or "failed" in row):
            continue
        where = f"machine {row['worker']}, {row['kind']} {row.get('case') or row.get('work') or row.get('scenario') or ''} {row.get('load') or row.get('size') or ''}".strip()
        lines = row.get("wrong") or [row["failed"]]
        bad = [line for line in lines if not CONDITION.search(line)]
        if bad:
            work.append(f"{where}: {'; '.join(bad[:3])[:400]}" + (f" and {len(bad) - 3} more" if len(bad) > 3 else ""))
        else:
            conditions.append(f"{where}: {lines[0][:200]}")
    return work, conditions


def decide(work, main, faults_whole):
    """The word for one build. `main` has the words of the main measure's lines on the usual time."""
    if work:
        return "FAIL"
    if None in main or not main or not faults_whole:
        return "NOT DECIDED"
    better, worse = main.count(-1), main.count(1)
    # Chance alone can make one line worse. A real loss at some load shows in the first words and in the full answer.
    if worse <= 1 and 2 * better >= len(main):
        return "BETTER"
    return "WORSE" if better <= 1 and 2 * worse >= len(main) else "NOT SHOWN TO BE BETTER"


class Judge:
    def __init__(self, config, rows):
        self.config, self.rows, self.old, self.again = config, rows, config["old"], config["again"]
        self.labels = [build["label"] for build in config["builds"]]
        self.new = [label for label in self.labels if label not in (self.old, self.again)]
        self.pings = ping_table.Pings(config, rows)
        # Every load and temperature is judged, there or not.
        self.places = [("steady", "warm"), ("steady", "agent")] + [(heat, load) for heat in ping_table.HEATS for load in (1, 5, 20, 40)]

    def word(self, each, label, digits):
        """(better -1, same 0, worse 1 or None, the difference, the noise)."""
        shared = each[label].keys() & each[self.old].keys() & each[self.again].keys()
        return front.verdict(each, label, self.old, self.again, digits) if len(shared) >= ENOUGH else (None, 0, 0)

    def line(self, title, each, digits, write, less_done=()):
        """One line of a table, and the word of each new build."""
        both = [mean((each[self.old][worker], each[self.again][worker])) for worker in each[self.old].keys() & each[self.again].keys()]
        cells, words = [title, write(median(both)) if both else "no result"], {}
        for label in self.new:
            sign, gap, noise = self.word(each, label, digits)
            if sign == -1 and label in less_done:
                sign, gap = 0, 0
            words[label] = sign
            shown = write(median(each[label].values())) if each[label] else "no result"
            cells.append(f"{shown}, {WORDS[sign]}" + (f" by {write(abs(gap))} (noise {write(noise)})" if sign else ""))
        print("| " + " | ".join(cells) + " |")
        return words

    def head(self, first):
        print(f"\n| {first} | Old Rust | " + " | ".join(self.new) + " |\n|" + " --- |" * (len(self.new) + 2))

    def main(self):
        """The words on the usual time, and on the slowest."""
        usual, slow = {label: [] for label in self.new}, {label: [] for label in self.new}
        print("### Main measure: from sending a message to its first words and to the full answer")
        full = set()
        for name, what in (("first", "First words, usually"), ("complete", "Full answer, usually"), ("first", "First words, slowest"), ("complete", "Full answer, slowest")):
            self.head(what)
            for place in self.places:
                percent = 50 if what.endswith("usually") else 95 if place[0] == "steady" else 100
                if percent != 50 and place[1] == 1:
                    continue  # one agent has no slowest
                busy = any(row["totals"]["hub_busy_percent"] > 80 for row in self.pings.of(self.old, place) + [one for label in self.new for one in self.pings.of(label, place)])
                full |= {place} if busy else set()
                each = self.pings.by_worker(place, lambda label, worker: rank(values, percent) if (values := self.pings.values(label, place, name, worker)) else None)
                words = self.line(ping_table.title(place) + (" (1)" if busy else ""), each, 0, front.MS[3])
                for label, sign in words.items():
                    (usual if percent == 50 else slow)[label].append(sign)
        if full:
            print("\n(1) Tico's server was more than 80 % busy on a machine, so part of the time there is its own and hides a difference between runners.")
        return usual, slow

    def faults(self):
        """Whether every build had every fault on every machine."""
        rows = [row for row in self.rows if row["kind"] == "fault"]
        good = [row for row in rows if "failed" not in row]
        print("\n### Reliability: the same faults for every build, all machines together\n\n| Fault | Build | Turns | Lost | Repeated | Refused requests | Model asked again |\n|" + " --- |" * 7)
        for fault, title in FAULTS.items():
            for label in self.labels:
                mine = [row for row in good if row["case"] == fault and row["build"] == label]
                total = lambda name: sum(row[name] for row in mine)
                stopped = sum(row["build"] == label and row["case"] in (fault, "start") and "failed" in row for row in rows)
                print(f"| {title} | {label} | " + (f"{total('turns')} | {total('lost')} | {total('repeated')} | {total('refused')} | {total('asked_again')}" if mine else "no result | | | |")
                      + (f" (did not finish {stopped} times)" if stopped else "") + " |")
        self.head("Refused, and time to recover")
        for fault, title in FAULTS.items():
            def each(read):
                found = {label: {} for label in self.labels}
                for label in self.labels:
                    for worker in {row["worker"] for row in good}:
                        mine = [row for row in good if (row["case"], row["build"], row["worker"]) == (fault, label, worker)]
                        if mine and (value := read(mine)) is not None:
                            found[label][worker] = value
                return found
            times = lambda mine: [value for row in mine for value in row["times"]["recovered"]]
            self.line(f"{title}: refused requests, a machine", each(lambda mine: sum(row["refused"] for row in mine)), 0, front.COUNT[3])
            for percent, how in ((50, "usually"), (100, "slowest")):
                self.line(f"{title}: until the answer is there, {how}", each(lambda mine: rank(times(mine), percent) if times(mine) else None), 0, front.MS[3])
        need = self.config["faults"]["rounds"]
        workers = {row["worker"] for row in rows}
        return {label: len(workers) >= ENOUGH and all(sum((row["case"], row["build"], row["worker"]) == (fault, label, worker) for row in good) == need
                                                      for fault in FAULTS for worker in workers) for label in self.labels}

    def rest(self):
        found = {label: ([], []) for label in self.new}
        section = None
        print("\n### Restart, CPU, memory and uploads")
        for part, title, place, name, percent, digits, write in MEASURES:
            if part != section:
                section = part
                self.head(part)
            less = ()
            if isinstance(place, tuple):
                each = self.alone(lambda row: row["kind"] == "burst" and (row["size"], row["scenario"]) == place, lambda row: row["metrics"].get(name))
            elif place in ("cold", "crash-alone"):
                each = self.alone(lambda row: row["kind"] == place.split("-")[0], lambda row: row.get(name))
            else:
                each, less = front.numbers(self.rows, self.labels, place, name, percent), front.left_out(self.rows, place)
            for label, sign in self.line(title, each, digits, write, less).items():
                if sign:
                    found[label][sign > 0].append(f"{part.lower() if part != 'CPU' else part}: {title[0].lower()}{title[1:]}")
        return found

    def alone(self, wanted, read):
        """The runner alone: the median of a machine's own trials."""
        each = {label: {} for label in self.labels}
        for row in self.rows:
            if "failed" not in row and row.get("build") in each and wanted(row) and (value := read(row)) is not None:
                each[row["build"]].setdefault(row["worker"], []).append(value)
        return {label: {worker: median(values) for worker, values in found.items()} for label, found in each.items()}


def show(config, rows):
    """Print it all. {build: its word}"""
    judge = Judge(config, rows)
    print("# Verdict\n\nThe rule is ci/bench-verdict.md. `better` and `worse` are beyond the noise, which is what two copies of the old runner differ by.\n")
    (usual, slow), whole = judge.main(), judge.faults()
    rest, words = judge.rest(), {}
    print("\n### In one word\n")
    for label in judge.new:
        work, conditions = broken(rows, label)
        words[label] = decide(work, usual[label], whole[label] and whole[judge.old] and whole[judge.again])
        count = lambda signs: f"{signs.count(-1)} better, {signs.count(0)} the same, {signs.count(1)} worse, {signs.count(None)} cannot tell"
        print(f"- **{label}: {words[label]}**. Usual times of the main measure: {count(usual[label])}. Slowest: {count(slow[label])}."
              + (f" By its times alone it would be {decide([], usual[label], True)}." if words[label] == "FAIL" else "")
              + (f" Costs less in {'; '.join(rest[label][0])}." if rest[label][0] else "") + (f" Costs more in {'; '.join(rest[label][1])}." if rest[label][1] else ""))
        for line in work:
            print(f"  - lost, repeated or not finished: {line}")
        for line in conditions:
            print(f"  - no time, a condition of the test was not met: {line}")
    for label in (judge.old, judge.again):
        work, _ = broken(rows, label)
        if work:
            print(f"- {label}, the old runner, lost, repeated or did not finish work {len(work)} times: {' / '.join(work[:4])[:900]}")
    print()
    return words
