#!/usr/bin/env python3
"""Write src/providers/command_paths.blood from Tico's own list of command paths.

    python3 ci/command_paths.py TICO/runner-rs/src/hosts/hub_paths.rs [--check]

A tool event shows only words from this list. An argument is never one of them."""
import re
import sys
from pathlib import Path

TARGET = Path(__file__).resolve().parents[1] / "src/providers/command_paths.blood"
HEAD = """namespace runner.providers;

// Written by ci/command_paths.py from Tico's list of command paths. Do not edit.
// What may follow a command's first word, each path between two commas, or
// nothing where Tico has no such command.
priv fn command_paths(top: str) -> Option<str> {
    match top {
"""


def render(source):
    listed = re.findall(r'"([^"]+)"', source.split("const HUB_PATHS", 1)[1].split("];", 1)[0])
    paths = set(listed)
    assert paths and all(re.fullmatch(r"[a-z0-9-]+( [a-z0-9-]+)*", path) for path in paths)
    assert all(" " not in path or path.rsplit(" ", 1)[0] in paths for path in paths), "a path without its parent"
    tops = {}
    for path in sorted(paths):
        top, _, rest = path.partition(" ")
        tops.setdefault(top, []).extend([rest] if rest else [])
    # Two names of one command share a row.
    rows = {}
    for top, rest in tops.items():
        rows.setdefault(",".join(["", *rest, ""]) if rest else ",", []).append(top)
    body = "".join(f"        {' | '.join(f'{chr(34)}{top}{chr(34)}' for top in names)} => .Some(\"{rest}\"),\n"
                   for rest, names in rows.items())
    return HEAD + body + "        _ => .None,\n    }\n}\n"


def main():
    text = render(Path(sys.argv[1]).read_text())
    if "--check" in sys.argv[2:]:
        assert TARGET.read_text() == text, f"{TARGET.name} is out of date"
    else:
        TARGET.write_text(text)


if __name__ == "__main__":
    main()
