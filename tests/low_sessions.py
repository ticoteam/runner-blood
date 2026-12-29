"""Synthetic low-disk cleanup against an isolated Git workspace and loopback hub."""

import json
import os
import subprocess
import sys

sys.dont_write_bytecode = True
from departed import REPOS, open_session  # noqa: E402
from integration import fixture  # noqa: E402
from worktrees import ENV, RUNNER, git  # noqa: E402


NOW = "2026-11-27T12:00:00+00:00"
DAY = "2026-11-26T12:00:00+00:00"
OLD = "2026-11-01T12:00:00+00:00"
JUST = "2026-11-27T11:59:59Z"


def row(task, status="open", owner="bot:dev", last=OLD):
    return dict(bot="qa", task=task, status=status, owner=owner, last_turn_at=last)


def blocks(tree):
    return sum(file.lstat().st_blocks * 512 for file in (tree, *tree.rglob("*")))


def sweep(hub, answers, expected, *, fail_page=None, **fields):
    spec = dict(repositories={"qa": REPOS["qa"]}, held=[], running=[], now=NOW,
                needed_bytes=1 << 30)
    spec.update(fields)
    config = hub.root / "runner.json"
    settings = json.loads(config.read_text())
    settings["synthetic"] = dict(low_sessions=spec)
    config.write_text(json.dumps(settings))
    pages = []
    keys = set()
    names = sorted(expected)
    previous = hub.handle

    def handle(path, data, key):
        assert path == "runners/me/session-tasks"
        assert key and key not in keys
        keys.add(key)
        start = 500 * len(pages)
        tasks = names[start:start + 500]
        assert data == {"sessions": [{"bot": "qa", "task": t} for t in tasks]} and tasks
        assert all((hub.root / "tasks" / t / "fixture__qa/.git").is_file() for t in answers)
        pages.append(len(tasks))
        if len(pages) == fail_page:
            return 503, {}
        # A lack of history for other queried folders grants no permission.
        return 200, {"sessions": [answers[t] for t in tasks if t in answers]}

    hub.handle = handle
    try:
        result = subprocess.run([RUNNER, "maintenance", "low-sessions"], cwd=hub.root,
                                env=ENV, timeout=90, capture_output=True, check=True)
    finally:
        hub.handle = previous
    assert not hub.errors, len(hub.errors)
    report = json.loads(result.stdout)
    assert report["batches"] == pages, (report["batches"], pages)
    return report


def pages():
    with fixture() as hub:
        root = hub.root
        names = [f"t{i:04}" for i in range(1201)]
        answers = {
            "t0000": row("t0000", owner="bot:qa"),
            "t0500": row("t0500", last=DAY),
            "t1200": row("t1200", status="declined", last=JUST),
        }
        paths = {task: open_session(root, "qa", task) for task in answers}
        # Three real sessions span the pages. Discovery needs only a folder
        # and a regular pointer file. No fake marker can authorize eviction.
        for task in names:
            if task not in paths:
                folder = root / "tasks" / task / "fixture__qa"
                folder.mkdir(parents=True)
                (folder / ".git").write_text("no local registration\n")
        extra = root / "tasks/untrusted/fixture__qa"
        extra.mkdir(parents=True)
        (extra / ".git").symlink_to(root / paths["t0000"] / ".git")

        zero = sweep(hub, answers, names, needed_bytes=0)
        assert zero["complete"] and zero["batches"] == [] and zero["freed_bytes"] == 0
        failed = sweep(hub, answers, names, fail_page=3)
        assert not failed["complete"] and failed["batches"] == [500, 500, 201]
        assert failed["reclaimed"] == failed["parked"] == [] and failed["freed_bytes"] == 0
        assert all((root / p).is_dir() for p in paths.values())

        target = root / paths["t1200"]
        head = git(target, "rev-parse", "HEAD")
        size = blocks(target)
        report = sweep(hub, answers, names, needed_bytes=size)
        assert report["complete"] and report["batches"] == [500, 500, 201]
        assert report["candidates"] == [paths[t] for t in ("t1200", "t0500", "t0000")]
        assert report["reclaimed"] == [paths["t1200"]] and report["parked"] == []
        assert report["freed_bytes"] == size and size > 0
        assert not target.exists() and not (root / "retired/t1200/fixture__qa").exists()
        assert (root / paths["t0000"]).is_dir() and (root / paths["t0500"]).is_dir()
        assert (extra / ".git").is_symlink()
        assert open_session(root, "qa", "t1200") == paths["t1200"]
        assert git(target, "rev-parse", "HEAD") == head
        print("PASS low sessions 500, 500, 201 and final-page failure, byte goal and reopen")


def priority():
    answers = {entry["task"]: entry for entry in [
        row("own-old", owner="bot:qa", last="2026-11-20T12:00:00+00:00"),
        row("dev-recent", last="2026-11-26T12:00:01+00:00"),
        row("dev-a-day", last=DAY),
        row("pm-old", owner="bot:pm", last="2026-11-22T12:00:00+00:00"),
        row("own-day", "snoozed", "bot:qa", "2026-11-25T12:00:00Z"),
        row("just-done", "closed", "", JUST),
        row("closing", "done", "bot:qa", JUST),
        row("done-old", "done"),
        row("running"),
        dict(bot="qa", task="older-server", status="open"),
        dict(bot="qa", task="older-closed", status="done"),
        row("no-owner", owner=""),
    ]}
    with fixture() as hub:
        root = hub.root
        paths = {t: open_session(root, "qa", t) for t in answers}
        active = [dict(bot="qa", lane=f"task:{t}") for t in ("running", "closing")]
        options = dict(running=active)
        order = ["done-old", "just-done", "pm-old", "dev-a-day", "own-old", "own-day"]
        query = sweep(hub, answers, paths, review_only=True, **options)
        assert query["complete"] and query["candidates"] == [paths[t] for t in order]
        assert query["reclaimed"] == query["parked"] == [] and query["freed_bytes"] == 0
        protected = "retired/pm-old/fixture__qa/file.txt"
        held = f'{paths["own-day"]}/notes'
        file = root / paths["done-old"] / "fixture.txt"
        before = file.stat()
        data = file.read_bytes()
        changed = bytes([data[0] ^ 32]) + data[1:]
        file.write_bytes(changed)
        os.utime(file, ns=(before.st_atime_ns, before.st_mtime_ns))
        assert file.stat().st_mtime_ns == before.st_mtime_ns
        wanted = ["just-done", "dev-a-day", "own-old"]
        size = sum(blocks(root / paths[t]) for t in wanted)
        report = sweep(hub, answers, paths, held=[held], arriving_held=[protected], **options)
        assert report["complete"] and report["candidates"] == query["candidates"]
        assert report["reclaimed"] == [paths[t] for t in wanted]
        assert report["freed_bytes"] == size and report["parked"] == []
        for task, path in paths.items():
            assert (root / path).is_dir() == (task not in wanted), task
            assert not (root / "retired" / task / "fixture__qa").exists(), task
        assert file.read_bytes() == changed
        print("PASS low sessions finished first, exact day cutoff, running, held and edited vetoes")


if __name__ == "__main__":
    pages()
    priority()
