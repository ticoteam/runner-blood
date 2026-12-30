"""The first block of the results: what a person waits for a short message, and in which step it goes. front.py prints it.

A percentile needs enough pings behind it: the 95th is given from 100 on and the 99th from 500, over all machines
together, and otherwise only the slowest. Whether a build is beyond the noise is judged machine by machine, like
everything else. The old runner's number is the mean of its two copies."""
from statistics import mean, median

from compare import compared, spread
from tico_table import rank

STEPS = [("hub_has", "message to Tico"), ("told", "computer told"), ("claimed", "turn given out"), ("running", "Codex started"),
         ("asked", "model asked"), ("uploaded", "first words at Tico"), ("shown", "on the screen")]
HEATS = {"computer": "computer just started", "agent": "agent without a Codex", "warm": "agent whose Codex was kept"}
BRIEF = [("steady", "warm"), ("warm", 1), ("computer", 20), ("agent", 20), ("warm", 20)]
COSTS = [("cpu_ms", "Processor time of the runner", 0, lambda value: f"{value / 1000:.2f} s"),
         ("total_cpu_s", "Processor time of runner and agents", 1, lambda value: f"{value:.1f} s"),
         ("peak_pss_mib", "Memory of the runner at its peak", 1, lambda value: f"{value:.0f} MiB"),
         ("peak_total_pss_mib", "Memory of runner and agents at its peak", 1, lambda value: f"{value:.0f} MiB")]


def clock(value):
    return f"{value:.0f} ms" if value < 1000 else f"{value / 1000:.2f} s"


def title(place):
    case, load = place
    if case == "steady":
        return {"warm": "steady stream, " + HEATS["warm"], "agent": "steady stream, " + HEATS["agent"]}[load]
    return f"{load} at once, {HEATS[case]}"


class Pings:
    def __init__(self, config, rows):
        self.rows = [row for row in rows if row["kind"] == "ping" and "failed" not in row]
        self.labels = [build["label"] for build in config["builds"]]
        loads = sorted({row["load"] for row in self.rows if row["case"] != "steady"})
        self.places = [("steady", heat) for heat in ("warm", "agent")] + [(heat, load) for heat in HEATS for load in loads]

    def of(self, label, place, worker=None):
        case, load = place
        return [row for row in self.rows if row["build"] == label and row["case"] == case and (case == "steady" or row["load"] == load)
                and worker in (None, row["worker"])]

    def values(self, label, place, name, worker=None, part="times"):
        name = (place[1] if place[0] == "steady" else "") + name
        return [value for row in self.of(label, place, worker) for value in row[part].get(name, [])]

    def by_worker(self, place, read):
        """{build: {worker: read(build, worker)}}"""
        each = {label: {} for label in self.labels}
        for label in self.labels:
            for worker in sorted({row["worker"] for row in self.of(label, place)}):
                if (value := read(label, worker)) is not None:
                    each[label][worker] = value
        return each

    def kept(self, label, place):
        """The share of a second round whose Codex was really there."""
        rows = self.of(label, place)
        return sum(row["had"].get("warm", 0) for row in rows) / max(1, sum(sum(row["had"].values()) for row in rows))


def numbers(sets):
    """(usually, 19 of 20, 99 of 100, slowest) of one build, or of the two copies of the old one."""
    sets = [values for values in sets if values]
    if not sets:
        return "no result"
    about = lambda percent: clock(mean(rank(values, percent) for values in sets))
    least = min(map(len, sets))
    shown = [about(50)] + [f"{name} {about(percent)}" for name, percent, need in (("p95", 95, 100), ("p99", 99, 500)) if least >= need]
    return " / ".join(shown + [f"slowest {about(100)}"])


def page(config, rows, names, verdict):
    pings, old, again = Pings(config, rows), config["old"], config["again"]
    if not pings.rows:
        return
    sides = {"Old Rust": [old, again], **{name: [label] for label, name in names.items()}}
    limits = {place: max(len(pings.values(label, place, "first")) for label in pings.labels) for place in pings.places}
    print("### A short message, from sending it to the answer on the screen\n")
    print("The model answers at once with a few words, so this is the time of Tico, the runner, Codex and the line. The person and the computer are "
          "both 40 ms there and back from Tico. A **steady stream** is a message at random moments, more than one a second, while ten other agents "
          "do coding work. `At once` means within one second. Each cell has the usual time first, and the 95th and 99th of 100 where there are "
          "enough messages for it.\n")

    def judged(place, read, digits, higher, lower, write=clock):
        each, said = pings.by_worker(place, read), []
        for label, name in names.items():
            sign, gap, _ = verdict(each, label, old, again, digits) if each[label] else (None, 0, 0)
            if sign:
                said.append((name, f"{write(abs(gap))} {higher if sign > 0 else lower}"))
        return said, all(verdict(each, label, old, again, digits)[0] is None for label in names)

    for name, what in (("first", "First words on the screen"), ("complete", "Finished answer on the screen")):
        print(f"**{what}**\n\n| | {' | '.join(sides)} | Beyond the noise |\n|" + " --- |" * (len(sides) + 2))
        for place in pings.places:
            if not limits[place]:
                continue
            cells = []
            for labels in sides.values():
                cell = numbers([pings.values(label, place, name) for label in labels])
                share = mean(pings.kept(label, place) for label in labels) if place[0] == "warm" else 1
                cells.append(cell + (f" (kept for {100 * share:.0f} %)" if share < 1 else ""))
            said, few = {}, False
            for percent, word in ((50, "usually"), *([] if place[1] == 1 else [(95 if place[0] == "steady" else 100, "slowest")])):
                found, few = judged(place, lambda label, worker: rank(values, percent) if (values := pings.values(label, place, name, worker)) else None,
                                    0, "slower", "quicker")
                for who, words in found:
                    said.setdefault(who, []).append(f"{word} {words}")
            print(f"| {title(place)} | " + " | ".join(cells) + " | "
                  + ("cannot tell" if few else "; ".join(f"**{who}** {', '.join(words)}" for who, words in said.items()) or "no difference") + " |")
            if place[0] == "warm" and any(pings.kept(label, place) < 1 for label in pings.labels):
                everyone = [numbers([[value for row in pings.of(label, place) for value in row["times"]["all_" + name]] for label in labels]) for labels in sides.values()]
                print(f"| {place[1]} at once, all of them, Codex kept or not | " + " | ".join(everyone) + " | |")
        print()
    steps(pings, sides, [place for place in BRIEF if limits.get(place)])
    for case, words in (("computer", "right after the start"), ("agent", "without a Codex"), ("warm", "again")):
        waited = {name: [ms for label in labels for row in pings.of(label, (case, 40)) for ms in row["waited"]] for name, labels in sides.items()}
        if any(waited.values()):
            print("- 40 at once are twenty more than run at once. " + words[0].upper() + words[1:] + ", the later twenty got their turn after: "
                  + "; ".join(f"{name} usually {clock(median(ms))}, slowest {clock(max(ms))}" for name, ms in waited.items() if ms) + ".")
    print(f"\n**What it costs the computer**\n\n| | {' | '.join(sides)} | Beyond the noise |\n|" + " --- |" * (len(sides) + 2))
    for place in (("steady", "warm"), ("computer", 40), ("warm", 40)):
        for name, what, digits, write in COSTS:
            read = lambda label, worker=None: mean(found) if (found := [row["totals"][name] for row in pings.of(label, place, worker)]) else None
            each = pings.by_worker(place, read)
            if not any(each.values()):
                continue
            cells = [write(mean(value)) if (value := [median(each[label].values()) for label in labels if each[label]]) else "no result" for labels in sides.values()]
            said, few = judged(place, read, digits, "more", "less", write)
            where = "steady stream" if place[0] == "steady" else title(place)
            print(f"| {what}, {where} | " + " | ".join(cells) + " | "
                  + ("cannot tell" if few else "; ".join(f"**{who}** {words}" for who, words in said) or "no difference") + " |")
    top = lambda key: max(row["totals"][key] for row in pings.rows)
    total = sum(row["turns"] for row in pings.rows)
    print(f"\n{total} messages, each answered once, in its own conversation, with nothing lost or repeated. Tico's server and the people used at most "
          f"{top('hub_busy_percent'):.0f} % of their processors, the runner and its agents {top('runner_busy_percent'):.0f} % of theirs.\n")
    if top("hub_busy_percent") > 80:
        print("**Tico's server had no room to spare in at least one round, so its own pace is a part of these times.**\n")


def steps(pings, sides, places):
    """Mean times, as only they add up."""
    print("**Where the time to the first words goes**, on average. Each step begins where the one before it ends.\n")
    print("| | | " + " | ".join(words for _, words in STEPS) + " | together | Behind the quickest mostly in | Tico's server used, of 2 processors |\n|" + " --- |" * (len(STEPS) + 5))
    for place in places:
        found = {}
        for name, labels in sides.items():
            means = [[mean(pings.values(label, place, step, part="steps")) for step, _ in STEPS] for label in labels
                     if pings.values(label, place, "shown", part="steps")]
            if means:
                found[name] = [mean(column) for column in zip(*means)]
        best = min(found.values(), key=sum, default=None)
        for name, means in found.items():
            gap, most = max((mine - its, words) for mine, its, (_, words) in zip(means, best, STEPS))
            behind = "quickest" if means is best else f"{most}, {clock(gap)}" if gap >= 1 else "nowhere"
            print(f"| {title(place)} | {name} | " + " | ".join(f"{ms:.0f}" for ms in means) + f" | {clock(sum(means))} | {behind} | {mean(row['totals']['hub_processors'] for label in sides[name] for row in pings.of(label, place)):.2f} |")
    print()


def details(config, rows):
    """Every number of the pings, build by build."""
    pings, pairs = Pings(config, rows), config["compare"]
    failed = [row for row in rows if row["kind"] == "ping" and "failed" in row]
    if not pings.rows and not failed:
        return
    print("## The short messages, every number\n")
    if pings.rows:
        steps(pings, {label: [label] for label in pings.labels}, [place for place in pings.places if any(pings.values(label, place, "first") for label in pings.labels)])
    head = ["Measure", "When", *pings.labels, *(f"{a} minus {b}" for a, b in pairs)]
    print("The median of the workers, in brackets the lowest and highest.\n\n| " + " | ".join(head) + " |\n|" + " --- |" * len(head))

    def line(what, place, digits, read):
        each = pings.by_worker(place, read)
        if any(each.values()):
            print("| " + " | ".join([what, title(place), *(spread(list(each[label].values()), digits) for label in pings.labels),
                                     *(compared(each[a], each[b], digits) for a, b in pairs)]) + " |")

    for place in pings.places:
        for name, what in (("first", "First words"), ("complete", "Finished answer")):
            for percent, word in ((50, "p50"), (100, "slowest")):
                line(f"{what} {word}, ms", place, 0, lambda label, worker: rank(values, percent) if (values := pings.values(label, place, name, worker)) else None)
        if place == ("steady", "agent"):
            continue
        for name, what, digits in (("cpu_ms", "Runner CPU, ms", 0), ("total_cpu_s", "CPU, runner and providers, s", 2), ("peak_pss_mib", "Peak memory, runner, MiB", 1),
                                   ("peak_total_pss_mib", "Peak memory, runner and providers, MiB", 1), ("provider_starts", "Providers started", 0),
                                   ("requests", "Requests", 0), ("up_mb", "Sent, MB", 2), ("hub_busy_percent", "Processors of hub, road and people busy, %", 0),
                                   ("hub_cpu_s", "CPU of Tico's server, s", 2), ("hub_processors", "Processors Tico's server used, of 2", 2),
                                   ("runner_busy_percent", "Processors of runner and providers busy, %", 0), ("hub_p95_ms", "Hub's time for a request p95, ms", 1),
                                   ("claims", "Requests for work", 0), ("claims_empty", "Requests for work that got none", 0),
                                   ("claims_open", "Requests for work open at once", 0), ("hub_claim_ms", "Hub's time to give out a turn, ms", 1),
                                   ("claim_gap_ms", "Runner's time from a turn to its next request for work, ms", 1),
                                   ("others_cpu_s", "CPU of the Codex that were there before, s", 2),
                                   ("late_ms", "Sent later than planned at most, ms", 1)):
            line(what, place, digits, lambda label, worker: mean(found) if (found := [row["totals"][name] for row in pings.of(label, place, worker) if name in row["totals"]]) else None)
    print()
    for row in failed:
        print(f"- worker {row['worker']}, {row['build']}, pings {row.get('case', '')} {row.get('load', '')}: {row['failed']}")
    print()
