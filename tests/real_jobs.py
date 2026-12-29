#!/usr/bin/env python3
"""What a runner does around its turns, against the real Tico hub.

    TICO_SOURCE=... TICO_PYTHON=... tests/real_jobs.py RUNNER [CASE...]

The company, the computers and the provider are those of `real_hub.py`."""
import subprocess
import sys
import time

sys.dont_write_bytecode = True
import real_hub  # noqa: E402
from real_hub import answered, attempts, case, events, in_order, one_answer, replies  # noqa: E402
from real_hub_server import eventually  # noqa: E402

real_hub.CASES.clear()
LONGEST = 200_000  # characters the hub takes in one reply
CUT = "\n\n(This reply was too long to post whole. The rest is in the run's own log.)"


@case
def a_reply_longer_than_the_hub_takes(company):
    """The person reads its beginning, and a note that the rest is missing."""
    hub, computer = company.hub, company.computer("long").enrol().start()
    bot = computer.bot("long")
    message = bot.do("long", long=250_000)
    runs = answered(hub, message, 120)
    assert len(runs) == 1 and runs[0]["state"] in real_hub.GOOD, [(run["state"], run["outcome"]) for run in runs]
    in_order(hub, runs[0])
    said = replies(hub, message, "long")
    assert len(said) == 1 and len(said[0]) == LONGEST, [len(text) for text in said]
    assert said[0] == ("done long " + "\u00e9" * 250_000)[:LONGEST - len(CUT)] + CUT, said[0][-200:]
    one_answer(hub, bot.do("next"), "next")


@case
def an_event_larger_than_the_hub_takes(company):
    """Three million characters in one message on the way do not cost the turn its answer."""
    hub, computer = company.hub, company.computer("wide").enrol().start()
    bot = computer.bot("wide")
    message = bot.do("wide", note=3_000_000)
    run = one_answer(hub, message, "wide", seconds=120)
    sizes = [len(row["payload"]) for row in events(hub, run)]
    print("  largest event kept", max(sizes))
    assert max(sizes) > 100_000, sizes
    one_answer(hub, bot.do("next"), "next")


# Fills memory until the kernel says that nine tenths of it are in use, and holds it until its input closes.
FILL = """
import sys
def share():
    seen = {line.split(':')[0]: int(line.split()[1]) for line in open('/proc/meminfo')}
    return 1 - seen['MemAvailable'] / seen['MemTotal']
kept = []
while share() < .9:
    kept.append(b'x' * (32 << 20))
print(round(share() * 100), flush=True)
sys.stdin.read()
"""


@case
def full_memory_holds_a_new_turn(company):
    """A computer that is out of memory says so and starts nothing. It starts the turn when there is room again."""
    hub, computer = company.hub, company.computer("full").enrol().start()
    bot = computer.bot("full")
    one_answer(hub, bot.do("before"), "before")
    # The first thing the kernel would end is the filler, not the hub or the runner.
    filler = subprocess.Popen(["choom", "-n", "1000", "--", sys.executable, "-c", FILL], stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, text=True)
    try:
        print("  memory in use", filler.stdout.readline().strip(), "%")
        message = bot.do("waits")

        def reason():
            found = hub.rows("SELECT p.wait_reason FROM start_places p JOIN attempts a ON a.id=p.attempt_id "
                             "JOIN jobs j ON j.id=a.job_id WHERE j.message_id=?", message["id"])
            return found and found[0]["wait_reason"].startswith("computer busy: memory ") and found[0]["wait_reason"]
        print("  the hub was told:", eventually(reason, 60, lambda: f"no word on the wait {attempts(hub, message)}"))
        time.sleep(10)
        assert not computer.journal("start", "waits"), "a turn started with no memory left"
        assert filler.poll() is None, "the filler ended early"
    finally:
        filler.kill()
        filler.wait()
    began = time.monotonic()
    one_answer(hub, message, "waits", seconds=120)
    print("  answered %.1f s after there was room" % (time.monotonic() - began))


if __name__ == "__main__":
    real_hub.main()
