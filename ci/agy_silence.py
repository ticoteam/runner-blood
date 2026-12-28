"""Use the reference test interval only in the isolated hosted timing build."""
import os
from pathlib import Path

folder = Path(os.environ["RUNNER_TEMP"]).resolve(strict=True) / "late-edit"
relative = Path("src/providers/acp_silence.blood")
copy = folder / relative
assert copy.resolve(strict=True) == copy and copy.stat().st_nlink == 1
assert not copy.samefile(relative)
source = copy.read_text()
assert source == relative.read_text()
needle = "fn acp_silence_ms() -> u64 { 900000 }"
assert source.count(needle) == 1
copy.write_text(source.replace(needle, "fn acp_silence_ms() -> u64 { 3000 }"))
