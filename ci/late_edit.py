"""Insert only synthetic file writes in a separate hosted build. Keep both Git decisions real."""
import json
import os
from pathlib import Path
import shutil

assert os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted"
dest = Path(os.environ["RUNNER_TEMP"]) / "late-edit"
dest.mkdir()
shutil.copytree("src", dest / "src")
shutil.copy("package.blood", dest)
target = dest / "src/worktrees/scratch.blood"
source = target.read_text()
program = r"""
import os
from pathlib import Path
file = Path("fixture.txt")
assert file.is_file() and not file.is_symlink()
old = file.stat()
assert old.st_nlink == 1 and old.st_mtime_ns == 1700000000123456789
data = file.read_bytes()
assert data == b"Synthetic repository fixture/project\n"
file.write_bytes(b"s" + data[1:])
os.utime(file, ns=(old.st_atime_ns, old.st_mtime_ns))
now = file.stat()
assert now.st_size == old.st_size and now.st_mtime_ns == old.st_mtime_ns
print("edited")
"""
for lane, needle in (
    ("before-check", "            // The mirror lookup can take time."),
    ("before-move", "            park_extra(path, name, true, mut sweep)?"),
):
    assert source.count(needle) == 1
    inject = '''
            if name == "LANE" {
                let edit = std.sys.command("/usr/bin/python3")
                edit.args = ["-I", "-S", "-c", PROGRAM]
                edit.env = .Some(["HOME=/dev/null", "PATH=/usr/bin:/bin", "LC_ALL=C"])
                edit.cwd = path.clone()
                edit.timeout_ns = 5000000000
                let written = std.sys.Process.run(edit) catch { _ => fail Refusal { detail: "edit failed" } }
                if written.stdout.trim() != "edited" { fail Refusal { detail: "edit missing" } }
            }
'''.replace("LANE", lane).replace("PROGRAM", json.dumps(program))
    source = source.replace(needle, inject + needle)
target.write_text(source)
