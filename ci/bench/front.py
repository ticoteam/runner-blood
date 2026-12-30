"""The front page of the results, for a reader who builds no runners, and every number of the use cases behind it.

The page has one line for one plain question: what a person waits, or what it costs the computer. A worker's number is
taken over all its turns, builds are compared inside each worker, and the last column applies `worse` in compare.py
both ways. `invalid` in bench.json names measures whose old number is known to be wrong, with the reason: they are
marked, and nothing is judged against them."""
from statistics import mean, median

from compare import compared, number, spread, worse
import ping_table
from tico_table import rank

# How a number is shown: digits, the word for a higher and for a lower one, and the text around it.
MS = (0, "slower", "quicker", lambda value: f"{value:.0f} ms" if value < 1000 else f"{value / 1000:.2f} s")
CPU = (1, "more", "less", lambda value: f"{value:.1f} s")
CPU_MS = (0, "more", "less", lambda value: f"{value:.0f} ms")
SIZE = (1, "more", "less", lambda value: f"{value:.0f} MiB")
SENT = (1, "more", "less", lambda value: f"{value:.1f} MB")
COUNT = (0, "more", "fewer", lambda value: f"{value:.0f}")
SHARE = (2, "more", "less", lambda value: f"{value:.2f} %")
HOUR = [("Delay before the first words, usually", "added", 50, MS), ("Delay before the first words, slowest 1 in 20", "added", 95, MS),
        ("Finished answer after the model's last word, usually", "ending", 50, MS),
        ("Finished answer after the model's last word, slowest 1 in 20", "ending", 95, MS),
        ("Text on its way to the screen, slowest 1 in 20", "piece", 95, MS),
        ("Processor time of the runner, whole hour", "cpu_s", None, CPU), ("Memory of the runner at its peak", "peak_pss_mib", None, SIZE),
        ("Requests to Tico, whole hour", "requests", None, COUNT), ("Sent to Tico, whole hour", "up_mb", None, SENT)]
RUSH = [("From the first message until the last answer is there", "all_ms", None, MS),
        ("Of that, what the model's own script does not explain", "overhead_ms", None, MS),
        ("First words, usually", "first", 50, MS), ("First words, slowest of the 20", "first", 100, MS),
        ("Finished answer, usually", "complete", 50, MS), ("Finished answer, slowest of the 20", "complete", 100, MS),
        ("Memory of the runner at its peak", "peak_pss_mib", None, SIZE), ("Memory of runner and agents at its peak", "peak_total_pss_mib", None, SIZE),
        ("Processor time of the runner", "cpu_s", None, CPU), ("Processor time of runner and agents", "total_cpu_s", None, CPU)]
# Where the rows come from, the title, what happens, and the lines. A place is a use case, a (road, work) of
# tico_table.py, or a kind of trial of the runner alone.
PAGE = [
    ("rush", "Twenty people write to twenty agents in the same second", "How long until all twenty have their finished answer? "
     "The runner has just started, so each agent's Codex must start too. Each agent does a small piece of coding work: it reads files, "
     "changes one, commits, and answers with about 1,000 characters.", RUSH),
    ("rush-warm", "The same twenty people write again", "The agents have just worked, so a runner can go on with each Codex it kept.", RUSH),
    ("hour", "A working hour", "Twelve agents on one computer: coding turns, short questions, long answers, pictures and "
     "follow-up questions, many at once. The hour passes in two minutes.", HOUR),
    ("busy", "The same hour on a busy computer", "A build keeps every processor of that computer loaded all the time.", HOUR),
    ("home", "The same hour over a home line", "80 ms there and back with jitter, 5 Mbit/s up, 1 packet in 200 lost.", HOUR),
    (("far", "short"), "One quick question", "Nothing else runs. An ordinary line, 40 ms there and back.", [
        ("Delay before the first words, usually", "added", 50, MS), ("Finished answer after the model's last word, usually", "ending", 50, MS),
        ("Processor time of the runner", "cpu_ms", None, CPU_MS)]),
    (("near", "back"), "A question to an agent that was quiet while eleven others worked", "", [
        ("Delay before the first words, usually", "added", 50, MS), ("Memory of runner and agents at its peak", "peak_total_pss_mib", None, SIZE)]),
    (("far", "file"), "An answer with a picture", "", [("Wait until the picture is there, usually", "stored", 50, MS)]),
    ("stop", "Pressing Stop", "While the agent runs a command. Tico asks the computer to look at once. A runner from before that hint "
     "finds out when it next renews its hold on the turn, every ten seconds, and that wait is most of its time.", [
        ("Until the turn is shown as stopped, usually", "stopped", 50, MS), ("Until the command is really gone, usually", "tool_gone", 50, MS),
        ("Of that, from the moment the runner was told", "obeyed", 50, MS),
        ("Delay before the first words of the next answer", "after_first", 50, MS)]),
    ("steer", "Writing to an agent while it works", "", [
        ("Until the agent has the message, usually", "got", 50, MS), ("Until the agent has the message, slowest", "got", 100, MS)]),
    ("update", "The runner is replaced by a newer one during a turn", "The turn may end first.", [
        ("Longest silence in the running turn", "silence", 100, MS), ("Another agent asked meanwhile: delay before its first words", "other_first", 50, MS)]),
    ("crash", "The runner is killed during a turn", "It is started again at once.", [
        ("Until text flows again", "text_again", 50, MS), ("Until the finished answer", "reply", 50, MS),
        ("Pieces of text written before the crash and lost", "lost", None, COUNT), ("Times the model was asked again", "again", None, COUNT)]),
    (("far", "cut"), "The line is dead for 5 seconds in the middle of an answer", "", [
        ("Line back until everything missed is on the screen, usually", "catch_up", 50, MS)]),
    ("big", "A command that prints 400 kB", "", [
        ("Delay before the first words, usually", "added", 50, MS), ("Finished answer after the model's last word, usually", "ending", 50, MS),
        ("Processor time of the runner", "cpu_ms", None, CPU_MS), ("Memory of the runner at its peak", "peak_pss_mib", None, SIZE)]),
    ("idle", "Nobody asks anything", "Thirty agents, an idle computer.", [
        ("Processor use", "idle_cpu_percent", None, SHARE), ("Memory of the runner", "idle_30_pss_mib", None, SIZE),
        ("Requests to Tico a minute", "idle_requests_per_minute", None, COUNT)]),
    ("cold", "The computer starts with a question waiting", "", [
        ("Until the runner has taken the question", "cold_claim_ms", None, MS), ("Until the agent's model runs", "cold_provider_ms", None, MS)]),
]
CASES = {"rush": "20 at once", "rush-warm": "20 at once, again", "hour": "working hour", "busy": "busy computer", "home": "home line", "stop": "Stop pressed", "steer": "message in a turn",
         "update": "runner replaced", "crash": "runner killed", "big": "400 kB printed"}
KINDS = {"code": "coding turn", "short": "short question", "follow": "follow-up", "reply": "long answer", "file": "picture"}
TIMES = {"first": "Message posted to first text", "added": "The same without the model's own time", "complete": "Message posted to finished reply", "ending": "Model's end to finished reply",
         "started": "Message posted to turn shown as started", "asked": "Message posted to model asked", "piece": "A piece of text written to shown",
         "tool": "A tool step written to shown", "stored": "Message posted to picture stored", "stopped": "Stop pressed to shown as stopped",
         "tool_gone": "Stop pressed to the command gone", "obeyed": "Runner told of the Stop to the command gone", "after_first": "Next message: delay before first text",
         "got": "Message posted to read by the agent", "away": "Asked to end until ended", "silence": "Longest silence in the turn",
         "other_first": "Other agent's message: delay before first text", "text_again": "Killed until text flows",
         "reply": "Signal until the finished reply", "pushed": "Finished reply to the commit at the remote"}
TOTALS = [("all_ms", "First message to last finished reply, ms", 0), ("overhead_ms", "The same without the model's script, ms", 0), ("cpu_s", "Runner CPU, s", 2), ("total_cpu_s", "CPU, runner and providers, s", 2), ("cpu_ms", "Runner CPU a turn, ms", 0), ("peak_pss_mib", "Peak memory, runner, MiB", 1),
          ("peak_total_pss_mib", "Peak memory, runner and providers, MiB", 1), ("requests", "Requests", 0), ("connections", "Connections opened", 0),
          ("up_mb", "Sent, MB", 2), ("up_kb", "Sent a turn, kB", 1), ("down_mb", "Received, MB", 2), ("hub_cpu_s", "Hub CPU, s", 1)]
NOTES = [("kept_providers", "Share of turns whose provider was kept", 2), ("machine_busy_percent", "Whole machine busy, %", 0),
         ("script_ms", "The model's script alone, ms", 0), ("posted_ms", "First to last message posted, ms", 0),
         ("most_at_once", "Most turns really running at once", 0), ("provider_starts", "Providers started", 0),
         ("hub_busy_percent", "Processors of hub, road and person busy, %", 0), ("runner_busy_percent", "Processors of runner and providers busy, %", 0),
         ("hub_p50_ms", "Hub's time for a request p50, ms", 1), ("hub_p95_ms", "Hub's time for a request p95, ms", 1),
         ("hub_max_ms", "Hub's time for a request, slowest, ms", 0), ("model_late_ms", "Model behind its script at worst, ms", 1)]
COUNTS = {"again": "Times the model was asked again", "runs": "Runs of the message", "lost": "Pieces of text lost with the runner",
          "lost_ms": "Age of the oldest lost piece, ms", "shown_twice": "Pieces shown again by a later run",
          "into": "Messages that went into the running turn", "sent": "Messages sent"}


def reader(place, name, percent):
    """(which rows, how one worker's rows of one build become a number)."""
    if isinstance(place, tuple):
        wanted = lambda row: row["kind"] == "tico" and (row.get("road"), row.get("work")) == place
    elif place in CASES:
        wanted = lambda row: row["kind"] == "case" and row["case"] == place
    else:
        wanted = lambda row: row["kind"] == place

    def read(rows):
        found = []
        for row in rows:
            if percent is not None:
                for times in [row.get("times", {}), *row.get("kinds", {}).values()]:
                    found += times.get(name, [])
            else:
                value = next((part[name] for part in (row, row.get("totals", {}), row.get("counts", {})) if name in part), None)
                found += value if isinstance(value, list) else [] if value is None else [value]
        if not found:
            return None
        return rank(found, percent) if percent is not None else max(found) if name.startswith("peak") else mean(found)
    return wanted, read


def numbers(rows, labels, place, name, percent):
    """{build: {worker: number}}"""
    wanted, read = reader(place, name, percent)
    mine = [row for row in rows if "failed" not in row and wanted(row)]
    found = {}
    for label in labels:
        for worker in sorted({row["worker"] for row in mine}):
            if (value := read([row for row in mine if (row["build"], row["worker"]) == (label, worker)])) is not None:
                found.setdefault(label, {})[worker] = value
    return {label: found.get(label, {}) for label in labels}


def left_out(rows, place):
    """The builds that sent no picture where the work has one. They did less work, so no lower number of theirs is
    better there. A higher one is still worse."""
    wanted = reader(place, "", None)[0]
    return {row["build"] for row in rows if "failed" not in row and wanted(row)
            and (row.get("no_picture") or row.get("work") == "file" and not row["times"]["stored"])}


def verdict(each, label, old, again, digits):
    """(+1 worse, -1 better, 0 the same or None unknown, the difference, the noise)."""
    for sign in (1, -1):
        if (found := worse(each[label], each[old], each[again], digits, sign)) is None:
            return None, 0, 0
        if found[0]:
            return sign, found[1], found[2]
    return 0, found[1], found[2]


def server(rows, place, names):
    """Whether the hub had room to spare. If not, its own pace is what the lines above show, for every runner."""
    mine = [row["totals"] for row in rows if row["kind"] == "case" and row.get("case") == place and "failed" not in row]
    if not mine:
        return
    most = "; ".join(f"{name} {min(row['totals']['most_at_once'] for row in those)}" for label, name in names.items()
                     if (those := [row for row in rows if row.get("case") == place and row["build"] == label and "failed" not in row]))
    top = lambda key: max(row[key] for row in mine)
    print(f"\nMost turns really running at once, on the machine with the fewest: {most}. Tico's server and the person used at most "
          f"{top('hub_busy_percent'):.0f} % of their processors, the runner and its agents {top('runner_busy_percent'):.0f} % of theirs. "
          f"19 of 20 requests were answered by the server within {top('hub_p95_ms'):.0f} ms.")
    if top("hub_busy_percent") > 80:
        print("\n**Tico's server had no room to spare in at least one round, so this case cannot tell the runners apart there.**")


def page(config, rows):
    old, again, builds = config.get("old"), config.get("again"), config["builds"]
    if not old:
        return
    labels, judged = [build["label"] for build in builds], [build for build in builds if build["label"] not in (old, again)]
    kinds = [build["kind"] for build in judged]
    names = {build["label"]: {"rust": "New Rust", "blood": "Blood"}[build["kind"]] if kinds.count(build["kind"]) == 1 else build["label"]
             for build in judged}
    invalid, notes = config.get("invalid", {}), []
    workers = len({row["worker"] for row in rows if row["kind"] in ("case", "tico", "ping")})
    print("# What people would notice\n")
    print("Each line is one question about daily work. **Old Rust** is the runner Tico ships today, measured twice in every round: "
          "how far its two copies differ is the noise. The last column names a build only where its difference is larger than that "
          "noise on all machines, or on all but one of six or more. Everything else is the same as far as anyone can tell. "
          f"Typical values of {workers} machine{'s' * (workers > 1)}. A delay is what comes on top of the model's own time to think and write, which is the same for "
          "everyone here. People begin to notice about a tenth of a second.\n")
    if workers < 2:
        print("**This run had one machine, so it proves that the harness works and says nothing about which runner is better.**\n")
    for hub in sorted({f"{row['python']}, GIL {'on' if row['gil'] else 'off'}, SQLite {row['sqlite']}" for row in rows if row["kind"] == "hub"}):
        print(f"Tico's server ran on {hub}.\n")
    for row in rows:
        if "failed" in row and row["kind"] in ("case", "tico", "ping"):
            what = f"short messages, {row.get('case', 'all')} {row.get('load', '')}".strip() if row["kind"] == "ping" else (
                row.get("case") or f"one turn at a time, {row['road']} road")
            how = "broke a check, so it has no time," if row.get("wrong") else "did not finish"
            print(f"**{names.get(row['build'], 'Old Rust')} {how} on machine {row['worker']} ({what}). See the end of the tables.**\n")
    ping_table.page(config, rows, names, verdict)
    totals = {label: ([], []) for label in names}
    for place, title, story, lines in PAGE:
        shown, less_done = [], left_out(rows, place)
        for text, name, percent, (digits, higher, lower, write) in lines:
            each = numbers(rows, labels, place, name, percent)
            if not any(each.values()):
                continue
            both = [mean([each[old][worker], each[again][worker]]) for worker in sorted(each[old].keys() & each[again].keys())]
            mark = ""
            if name in invalid:
                if invalid[name] not in notes:
                    notes.append(invalid[name])
                mark = f" (invalid, note {notes.index(invalid[name]) + 1})"
            cells = [(write(median(both)) if both else "no result") + mark]
            said = []
            for label in names:
                cells.append(write(median(each[label].values())) if each[label] else "no result")
                if mark:
                    continue
                if not each[label]:
                    said.append(f"{names[label]}: no result")
                    continue
                sign, gap, _ = verdict(each, label, old, again, digits)
                if sign == -1 and label in less_done:
                    said.append(f"{names[label]}: not judged, it did less")
                elif sign:
                    word = higher if sign * 1 > 0 else lower
                    said.append(f"**{names[label]} {write(abs(gap))} {word}**")
                    totals[label][sign > 0].append(f"{title[0].lower()}{title[1:]}: {text[0].lower()}{text[1:]}")
                elif sign is None:
                    said.append("cannot tell")
            shown.append([text, *cells, "not judged" if mark else "; ".join(dict.fromkeys(said)) or "no difference"])
        if not shown:
            continue
        print(f"### {title}\n" + (f"\n{story}\n" if story else ""))
        print("| | Old Rust | " + " | ".join(names.values()) + " | Beyond the noise |\n|" + " --- |" * (len(names) + 3))
        for line in shown:
            print("| " + " | ".join(line) + " |")
        for label in names:
            if label in less_done:
                print(f"\n**{names[label]} sent no picture, so it did less work than the others here. No lower number of it counts as better.**")
        if place in ("rush", "rush-warm"):
            server(rows, place, {old: "Old Rust", **names})
        bad = {}
        for row in rows:
            if row.get("wrong") and "failed" not in row and reader(place, "", None)[0](row):
                bad.setdefault(row["build"], []).append(row)
        for label, those in bad.items():
            print(f"\n**{names.get(label, 'Old Rust')}: text lost, repeated or out of order, or a wrong ending, in {len(those)} of its rounds. "
                  "Its numbers here do not count until that is explained.**")
        print()
    if workers > 1:
        print("### In short\n")
        for label, name in names.items():
            better, less = totals[label]
            print(f"- **{name}** is better in {len(better)} lines and worse in {len(less)}"
                  + (f". Worse: {'; '.join(less)}." if less else "."))
        print()
    for index, note in enumerate(notes):
        print(f"{index + 1}. {note}")
    print("Pieces of text are the few words a model writes at a time. The road, the hub and the person run on processors of their "
          "own in the use cases, so a busy computer slows only its runner.\n")


def details(config, rows):
    """Every number of the use cases, per kind of turn."""
    ping_table.details(config, rows)
    rows = [row for row in rows if row["kind"] == "case"]
    if not rows:
        return
    labels, old, again, pairs = [build["label"] for build in config["builds"]], config.get("old"), config.get("again"), config["compare"]
    judged = [label for label in labels if label not in (old, again)] if old else []
    good = [row for row in rows if "failed" not in row]
    print("## The use cases, every number\n")
    print("As in the tables below: the median of the workers, in brackets the lowest and highest.\n")
    head = ["Measure", "Use case", "Turn", *labels, *(f"{a} minus {b}" for a, b in pairs), *(["Against the old runner"] if old else [])]
    print("| " + " | ".join(head) + " |\n|" + " --- |" * len(head))

    def line(title, case, kind, digits, read, judge=True):
        each = {label: {} for label in labels}
        for row in good:
            if row["case"] == case and (value := read(row)) is not None:
                each[row["build"]][row["worker"]] = value
        if not any(each.values()):
            return
        cells = [title, CASES[case], kind, *(spread(list(each[label].values()), digits) for label in labels)]
        cells += [compared(each[a], each[b], digits) for a, b in pairs]
        if old:
            said = []
            for label in judged if judge else []:
                sign, gap, noise = verdict(each, label, old, again, digits)
                if sign == -1 and label in left_out(good, case):
                    said.append(f"{label}: not judged, no pictures")
                elif sign:
                    said.append(f"**{label}** {'worse' if sign > 0 else 'better'}, {number(gap, digits, True)}, noise {number(noise, digits)}")
            cells.append("; ".join(said))
        print("| " + " | ".join(cells) + " |")

    for case in CASES:
        mine = [row for row in good if row["case"] == case]
        for kind in [kind for kind in KINDS if any(kind in row.get("kinds", {}) for row in mine)] or [None]:
            for name, title in TIMES.items():
                for percent in (50, 95):
                    def read(row):
                        values = (row["kinds"].get(kind, {}) if kind else row.get("times", {})).get(name)
                        return rank(values, percent) if values else None
                    line(f"{title} p{percent}, ms", case, KINDS.get(kind, ""), 0, read)
        for group, judge in ((TOTALS, True), (NOTES, False)):
            for name, title, digits in group:
                line(title, case, "all", digits, lambda row: row.get("totals", {}).get(name), judge)
        for name, title in COUNTS.items():
            line(title, case, "", 1, lambda row: mean(row["counts"][name]) if name in row.get("counts", {}) else None, name in ("again", "lost"))
    print()
    homes = [row for row in good if row["case"] in ("hour", "busy", "home")]
    if homes:
        lost = [100 * row["packets_lost"] / row["packets"] for row in homes if row["case"] == "home" and row["packets"]]
        print(f"An hour had {spread([row['turns'] for row in homes], 0)} turns and lasted {spread([row['lasted'] for row in homes], 0)} s. "
              f"The latest message was posted {spread([row['late'] for row in homes], 1)} s after its planned moment, because its agent was still "
              f"busy. On the home line {spread(lost, 2)} % of the packets were lost. Pictures that never came: "
              + (", ".join(f"{label} {sum(row['no_picture'] for row in homes if row['build'] == label)}" for label in labels
                           if sum(row["no_picture"] for row in homes if row["build"] == label)) or "none") + ".")
    wrong, failed = [row for row in good if row["wrong"]], [row for row in rows if "failed" in row]
    print(f"\n{sum(row['turns'] for row in good)} turns and things, {len(failed)} use cases failed. "
          + ("Nothing was lost, repeated or out of order, but for what a killed runner takes with it."
             if not wrong and not any(row.get("wrong") for row in failed) else "Wrong:"))
    for row in wrong:
        print(f"- worker {row['worker']}, {row['build']}, {CASES[row['case']]}: {'; '.join(row['wrong'][:5])}")
    for row in failed:
        print(f"- worker {row['worker']}, {row['build']}, {row['case']}: {row['failed']}")
    refused = {}
    for row in good:
        for one in row.get("refused", []):
            key = row["build"], one.split("?")[0].split("/api/")[0] + one.split("?")[0].rsplit("/", 1)[-1]
            refused[key] = refused.get(key, 0) + 1
    if refused:
        print("Requests the hub refused: " + "; ".join(f"{label}: {what} x{count}" for (label, what), count in sorted(refused.items())) + ".")
    print()
