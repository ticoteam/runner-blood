"""The soak, with a line at regular turn counts and where the memory lies. Usage: memory.py RUNNER [soak options]."""
from pathlib import Path
import json
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tests"))
import real_soak  # noqa: E402

STEP, hubs, seen = 2000, [], [0]
first = real_soak.sample


class Hub(real_soak.Hub):
    def __init__(self, *rest, **named):
        super().__init__(*rest, **named)
        hubs.append(self)


def places(pid):
    """Resident kilobytes of the heap, of each larger nameless mapping, and of the rest."""
    found, name, size = dict(heap=0, nameless=0, files=0, stacks=0), "", 0
    large = []
    for line in Path(f"/proc/{pid}/smaps").read_text().splitlines():
        if re.match(r"[0-9a-f]+-[0-9a-f]+ ", line):
            name = (line.split(maxsplit=5) + [""])[5]
        elif line.startswith("Size:"):
            size = int(line.split()[1])
        elif line.startswith("Rss:"):
            kept = int(line.split()[1])
            kind = "heap" if name == "[heap]" else "stacks" if name.startswith("[stack") else "files" if name else "nameless"
            found[kind] += kept
            if kind == "nameless" and kept > 400:
                large.append([size, kept])
    return found | dict(large=sorted(large, reverse=True)[:12])


def sample(lab, *rest):
    row = first(lab, *rest)
    turns = hubs[0].settled
    if turns // STEP > seen[0]:
        seen[0] = turns // STEP
        print("at", turns, "turns:", json.dumps({name: row[name] for name in ("rss_kb", "anon_kb", "connections", "descriptors", "children", "database_kb")}
                                                 | places(lab.process.pid)), flush=True)
    return row


real_soak.sample, real_soak.Hub = sample, Hub
real_soak.main()
