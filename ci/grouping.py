"""Static split by elapsed time in C4 worker 1, largest fixture first."""
from collections import Counter

GROUPS = (
    ("integration", "mcp_launch", "providers/skills", "capability_offers", "providers/context"),
    ("providers/process", "channel", "screen_poll", "commands", "closed_wal", "accounts", "providers/pinned"),
    ("admission", "bridge", "jobs_reminders", "lifecycle", "worktrees", "maintenance", "account_fence", "storage", "isolation"),
    ("wire_contract", "jobs", "account_offers", "providers/voice", "providers/acp_connect", "browser", "providers/fallback", "trust", "catalog", "providers/replay", "services"),
)


def group(drivers, name):
    assert len(drivers) == len(set(drivers)) == 32
    assert Counter(drivers) == Counter(item for part in GROUPS for item in part)
    if name == "serial":
        return drivers
    chosen = GROUPS["ABCD".index(name)]
    return tuple(driver for driver in drivers if driver in chosen)
