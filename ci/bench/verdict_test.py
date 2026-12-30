"""The verdict on made-up results, where the right answer is known. Usage: python3 -B ci/bench/verdict_test.py"""
import copy
import contextlib
import io
import random
import re

import settings
import verdict

CONFIG = settings.load("full")
OLD, RUST, BLOOD, AGAIN = (build["label"] for build in CONFIG["builds"])
MACHINES = 8


def made(speed=None, cost=None, seed=1, machines=MACHINES):
    """Raw rows of a whole run. `speed` and `cost` have a factor for each new build; two copies differ by 3 % at most."""
    pick, rows, speed, cost = random.Random(seed), [], speed or {}, cost or {}
    for worker in range(machines):
        slow = pick.uniform(.8, 1.3)  # one machine is slower than another, for every build
        for label in (OLD, RUST, BLOOD, AGAIN):
            wait = lambda ms, label=label, slow=slow: ms * slow * speed.get(label, 1) * pick.uniform(.985, 1.015)
            uses = lambda amount, label=label, slow=slow: amount * slow * cost.get(label, 1) * pick.uniform(.985, 1.015)
            where = dict(worker=worker, build=label)
            totals = lambda: dict(cpu_ms=uses(900), total_cpu_s=uses(30), cpu_s=uses(9), peak_pss_mib=uses(40), peak_total_pss_mib=uses(900),
                                  requests=uses(900), up_mb=uses(8), hub_busy_percent=60)
            for heat in ("computer", "agent", "warm"):
                for load in (1, 1, 5, 20, 40):
                    rows.append(where | dict(kind="ping", case=heat, load=load, had={heat: load}, wrong=[], totals=totals(), steps={}, waited=[],
                                             times={name: [wait(500 + 20 * load + 100 * more) for _ in range(load)] for more, name in enumerate(("first", "complete"))}))
            rows.append(where | dict(kind="ping", case="steady", load=120, had=dict(warm=90, agent=30), wrong=[], totals=totals(), steps={}, waited=[],
                                     times={heat + name: [wait(700) for _ in range(count)] for heat, count in (("warm", 90), ("agent", 30)) for name in ("first", "complete")}))
            for fault in verdict.FAULTS:
                for number in range(CONFIG["faults"]["rounds"]):
                    rows.append(where | dict(kind="fault", case=fault, round=number, turns=8, lost=0, repeated=0, refused=0, asked_again=0, wrong=[],
                                             times=dict(recovered=[wait(9000) for _ in range(8)])))
            for case in ("hour", "busy", "home", "rush"):
                rows.append(where | dict(kind="case", case=case, wrong=[], times={}, totals=totals()))
            rows += [where | dict(kind="case", case="crash", wrong=[], times=dict(text_again=[wait(4000)])),
                     where | dict(kind="case", case="update", wrong=[], times=dict(silence=[wait(2000)])),
                     where | dict(kind="cold", cold_claim_ms=wait(300), cold_provider_ms=wait(400)),
                     where | dict(kind="crash", crash_claim_ms=wait(300), crash_turn_claimed_ms=wait(400), crash_settled_ms=wait(500)),
                     where | dict(kind="idle", idle_cpu_percent=uses(1), idle_30_pss_mib=uses(20), idle_requests_per_minute=uses(60))]
            rows += [where | dict(kind="burst", size=size, scenario=kind, metrics=dict(cpu_ms_per_turn=uses(90), peak_pss_mib=uses(50), uploads_per_turn=uses(40)))
                     for size in (1, 10, 30) for kind in ("text", "tools")]
    return rows


def said(rows):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        words = verdict.show(CONFIG, copy.deepcopy(rows))
    return words, out.getvalue()


def first(rows, label, **wanted):
    return next(row for row in rows if row["build"] == label and all(row.get(name) == value for name, value in wanted.items()))


def expect(what, rows, rust, blood, *lines):
    words, text = said(rows)
    assert words == {RUST: rust, BLOOD: blood}, (what, words, text[-2500:])
    for line in lines:
        assert re.search(line, text), (what, line, text)
    print("ok:", what)


expect("one build is quicker and dearer, one slower", made({RUST: .7, BLOOD: 1.4}, {RUST: 1.5}), "BETTER", "WORSE",
       r"\*\*rust-final: BETTER\*\*. Usual times of the main measure: 28 better, 0 the same, 0 worse.*Costs more in .*CPU: runner, a working hour",
       r"\| 5 at once, computer just started \| \d+ ms \| \d+ ms, better by \d+ ms \(noise \d+ ms\) \| \d+ ms, \*\*worse\*\* by")
expect("only cost is better", made(cost={BLOOD: .5}), "NOT SHOWN TO BE BETTER", "NOT SHOWN TO BE BETTER", r"\| Runner, a working hour \| [\d.]+ s \| [\d.]+ s, same \| [\d.]+ s, better by")
# The same program under four names. The word must be "same" nearly everywhere, whatever the machines did.
wrong = lines = 0
for seed in range(40):
    words, text = said(made(seed=seed))
    assert set(words.values()) == {"NOT SHOWN TO BE BETTER"}, (seed, words)
    wrong += len(re.findall(r"better by|\*\*worse\*\* by", text))
    lines += len(re.findall(r", same|better by|\*\*worse\*\* by", text))
assert wrong / lines < .02, (wrong, lines)
print(f"ok: equal builds, {wrong} of {lines} words are not `same`")

rows = made({RUST: .7, BLOOD: .7})
row = first(rows, BLOOD, kind="fault", case="hub")
row["lost"], row["wrong"] = 1, ["u0x0x1 lost: no finished answer"]
expect("one lost turn", rows, "BETTER", "FAIL", r"blood-final: FAIL.*By its times alone it would be BETTER", r"\| Tico's server down \| blood-final \| 128 \| 1 \| 0 ", r"lost, repeated or not finished: machine 0, fault hub: u0x0x1 lost")
rows = made({RUST: .7, BLOOD: .7})
row = first(rows, RUST, kind="fault", case="cut")
row["repeated"], row["wrong"] = 1, ["l0x0x1 repeated: the finished answer is there 2 times"]
expect("one repeated turn", rows, "FAIL", "BETTER")
rows = made({RUST: .7, BLOOD: .7})
first(rows, RUST, kind="case", case="hour")["wrong"] = ["code h0x1: 3 pieces of text are not in the hub's database"]
expect("text lost outside the faults", rows, "FAIL", "BETTER")
rows = made({RUST: .7, BLOOD: .7})
first(rows, BLOOD, kind="ping", case="steady")["failed"] = "timed out waiting for the finished reply"
expect("a part that did not finish", rows, "BETTER", "FAIL")
rows = made({RUST: .7, BLOOD: .7})
row = first(rows, BLOOD, kind="ping", case="agent", load=20)
row["wrong"] = ["x: a provider of this agent ran already, so it was not cold"]
row["failed"] = "1 checks failed"
expect("a condition of the harness is no lost work", rows, "BETTER", "BETTER", "a condition of the test was not met")
rows = made({RUST: .7, BLOOD: .7})
row = first(rows, OLD, kind="fault", case="garbled")
row["lost"], row["wrong"] = 8, ["g0x0x0 lost: no finished answer"]
expect("the old runner loses work", rows, "BETTER", "BETTER", "rust-base, the old runner, lost, repeated or did not finish work 1 times")
rows = [row for row in made({RUST: .7, BLOOD: .7}) if not (row["kind"] == "fault" and row["case"] == "hub" and row["build"] == BLOOD and row["worker"] == 3)]
expect("a fault is missing", rows, "BETTER", "NOT DECIDED")
rows = [row for row in made({RUST: .7, BLOOD: .7}) if not (row["kind"] == "ping" and row["case"] == "warm" and row.get("load") == 40 and row["build"] == AGAIN)]
expect("no noise for one line", rows, "NOT DECIDED", "NOT DECIDED")
expect("one machine", made({RUST: .5, BLOOD: 2}, machines=1), "NOT DECIDED", "NOT DECIDED", "cannot tell")
rows = made({RUST: .7, BLOOD: .7})
for row in rows:
    if row["kind"] == "fault" and row["case"] == "killed" and row["build"] == RUST:
        row["refused"] = 3
expect("refused requests are a line of their own", rows, "BETTER", "BETTER", r"Runner killed: refused requests, a machine \| 0 \| 6, \*\*worse\*\* by 6 \(noise 0\) \| 0, same")
rows = made({RUST: .7, BLOOD: .7})
for row in rows:
    if row["build"] == RUST and row["kind"] == "ping" and row["case"] == "computer" and row["load"] == 40:
        row["times"] = {name: [value * 3 for value in values] for name, values in row["times"].items()}
expect("quicker everywhere but at one load", rows, "NOT SHOWN TO BE BETTER", "BETTER")
