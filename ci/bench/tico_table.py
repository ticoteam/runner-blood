"""The tables of the benchmark through Tico: time first, and beside it what that time costs. table.py prints them.

A worker's number is the 50th or 95th percentile of all its turns of one build, road and work, and builds are
compared inside each worker, as in the other table. `better` and `worse` are the rule in compare.py, both ways."""
from statistics import median

from compare import compared, number, spread, worse
from squeeze import METHODS

ROADS = {"near": "no delay", "far": "40 ms round trip, 20 Mbit/s up"}
WORKS = {"short": "Short reply", "long": "Long reply", "tools": "30 tool calls", "file": "Reply with a picture",
         "cut": "Long reply, road lost for 5 s", "back": "Short reply, after 11 other agents had a turn"}
# Name, percentile, what it says. All are milliseconds a person waits.
SPEED = [("started", 50, "Message posted to turn shown as started"), ("started", 95, "Message posted to turn shown as started"),
         ("first", 50, "Message posted to first text"), ("first", 95, "Message posted to first text"),
         ("piece", 50, "A piece of text written to shown"), ("piece", 95, "A piece of text written to shown"),
         ("tool", 50, "A tool step written to shown"), ("tool", 95, "A tool step written to shown"),
         ("complete", 50, "Message posted to finished reply"), ("complete", 95, "Message posted to finished reply"),
         ("ending", 50, "Model's end to finished reply"), ("ending", 95, "Model's end to finished reply"),
         ("stored", 50, "Message posted to picture stored"), ("stored", 95, "Message posted to picture stored"),
         ("catch_up", 50, "Road back to everything shown that was written meanwhile"),
         ("catch_up", 95, "Road back to everything shown that was written meanwhile")]
# Name, what it says, digits. Each is for one turn, but memory.
COST = [("cpu_ms", "Device CPU, ms", 0), ("peak_pss_mib", "Peak memory, runner, MiB", 1),
        ("peak_total_pss_mib", "Peak memory, runner and providers, MiB", 1), ("requests", "Requests", 1),
        ("connections", "Connections opened", 1), ("up_kb", "Sent, kB", 1), ("down_kb", "Received, kB", 1),
        ("hub_cpu_ms", "Hub CPU, ms", 0)]
# Neither good nor bad by themselves. They say where the time went.
PARTS = [("asked", 50, "Message posted to model asked"), ("piece_to_hub", 50, "A piece of text written to received by the hub"),
         ("piece_to_hub", 95, "A piece of text written to received by the hub"), ("model", 50, "The scripted model's own time")]
PART_COUNTS = [("event_uploads", "Uploads of events", 1), ("not_live", "Pieces first shown with a whole message", 1),
               ("kept_provider", "Share of turns whose provider was kept from the agent's last one", 2)]
BRIEF = [("first", 50), ("piece", 95), ("complete", 50), ("stored", 50), ("catch_up", 50)]
BRIEF_COST = ("cpu_ms", "peak_total_pss_mib", "requests", "up_kb", "down_kb", "hub_cpu_ms")


def rank(values, percent):
    ordered = sorted(values)
    return ordered[max(0, -(-len(ordered) * percent // 100) - 1)]


def compression(labels, again, rows):
    """What compressed requests would save and cost. `again` is left out: its bodies are the old runner's."""
    bodies = {}
    for row in rows:
        for kind, each in row.get("sizes", {}).items():
            bodies.setdefault(row["build"], {}).setdefault(kind, []).extend(each)
    if not bodies:
        return
    groups = []
    for label in labels:
        if label == again or label not in bodies:
            continue
        kinds = sorted(bodies[label].items(), key=lambda item: -sum(row[0] for row in item[1]))
        rest = [row for kind, each in kinds if kind != "file" for row in each]
        kinds += [("**all but files**", rest), ("**all but files, only bodies over 1 kB**", [row for row in rest if row[0] > 1000])]
        groups += [(label, kind, each) for kind, each in kinds if each]
    print("### What compressed requests would save, and cost\n")
    print("Worked out from request bodies the runners sent in these trials, each compressed by itself after the trials. "
          "**The saved time is a calculation, not a measured gain**: the bytes saved at the speed of the road, before either "
          "side's processor time. No runner compresses anything, and no turn was timed with it. Headers and round trips are not "
          "counted. Streamed text also waits up to 250 ms in the hub's own window, which hides a small gain. The mix of bodies is that "
          "of these works, not of a real company.\n")
    head = ["Build", "Request body", "Bodies", "Median, bytes", "p95, bytes", "Bytes in bodies over 1 kB", *(f"Left by {name}" for name in METHODS)]
    print("| " + " | ".join(head) + " |\n|" + " --- |" * len(head))
    for label, kind, each in groups:
        whole = sum(row[0] for row in each)
        left = [f"{100 * sum(row[1 + 3 * at] for row in each) / whole:.0f}%" for at in range(len(METHODS))]
        print("| " + " | ".join([label, kind, str(len(each)), str(rank([row[0] for row in each], 50)), str(rank([row[0] for row in each], 95)),
                                 f"{100 * sum(row[0] for row in each if row[0] > 1000) / whole:.0f}%", *left]) + " |")
    print("\nFor one body, on average, in microseconds. Restoring it is what the hub would pay. A minus means the body grew.\n")
    head = ["Build", "Request body", "Method", "Compressing, device CPU", "Restoring, hub CPU", "Sending saved at 20 Mbit/s", "Sending saved at 5 Mbit/s"]
    print("| " + " | ".join(head) + " |\n|" + " --- |" * len(head))
    for label, kind, each in groups:
        for at, name in enumerate(METHODS):
            saved, there, back = (sum(values) / len(each) for values in zip(*(
                (row[0] - row[1 + 3 * at], row[2 + 3 * at], row[3 + 3 * at]) for row in each)))
            # One bit at 1 Mbit/s takes one microsecond.
            print(f"| {label} | {kind} | {name} | {there:.0f} | {back:.0f} | {saved * 8 / 20:.0f} | {saved * 8 / 5:.0f} |")
    print()


def show(config, rows, short):
    rows = [row for row in rows if row["kind"] in ("tico", "bodies", "road")]
    if not rows:
        return
    labels, old, again = [build["label"] for build in config["builds"]], config.get("old"), config.get("again")
    judged = [label for label in labels if label not in (old, again)] if old else []
    turns = [row for row in rows if "work" in row]

    def values(road, work, read):
        """{build: {worker: number}}, where `read` takes a worker's rows of one build."""
        found = {}
        for label in labels:
            for worker in sorted({row["worker"] for row in turns}):
                mine = [row for row in turns if (row["build"], row["worker"], row["road"], row["work"]) == (label, worker, road, work)]
                value = read(mine) if mine else None
                if value is not None:
                    found.setdefault(label, {})[worker] = value
        return {label: found.get(label, {}) for label in labels}

    def time_of(name, percent):
        def read(mine):
            pooled = [value for row in mine for value in row["times"].get(name, [])]
            return rank(pooled, percent) if pooled else None
        return read

    def cost_of(name):
        def read(mine):
            if name in mine[0]["counts"]:
                pooled = [value for row in mine for value in row["counts"][name]]
                return sum(pooled) / len(pooled)
            each = [row[name] for row in mine if name in row]
            return (max(each) if name.startswith("peak") else sum(each) / len(each)) if each else None
        return read

    no_picture = {(row["build"], row["road"]) for row in turns if row["work"] == "file" and not row["times"]["stored"]}

    def word(each, label, digits, cell):
        """better, worse or nothing, and by how much, against the old runner and beyond the noise. A build that sent no
        picture did less work in that cell, so nothing there is better."""
        for sign, said in ((1, "worse"), (-1, "better"))[:1 if cell[1] == "file" and (label, cell[0]) in no_picture else 2]:
            found = worse(each[label], each[old], each[again], digits, sign)
            if found and found[0]:
                return said, f"{number(found[1], digits, True)}, noise {number(found[2], digits)}"
        return "", ""

    cells = [(road, work) for road in ROADS for work in WORKS if any((row["road"], row["work"]) == (road, work) for row in turns)]
    speeds = {cell: [(name, percent, f"{title} p{percent}, ms", values(*cell, time_of(name, percent)))
                     for name, percent, title in SPEED] for cell in cells}
    costs = {cell: [(name, digits, title, values(*cell, cost_of(name))) for name, title, digits in COST] for cell in cells}

    print("## Through Tico: what a person waits, and what it costs\n")
    print("Milliseconds are medians of the workers. A cost is for one turn, but memory, which is the highest seen."
          + (" `better` and `worse` are against the old runner and beyond the noise.\n" if old else "\n"))
    few = len({row["worker"] for row in turns}) < 2  # one machine cannot tell a difference from noise
    trades = []
    for cell in cells:
        road, work = cell
        fast = [row for row in speeds[cell] if row[:2] in BRIEF and any(row[3].values())]
        dear = [row for row in costs[cell] if row[0] in BRIEF_COST and any(row[3].values())]
        print(f"### {WORKS[work]}, {ROADS[road]}\n")
        head = ["Build", *(row[2] for row in fast), *(row[2] for row in dear), *(["Tradeoff"] if judged else [])]
        print("| " + " | ".join(head) + " |\n|" + " --- |" * len(head))
        for label in labels:
            line = [label]
            for name, digits, _, each in [(row[0], 0, *row[2:]) for row in fast] + dear:
                said = word(each, label, digits, cell)[0] if label in judged else ""
                line.append((number(median(each[label].values()), digits) if each[label] else "no result") + (f" {said}" if said else ""))
            if judged:
                line.append("")
            if label in judged:
                found = {"better": ([], []), "worse": ([], [])}
                for side, group in enumerate(([(row[2], 0, row[3]) for row in speeds[cell]], [(row[2], row[1], row[3]) for row in costs[cell]])):
                    for title, digits, each in group:
                        said, how = word(each, label, digits, cell)
                        if said:
                            found[said][side].append(f"{title} ({how})")
                (quicker, cheaper), (slower, dearer) = found["better"], found["worse"]
                kinds = [("buys time with resources", quicker, dearer), ("saves resources and costs time", cheaper, slower)]
                line[-1] = "not judged: too few workers" if few else "; ".join(kind for kind, gain, loss in kinds if gain and loss) or (
                    "slower, nothing saved" if slower else "dearer, no time gained" if dearer else
                    "none: only better" if quicker or cheaper else "none: the same")
                trades += [f"- **{label}, {WORKS[work].lower()}, {ROADS[road]}** {kind}. Gained: {'; '.join(gain)}. Paid: {'; '.join(loss)}."
                           for kind, gain, loss in kinds if gain and loss]
            print("| " + " | ".join(line) + " |")
        print()
    if judged:
        none = "Not judged: too few workers." if few else "None: no build gained in one place and paid in another beyond the noise."
        print("### Tradeoffs\n\n" + ("\n".join(trades) or none) + "\n")

    if not short:
        print("### Every row through Tico\n")
        pairs = config["compare"]
        head = ["Measure", "Work", "Road", *labels, *(f"{a} minus {b}" for a, b in pairs),
                *(["Against the old runner", "Smallest difference seen"] if old else [])]
        print("| " + " | ".join(head) + " |\n|" + " --- |" * len(head))
        for cell in cells:
            parts = [(f"{title} p{percent}, ms", 0, values(*cell, time_of(name, percent)), False) for name, percent, title in PARTS]
            parts += [(title, digits, values(*cell, cost_of(name)), False) for name, title, digits in PART_COUNTS]
            whole = [(row[2], 0, row[3], True) for row in speeds[cell]] + [(row[2], row[1], row[3], True) for row in costs[cell]]
            for title, digits, each, counts in whole + parts:
                if not any(each.values()):
                    continue
                line = [title, WORKS[cell[1]], cell[0], *(spread(list(each[label].values()), digits) for label in labels)]
                line += [compared(each[a], each[b], digits) for a, b in pairs]
                if old:
                    said = [(label, *word(each, label, digits, cell)) for label in judged] if counts else []
                    line.append("; ".join(f"**{label}** {kind}, {how}" for label, kind, how in said if kind)
                                + "".join(f"; {label}: no result" for label in judged if counts and not each[label]))
                    noise = worse(each[old], each[old], each[again], digits, 1)
                    base = median(each[old].values()) if each[old] else 0
                    line.append(f"{number(noise[2], digits)} ({100 * noise[2] / base:.0f}%)" if noise and base else "")
                print("| " + " | ".join(line) + " |")
        print()

    if not short:
        compression(labels, again, rows)
    for answers in sorted({tuple(sorted(row["takes_gzip"].items())) for row in rows if "takes_gzip" in row}):
        print("The hub answered one request with", " and ".join(f"{status} when sent {how}" for how, status in reversed(answers)) + ".")
    for road, title in ROADS.items():
        seen = [row["road_seen"] for row in turns if row["road"] == road]
        if seen:
            print(f"Road `{road}` ({title}), measured before every session: round trip "
                  f"{spread([one['round_trip_ms'] for one in seen], 2)} ms, up {spread([one['up_mbit'] for one in seen], 0)} Mbit/s.")
    count, wrong = sum(row["turns"] for row in turns), [row for row in turns if row["wrong"]]
    failed = [row for row in rows if "failed" in row]
    print(f"\n{count} turns, {len(failed)} sessions failed. In {'every turn' if not wrong else 'all but the turns below'} each piece "
          "of text is in the hub's database once and in order, reached the person at most once as live text, and is in the "
          "finished reply.")
    lost = [row for row in turns if row["work"] == "cut"]
    if lost:
        print(f"{sum(row['turns'] for row in lost)} of them lost the road in the middle for "
              f"{spread([value for row in lost for value in row['times']['away']], 0)} ms; "
              f"{sum(bool(row['wrong']) for row in lost)} of their rows have lost, repeated or changed text.")
    for row in wrong:
        print(f"- worker {row['worker']}, {row['build']}, {row['road']} {row['work']}: {'; '.join(row['wrong'][:5])}")
    for row in failed:
        print(f"- worker {row['worker']}, {row['build']}, {row.get('road')} round {row.get('turn')}: {row['failed']}")
    refused = {}
    for row in turns:
        for line in row["refused"]:
            key = (row["build"], line.split("?")[0].split("/api/")[0] + line.split("?")[0].rsplit("/", 1)[-1])
            refused[key] = refused.get(key, 0) + 1
    if refused:
        print("Requests the hub refused: " + "; ".join(f"{label}: {what} x{count}" for (label, what), count in sorted(refused.items())) + ".")
    print()
