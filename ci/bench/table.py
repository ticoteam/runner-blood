"""One comparison table from the raw results. Usage: table.py RESULTS [--short]

RESULTS holds every worker-N.json and build.json, at any depth. A cell is the
median of the workers and, in brackets, the lowest and highest worker. A
comparison is made inside each worker first, so a slow machine is slow for both
sides: it shows the median difference, its range, and in how many workers it
has the same sign. `=` marks one that has the same sign in every worker.

With `old` and `again` in bench.json, two copies of the old runner, the last
column names every build that is worse than the old runner beyond the noise.
`worse` in compare.py has the rule. The front page and the use cases come first,
from front.py, then the benchmark through Tico, from tico_table.py: these decide,
and the table of the runner alone says why."""
import json
from pathlib import Path
from statistics import median
import sys

from compare import compared, number, spread, worse
import front
import tico_table

# Name, what it says, digits, and whether the short table has it.
BURST = [
    ("first_p50_ms", "First text p50, ms", 1, True), ("first_p95_ms", "First text p95, ms", 1, True),
    ("text_p50_ms", "All text p50, ms", 0, False), ("text_p95_ms", "All text p95, ms", 0, True),
    ("tool_p95_ms", "Tool event p95, ms", 1, True), ("ending_p95_ms", "Last write to completion p95, ms", 1, True),
    ("work_to_claim_ms", "Work announced to first claim, ms", 1, False),
    ("claim_to_provider_p50_ms", "Claim to provider start p50, ms", 1, True),
    ("claim_to_provider_p95_ms", "Claim to provider start p95, ms", 1, True),
    ("claim_to_provider_alone_p50_ms", "Claim to provider start p50, without the wait for token and start place, ms", 1, True),
    ("claim_to_provider_alone_p95_ms", "Claim to provider start p95, without the wait for token and start place, ms",
     1, True),
    ("admission_requests", "Token and start-place requests before a provider starts, a turn", 1, True),
    ("claim_to_prompt_p95_ms", "Claim to prompt read p95, ms", 1, False),
    ("uploads_per_turn", "Uploads a turn", 1, True), ("events_per_turn", "Events a turn", 0, False),
    ("syncs_per_turn", "fsync calls a turn", 1, True), ("written_kib_per_turn", "Written to disk a turn, KiB", 0, True),
    ("streaming_cpu_percent", "Runner CPU while streaming, % of a core", 1, True),
    ("cpu_ms_per_turn", "Runner CPU a turn, start to end, ms", 0, True),
    ("peak_pss_mib", "Memory (PSS) at the peak, MiB", 1, True), ("idle_pss_mib", "Memory before the first turn, MiB", 1, False),
    ("after_pss_mib", "Memory after the last turn, MiB", 1, False),
    ("peak_total_pss_mib", "Memory (PSS) at the peak, runner and providers, MiB", 1, True),
    ("after_total_pss_mib", "Memory after the last turn, runner and providers, MiB", 1, True),
    ("peak_descriptors", "Descriptors at the peak", 0, True), ("peak_threads", "Threads at the peak", 0, True),
    ("kept_providers", "Provider processes kept after the last turn", 0, True), ("stop_ms", "Clean stop, ms", 0, False)]
HARNESS = [
    ("ping_p95_ms", "Harness: bystander request p95, ms", 2, True), ("ping_max_ms", "Harness: bystander request worst, ms", 1, False),
    ("held_p95_ms", "Harness: hub time in a request p95, ms", 2, True),
    ("hub_cpu_percent", "Harness: hub CPU, % of a core", 1, True),
    ("late_p95_ms", "Harness: provider late p95, ms", 2, True), ("late_max_ms", "Harness: provider late worst, ms", 1, False),
    ("blocked_ms", "Harness: provider held by a full pipe, worst turn, ms", 1, True),
    ("machine_busy_percent", "Harness: whole machine busy, %", 1, True),
    ("provider_cpu_ms_per_turn", "Harness: provider CPU a turn, ms", 0, False)]
OTHER = {
    "cold": [("cold_heartbeat_ms", "Cold start to first heartbeat, ms", 0, True), ("cold_claim_ms", "Cold start to the claim that gets the turn, ms", 0, True),
             ("cold_provider_ms", "Cold start to a provider running, ms", 0, True)],
    "crash": [("crash_heartbeat_ms", "Restart after a crash to first heartbeat, ms", 0, True),
              ("crash_claim_ms", "Restart after a crash to first claim, ms", 0, True),
              ("crash_turn_claimed_ms", "Restart after a crash to a new turn claimed, ms", 0, True),
              ("crash_settled_ms", "Restart after a crash to every cut turn ended, ms", 0, True),
              ("database_mib", "State database at the crash, MiB", 1, False),
              ("database_after_mib", "State database after recovery, MiB", 1, False)],
    "idle": [("idle_cpu_percent", "Idle CPU, 30 bots, % of a core", 3, True), ("idle_30_pss_mib", "Idle memory (PSS), 30 bots, MiB", 1, True),
             ("idle_30_descriptors", "Idle descriptors, 30 bots", 0, True), ("idle_30_threads", "Idle threads, 30 bots", 0, True),
             ("idle_requests_per_minute", "Idle hub requests a minute, 30 bots", 1, True),
             ("idle_syncs_per_minute", "Idle fsync calls a minute, 30 bots", 1, False)]}
BUILD = [("build_seconds", "Clean optimized build, s", 0, True), ("size", "Binary size, MiB", 2, True),
         ("stripped_size", "Binary size without symbols, MiB", 2, False),
         ("size_with_libraries", "Binary and the shared libraries it needs, MiB", 2, True)]
# A higher number is worse, except here. Fewer kept providers means that more
# conversations start cold. The others are neither good nor bad.
LOWER_IS_WORSE = {"kept_providers"}
NEITHER = {"events_per_turn", "database_mib", "database_after_mib"}


def main():
    folder, short = Path(sys.argv[1]), "--short" in sys.argv
    config = json.loads((Path(__file__).resolve().parent.parent / "bench.json").read_text())
    labels = [build["label"] for build in config["builds"]]
    rows = [row for path in sorted(folder.rglob("worker-*.json")) for row in json.loads(path.read_text())]
    front.page(config, rows)
    if not short:
        front.details(config, rows)
    tico_table.show(config, rows, short)
    rows = [row for row in rows if row["kind"] not in ("tico", "bodies", "road", "case", "ping", "hub")]
    built = [json.loads(path.read_text()) for path in sorted(folder.rglob("build.json"))]
    pairs = config["compare"]
    old, again = config.get("old"), config.get("again")
    judged = [build["label"] for build in config["builds"] if build["label"] not in (old, again)] if old else []
    verdicts, close = {label: [] for label in judged}, {label: [] for label in judged}
    if not rows and not built:
        return
    # Also with --short: a build for another C library is another runner.
    for label in labels:
        for what in sorted({f"{row['target']}, {'static' if row['linked'] == 'static' else 'dynamic'}, {row['tool']}; the hub has it as release {row['release']}" for row in built if row["label"] == label}):
            print(f"- Built: {label} for {what}")
    print("\n## The runner alone, against a stand-in hub\n")
    head = ["Measure", "Turns", *labels, *(f"{a} minus {b}" for a, b in pairs), *(["Worse than the old runner"] if old else [])]
    print("| " + " | ".join(head) + " |\n|" + "---|" * len(head))

    def judge(name, where, digits, values):
        """The last cell. A build with no numbers where the old runner has some is named too."""
        if name in NEITHER:
            return "not judged"
        said = []
        for label in judged:
            if not values[label]:
                said.append(f"{label}: no result")
                verdicts[label].append(where + " (no result)")
                continue
            found = worse(values[label], values[old], values[again], digits, -1 if name in LOWER_IS_WORSE else 1)
            if found is None:
                said.append(f"{label}: too few workers")
            elif found[0]:
                said.append(f"**{label}** {number(found[1], digits, True)}, noise {number(found[2], digits)}")
                verdicts[label].append(where)
            elif found[3]:
                close[label].append(where)
        return "; ".join(said)

    def line(name, title, cell, digits, values):
        """`values` is, for every label, one number for each worker, or for each machine that built them all."""
        if any(values.values()):
            cells = [spread(list(values[label].values()), digits) for label in labels]
            cells += [compared(values[a], values[b], digits) for a, b in pairs]
            if old:
                cells.append("" if title.startswith("Harness") else judge(name, f"{title} {cell}".strip(), digits, values))
            print("| " + " | ".join([title, cell, *cells]) + " |")

    def gather(wanted, read):
        """The median of a worker's own trials, for each worker."""
        found = {label: {} for label in labels}
        for row in rows:
            if row["build"] in found and "failed" not in row and wanted(row) and read(row) is not None:
                found[row["build"]].setdefault(row["worker"], []).append(read(row))
        return {label: {worker: median(values) for worker, values in each.items()} for label, each in found.items()}

    cells = sorted({(row["scenario"], row["size"]) for row in rows if row["kind"] == "burst" and "metrics" in row},
                   key=lambda cell: (cell[0] != "text", cell[1]))
    for part, measures in (("metrics", BURST), ("harness", HARNESS)):
        if part == "harness":
            for kind, others in OTHER.items():
                for name, title, digits, brief in others:
                    if brief or not short:
                        line(name, title, "", digits, gather(lambda row: row["kind"] == kind and name in row, lambda row: row[name]))
            for name, title, digits, brief in BUILD:
                scale = 1 if name == "build_seconds" else 2**20
                if brief or not short:
                    line(name, title, "", digits, {label: {row["repeat"]: row[name] / scale for row in built
                                                           if row["label"] == label and name in row} for label in labels})
        for name, title, digits, brief in measures:
            for kind, size in cells:
                if brief or not short:
                    line(name, title, f"{size} {kind}", digits, gather(
                        lambda row: row["kind"] == "burst" and (row["scenario"], row["size"]) == (kind, size),
                        lambda row: row[part].get(name)))

    if old:
        print("\nWorse than the old runner means: worse than the mean of its two copies in every worker (in all but one from "
              "six workers on), and by more than the two copies differ from each other (again without the one worst worker).")
        for label in judged:
            print(f"- {label}: {len(verdicts[label])} rows worse{': ' + '; '.join(verdicts[label]) if verdicts[label] else ''}. "
                  f"Worse in as many workers but inside the noise: {'; '.join(close[label]) or 'none'}.")
        files = {row["label"]: {other["sha256"] for other in built if other["label"] == row["label"]} for row in built}
        if files.get(old) != files.get(again):
            print("- The two copies of the old runner are not the same file, so their difference is more than noise.")
    failed = [row for row in rows if "failed" in row]
    tried = [row for row in rows if row["kind"] in ("burst", "cold", "crash")]
    good = [row for row in tried if row["kind"] == "burst" and "failed" not in row]
    print(f"\n{len(tried)} trials on {len({row['worker'] for row in rows})} workers, {len(failed)} failed. In the others "
          f"{sum(row['fragments'] for row in good)} fragments and {sum(row['tool_events'] for row in good)} tool events "
          f"arrived once and in order; {sum(row['sent_again'] for row in good)} events were sent more than once.")
    for row in failed:
        print(f"- worker {row['worker']}, {row['build']}, {row['kind']} {row.get('size', '')} {row.get('scenario', '')}: {row['failed']}")


if __name__ == "__main__":
    main()
