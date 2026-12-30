"""Takes five protections out of this checkout, for tests/real_os_attacks.py --unprotected.

It changes the source of a throwaway build and nothing else. A text that is not
there exactly as often as expected ends it, so it cannot fall behind the source."""
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CUTS = [
    # The book of numbers that were given out before.
    ("src/isolation/users.c", "static int read_book(void) {\n", "static int read_book(void) {\n    if (users.state >= 0) return 1;\n", 1),
    ("src/isolation/users.c", "    if (user->kept) return 1;\n", "    if (user->uid) return 1;\n", 1),
    # The user of the shared browser.
    ("src/browser_bridge.blood", "Local.act(BROWSER_USER)", "Local.act(BROWSER_USER[0..0])", 2),
    # Only plain files are read, and never waited for.
    ("src/host.c", "    int fd = open(name, O_RDONLY | O_CLOEXEC | O_NONBLOCK);\n    if (fd < 0) return -1;\n    size_t used = 0;\n    int64_t size = -1;\n",
     "    int fd = open(name, O_RDONLY | O_CLOEXEC);\n    if (fd < 0) return -1;\n    size_t used = 0;\n    int64_t size = -1;\n", 1),
    # The most places at the Git desk for one agent.
    ("src/isolation/probe.c", "same >= DESK_GUEST", "same > DESK_SEATS", 1),
    # The look through /tmp after a job.
    ("src/jobs/keeper.blood", 'KEEP_TIDY: str = r#"me=$(id -u);', 'KEEP_TIDY: str = r#"exit 0; me=$(id -u);', 1),
]

for name, old, new, times in CUTS:
    path = ROOT / name
    text = path.read_text()
    if text.count(old) != times:
        raise SystemExit(f"{name} holds this {text.count(old)} times and not {times}: {old!r}")
    path.write_text(text.replace(old, new))
print(f"{len(CUTS)} protections are gone from this checkout")
