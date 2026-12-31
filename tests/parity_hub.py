"""Run identical hub cases for three independent runner builds on Tico Cloud.

The historical --reference fixture requires a specific failure and silently
skips some tests on Rust. Keep those expectations out of this comparison.
"""
import hashlib
import os
from pathlib import Path
import sys
import tempfile
import traceback

import real_hub as hub
import real_tools as tools


def resumed_large_conversation(company):
    """Check the hub's real claim and the provider's decoded input together."""
    check_page(company, 6, 48000)


def resumed_page_above_64_mib(company):
    """Each POST fits the hub. The unabridged history alone exceeds 64 MiB."""
    check_page(company, 45, 100000, other_work=True)


def check_page(company, count, repeats, other_work=False):
    api = company.hub
    computer = company.computer("longchat").enrol().start()
    neighbor = computer.bot("neighbor") if other_work else None
    bot = computer.bot("longchat")
    seed = bot.do("wideseed")
    first = hub.one_answer(api, seed, "wideseed")
    address = dict(to="bot:" + bot.slug, conversation_id=seed["conversation_id"])
    expected, deferred = [], []
    for index in range(count):
        # The hub separately includes a 1,500-character summary per deferral.
        # Place the complete test span beyond it, so a summary cannot pass.
        payload = ("ordinary words " * repeats) + f'line {index} 東京 🧭 e\u0301\n"quoted"\\path'
        text = ("context " * 220) + f"BEGIN-WIDE-{index}\n{payload}\nEND-WIDE-{index}"
        message = api.call("POST", "messages", dict(**address, text=text, delivery="defer", defer_for="never"))
        assert message["conversation_id"] == seed["conversation_id"]
        assert message["sent_as"]["delivery"] == "defer", message["id"]
        assert message["body"] == text, message["id"]
        deferred.append(message["id"])
        expected.append([str(index), hashlib.sha256(payload.encode()).hexdigest()])
    wake = api.call("POST", "messages", dict(**address, text="acme-do widefollowup"))
    if neighbor:
        # Wait for a real lease so a small job cannot simply beat the
        # large one into the queue and mask a blocked claim loop.
        hub.eventually(lambda: hub.attempts(api, wake), 60, "no lease for the resumed page")
        small = neighbor.do("neighbor")
        hub.one_answer(api, small, "neighbor", seconds=120)
    second = hub.one_answer(api, wake, "widefollowup", seconds=120)
    assert first["thread_id"] and second["thread_id"] == first["thread_id"]
    assert hub.result(second)["session"]["kind"] == "resumed"
    starts = [row["name"] for row in computer.journal("start")]
    rest = ["neighbor", "widefollowup"] if neighbor else ["widefollowup"]
    assert starts[:1] == ["wideseed"] and sorted(starts[1:]) == rest, starts
    assert all(not api.rows("SELECT id FROM jobs WHERE message_id=?", mid) for mid in deferred)
    [seen] = computer.journal("history", "widefollowup")
    assert seen["thread"] == first["thread_id"]
    assert seen["starts"] == seen["ends"] == len(expected) and seen["parts"] == expected, seen


def main():
    runner, role, shard = Path(sys.argv[1]).resolve(strict=True), sys.argv[2], int(sys.argv[3])
    assert role in ("old", "rust", "blood") and 1 <= shard <= 7
    failures = []
    old = Path(sys.argv[4]).resolve(strict=True) if shard == 5 else None
    if shard < 5:
        cases = list(hub.CASES)[shard - 1::4]
        if shard == 2:
            cases.append(resumed_large_conversation)
    elif shard == 5:
        cases = list(tools.CASES)
    elif shard == 7:
        cases = [resumed_page_above_64_mib]
    else:
        # Import last. The jobs driver replaces the hub case list with its
        # own, including the oversized event omitted by the Rust workflow.
        import real_jobs
        cases = list(real_jobs.real_hub.CASES)
    assert cases and len({case.__name__ for case in cases}) == len(cases)

    def run(batch, binary, other=None, direction=""):
        with tempfile.TemporaryDirectory(prefix="parity-", dir=os.environ["RUNNER_TEMP"]) as tmp:
            company = hub.Company(Path(tmp), binary, other, False)
            company.functional_only = True
            company.native_enrollment = True
            company.migration_candidate = runner if role == "blood" else None
            company.rust_layout = role != "blood" if not direction else binary == old or role == "rust"
            try:
                for case in batch:
                    name = direction + case.__name__
                    print("::group::" + name, flush=True)
                    try:
                        case(company)
                        print("PASS", role, name, flush=True)
                    except Exception:
                        failures.append(name)
                        traceback.print_exc(file=sys.stdout)
                        if company.hub.process is None:
                            company.hub.start()
                        print("FAIL", role, name, flush=True)
                    finally:
                        company.close_computers()
                        print("::endgroup::", flush=True)
            finally:
                company.hub.stop()

    run(cases, runner)
    if shard == 5:
        handoff = [hub.handed_over, hub.handed_over_after_a_kill]
        run(handoff, old, runner, "from-old/")
        if old != runner:
            run(handoff, runner, old, "to-old/")
    if failures:
        raise SystemExit("Failed " + ", ".join(failures))


if __name__ == "__main__":
    main()
