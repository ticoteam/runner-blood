"""Pause immediately before Git creates a worktree in the hosted disposable build."""
import json
import os
from pathlib import Path

assert os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted"
temp = Path(os.environ["RUNNER_TEMP"]).resolve(strict=True)
copy = temp / "late-edit"
relative = Path("src/worktrees/checkout.blood")
target = copy / relative
assert target.resolve(strict=True) == target and target.stat().st_nlink == 1
assert not target.samefile(relative)
source = target.read_text()
assert source == relative.read_text()
needle = '        let _ = git(base, ["worktree", "add", "--quiet", "-b", branch, "$root/$path", target])?'
assert source.count(needle) == 1

program = r"""
from pathlib import Path
import time

assert Path(".synthetic").is_file() and Path(".checkout-grace").is_file()
assert not Path("tasks/a1/fixture__project").exists()
with Path("before-add").open("x") as marker:
    print(time.monotonic_ns(), file=marker)
deadline = time.monotonic() + 7
while not Path("allow-add").is_file():
    if time.monotonic() >= deadline:
        raise SystemExit(1)
    time.sleep(0.01)
with Path("leaving-add-gate").open("x") as marker:
    print(time.monotonic_ns(), file=marker)
print("continue")
"""
inject = '''
        if scoped && name == "fixture/project" && task == "a1" && entry_exists(".checkout-grace")? {
            let gate = std.sys.command("/usr/bin/python3")
            gate.args = ["-I", "-S", "-c", PROGRAM]
            gate.env = .Some(["HOME=/dev/null", "PATH=/usr/bin:/bin", "LC_ALL=C"])
            gate.cwd = root.clone()
            gate.timeout_ns = 9000000000
            let result = std.sys.Process.run(gate) catch { _ => fail Refusal { detail: "checkout gate failed" } }
            if result.stdout.trim() != "continue" { fail Refusal { detail: "checkout gate timed out" } }
        }
'''.replace("PROGRAM", json.dumps(program))
target.write_text(source.replace(needle, inject + needle))
