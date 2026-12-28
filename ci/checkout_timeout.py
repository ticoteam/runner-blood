"""Only the hosted timing build gets a fixed smudge delay and a shorter add deadline."""
import json
import os
from pathlib import Path

assert os.environ["RUNNER_ENVIRONMENT"] == "github-hosted"
folder = Path(os.environ["RUNNER_TEMP"]).resolve(strict=True) / "late-edit"
relative = Path("src/worktrees/git.blood")
copy = folder / relative
assert copy.resolve(strict=True) == copy and copy.stat().st_nlink == 1
assert not copy.samefile(relative)
source = copy.read_text()
assert source == relative.read_text()
# Set only on a real locked add in this disposable build. The filter runs
# inside the checkout and holds a lock so the test can detect a surviving child.
filter_command = """exec /usr/bin/python3 -I -S -c 'import time,fcntl,sys
from pathlib import Path
cwd = Path.cwd()
root = cwd.parents[2] if cwd.parent.name == "one" else cwd.parents[1]
if (root / ".slow-checkout").is_file():
    with (root / "writing").open("w") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        print("blocked", file=f, flush=True)
        time.sleep(8)
sys.stdout.buffer.write(sys.stdin.buffer.read())'"""
needle = """    for arg in args { cmd.args.push(arg.clone()) }
    cmd.timeout_ns = 30000000000"""
assert source.count(needle) == 1
replacement = """    cmd.timeout_ns = 30000000000
    if args[0] == "worktree" && args.contains("add") && args.contains("--lock") {
        cmd.args.push("-c")
        cmd.args.push(FILTER)
        cmd.args.push("-c")
        cmd.args.push("filter.slow.required=true")
        cmd.timeout_ns = 2000000000
    }
    for arg in args { cmd.args.push(arg.clone()) }""".replace("FILTER", json.dumps("filter.slow.smudge=" + filter_command))
copy.write_text(source.replace(needle, replacement))
