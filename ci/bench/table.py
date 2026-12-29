"""One comparison table from the raw results. Usage: table.py RESULTS [--short]

RESULTS holds every worker-N.json and build.json, at any depth. A cell is the
median of the workers and, in brackets, the lowest and highest worker. A
comparison is made inside each worker first, so a slow machine is slow for both
sides: it shows the median difference, its range, and in how many workers it
has the same sign. `=` marks one that has the same sign in every worker."""
import json
from pathlib import Path
from statistics import median
import sys

# Name, what it says, digits, and whether the short table has it.
BURST = [
    ("first_p50_ms", "First text p50, ms", 1, True), ("first_p95_ms", "First text p95, ms", 1, True),
    ("text_p50_ms", "All text p50, ms", 0, False), ("text_p95_ms", "All text p95, ms", 0, True),
    ("tool_p95_ms", "Tool event p95, ms", 1, True), ("ending_p95_ms", "Last write to completion p95, ms", 1, True),
    ("work_to_claim_ms", "Work announced to first claim, ms", 1, False),
    ("claim_to_provider_p50_ms", "Claim to provider start p50, ms", 1, True),
    ("claim_to_provider_p95_ms", "Claim to provider start p95, ms", 1, True),
    ("claim_to_prompt_p95_ms", "Claim to prompt read p95, ms", 1, False),
    ("uploads_per_turn", "Uploads a turn", 1, True), ("events_per_turn", "Events a turn", 0, False),
    ("syncs_per_turn", "fsync calls a turn", 1, True), ("written_kib_per_turn", "Written to disk a turn, KiB", 0, True),
    ("streaming_cpu_percent", "Runner CPU while streaming, % of a core", 1, True),
    ("cpu_ms_per_turn", "Runner CPU a turn, start to end, ms", 0, True),
    ("peak_pss_mib", "Memory (PSS) at the peak, MiB", 1, True), ("idle_pss_mib", "Memory before the first turn, MiB", 1, False),
    ("after_pss_mib", "Memory after the last turn, MiB", 1, False),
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
    "cold": [("cold_heartbeat_ms", "Cold start to first heartbeat, ms", 0, True), ("cold_claim_ms", "Cold start to first claim, ms", 0, True),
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
         ("stripped_size", "Binary size without symbols, MiB", 2, False)]


def number(value, digits, sign=False):
    return f"{value:{'+' if sign else ''}.{digits}f}"


def spread(values, digits, sign=False):
    if not values:
        return "no result"
    shown = [number(value, digits, sign) for value in (median(values), min(values), max(values))]
    return shown[0] if shown[1] == shown[2] else f"{shown[0]} ({shown[1]} to {shown[2]})"


def compared(left, right, digits, paired):
    """Differences left minus right, worker by worker, or of the medians where nothing pairs them."""
    if not left or not right:
        return "no result"
    base = median(right.values())
    share = f" {100 * (median(left.values()) / base - 1):+.0f}%" if base else ""
    if not paired:
        return number(median(left.values()) - base, digits, True) + share + ", not paired"
    gaps = [left[worker] - right[worker] for worker in sorted(left.keys() & right.keys())]
    if not gaps:
        return "no result"
    same = max(sum(gap > 0 for gap in gaps), sum(gap < 0 for gap in gaps))
    return f"{spread(gaps, digits, True)}{share}, {same}/{len(gaps)}{' =' if same == len(gaps) else ''}"


def main():
    folder, short = Path(sys.argv[1]), "--short" in sys.argv
    config = json.loads((Path(__file__).resolve().parent.parent / "bench.json").read_text())
    labels = [build["label"] for build in config["builds"]]
    rows = [row for path in sorted(folder.rglob("worker-*.json")) for row in json.loads(path.read_text())]
    built = [json.loads(path.read_text()) for path in sorted(folder.rglob("build.json"))]
    pairs = config["compare"]
    head = ["Measure", "Turns", *labels, *(f"{a} minus {b}" for a, b in pairs)]
    print("| " + " | ".join(head) + " |\n|" + "---|" * len(head))

    def line(title, cell, digits, values, paired=True):
        """`values` is, for every label, one number for each worker."""
        if any(values.values()):
            cells = [spread(list(values[label].values()), digits) for label in labels]
            cells += [compared(values[a], values[b], digits, paired) for a, b in pairs]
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
                        line(title, "", digits, gather(lambda row: row["kind"] == kind and name in row, lambda row: row[name]))
            for name, title, digits, brief in BUILD:
                scale = 1 if name == "build_seconds" else 2**20
                if brief or not short:
                    line(title, "", digits, {label: {row["repeat"]: row[name] / scale for row in built if row["label"] == label}
                                             for label in labels}, paired=False)
        for name, title, digits, brief in measures:
            for kind, size in cells:
                if brief or not short:
                    line(title, f"{size} {kind}", digits, gather(
                        lambda row: row["kind"] == "burst" and (row["scenario"], row["size"]) == (kind, size),
                        lambda row: row[part].get(name)))

    failed = [row for row in rows if "failed" in row]
    tried = [row for row in rows if row["kind"] in ("burst", "cold", "crash")]
    good = [row for row in tried if row["kind"] == "burst" and "failed" not in row]
    print(f"\n{len(tried)} trials on {len({row['worker'] for row in rows})} workers, {len(failed)} failed. In the others "
          f"{sum(row['fragments'] for row in good)} fragments and {sum(row['tool_events'] for row in good)} tool events "
          f"arrived once and in order; {sum(row['sent_again'] for row in good)} events were sent more than once.")
    for row in failed:
        print(f"- worker {row['worker']}, {row['build']}, {row['kind']} {row.get('size', '')} {row.get('scenario', '')}: {row['failed']}")


main()
