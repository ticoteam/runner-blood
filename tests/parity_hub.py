"""Run identical hub cases for three independent runner builds on Tico Cloud.

The historical --reference fixture requires a specific failure and silently
skips some tests on Rust. Keep those expectations out of this comparison.
"""
import os
from pathlib import Path
import sys
import tempfile
import traceback

import real_hub as hub
import real_tools as tools


def main():
    runner, role, shard = Path(sys.argv[1]).resolve(strict=True), sys.argv[2], int(sys.argv[3])
    assert role in ("old", "rust", "blood") and 1 <= shard <= 6
    failures = []
    old = Path(sys.argv[4]).resolve(strict=True) if shard == 5 else None
    if shard < 5:
        cases = list(hub.CASES)[shard - 1::4]
    elif shard == 5:
        cases = list(tools.CASES)
    else:
        # Import last. The jobs driver replaces the hub case list with its
        # own, including the oversized event omitted by the Rust workflow.
        import real_jobs
        cases = list(real_jobs.real_hub.CASES)
    assert cases and len({case.__name__ for case in cases}) == len(cases)

    def run(batch, binary, other=None, direction=""):
        with tempfile.TemporaryDirectory(prefix="parity-", dir=os.environ["RUNNER_TEMP"]) as tmp:
            company = hub.Company(Path(tmp), binary, other, False)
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
