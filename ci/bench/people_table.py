"""TEMPORARY. The live updates of two people against twenty, from the results of pings.py on this branch."""
import collections
import json
from pathlib import Path
import sys

MODES = {**dict.fromkeys(range(4), "limited agents"), 4: "open agents", 5: "open agents", 6: "limited agents, PROFILED", 7: "limited agents, PROFILED", 8: "open agents, PROFILED"}
LINES = [("hub_ms", "server processor, ms"), ("read_ms", "live updates, reading, ms"), ("loop_ms", "live updates, event loop: frames and waiting, ms"),
         ("send_ms", "live updates, event loop: sending, ms"), ("rounds", "rounds of reads"), ("reads", "page reads"), ("reads_with_news", "page reads that sent something"),
         ("events", "events sent"), ("sent_kb", "kB sent"), ("claims", "handouts asked"), ("claims_given", "handouts that gave a turn"), ("claims_ms", "handouts, ms"),
         ("first", "first words, ms (not per message)"), ("complete", "finished answer, ms (not per message)")]
mean = lambda values: sum(values) / len(values)


def table(rows, head):
    print("| " + " | ".join(head) + " |\n|" + "---|" * len(head))
    for row in rows:
        print("| " + " | ".join(row) + " |")
    print()


found, wrong = collections.defaultdict(lambda: collections.defaultdict(list)), []
for path in sorted(Path(sys.argv[1]).rglob("worker-*.json")):
    for row in json.loads(path.read_text()):
        if row.get("kind") != "ping":
            continue
        if "failed" in row:
            wrong.append(f"worker {row['worker']} {row.get('shape')} {row.get('case')} {row.get('load')}: {row['failed'][:300]}")
        if "live" in row and row["case"] == "warm" and "failed" not in row:
            found[MODES[row["worker"]], row["load"], row["shape"]][row["worker"]].append(row)
print(f"## Checks\n\n{sum(len(rows) for one in found.values() for rows in one.values())} warm bursts passed every check. Failed bursts: {len(wrong)}\n")
print("\n".join("- " + line for line in wrong[:40]), "\n")


def value(row, name):
    if name in ("first", "complete"):
        return mean(row["times"][name])
    return (row["totals"]["hub_cpu_s"] * 1000 if name == "hub_ms" else row["live"][name]) / row["turns"]


keys = sorted(found, key=lambda key: (key[0], key[1], key[2] != "two people"))
for mode in dict.fromkeys(key[0] for key in keys):
    here = [key for key in keys if key[0] == mode]
    print(f"## {mode}: per message, the mean of the machines (lowest to highest machine)\n")
    table([[words] + [(lambda machines: f"{mean(machines):.2f} ({min(machines):.2f} to {max(machines):.2f})")([mean([value(row, name) for row in rows]) for rows in found[key].values()]) for key in here]
           for name, words in LINES], ["", *(f"{load}, {shape}" for _, load, shape in here)])
    if "PROFILED" not in mode:
        continue
    for part, unit in (("spent", "ms of processor time in the reads per message, the profiler's own included"), ("asked", "access questions per message"), ("calls", "calls per message"), ("elsewhere", "calls outside the live updates per message")):
        sums = {key: collections.Counter() for key in here}
        for key in here:
            rows = [row for rows in found[key].values() for row in rows]
            for row in rows:
                for name, count in row["live"].get(part, {}).items():
                    sums[key][name] += count / row["turns"] / len(rows)
        names = sorted({name for one in sums.values() for name in one}, key=lambda name: -max(one[name] for one in sums.values()))[:45]
        print(f"### {unit}\n")
        table([[name.replace("|", ": ")] + [f"{sums[key][name]:.2f}" for key in here] for name in names], ["", *(f"{load}, {shape}" for _, load, shape in here)])
    for key in here:
        if key[1] == 20:
            sums = collections.defaultdict(lambda: [0, 0])
            rows = [row for rows in found[key].values() for row in rows]
            for row in rows:
                for text, (count, spent) in row["live"].get("statements", {}).items():
                    sums[text][0] += count / row["turns"] / len(rows)
                    sums[text][1] += spent / row["turns"] / len(rows)
            print(f"### Statements of the reads, {key[1]}, {key[2]}: times and ms per message\n")
            table([[f"`{text.replace('|', '/')}`", f"{count:.1f}", f"{spent:.2f}"] for text, (count, spent) in sorted(sums.items(), key=lambda pair: -pair[1][1])[:18]], ["", "times", "ms"])
