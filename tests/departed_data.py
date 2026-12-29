"""Recheck one departed bot's managed checkout, then park it without deleting it."""
from http.server import BaseHTTPRequestHandler
import json
import os
from pathlib import Path
import subprocess
import sys
import time

sys.dont_write_bytecode = True
import integration  # noqa: E402
import worktrees  # noqa: E402


DATA = "scratch/fixture-data/bot-qa.data"
RETAINED = "scratch/fixture-retained/bot-qa.data"
NAME = "fixture/qa"
HELD = DATA + "/repo/app.log"


class NoHub(BaseHTTPRequestHandler):
    def handle(self):
        self.server.unexpected += 1
        self.connection.close()


def age_tree(data):
    old = int(time.time()) - 86400 - 600
    for root, _, files in os.walk(data, topdown=False):
        for name in files:
            os.utime(Path(root) / name, (old, old), follow_symlinks=False)
        os.utime(root, (old, old), follow_symlinks=False)


def exercise(hub):
    hub.unexpected = 0
    hub.RequestHandlerClass = NoHub
    root = hub.root
    settings = root / "runner.json"
    runner = json.loads(settings.read_text())
    data = root / DATA
    repo = data / "repo"
    kept = root / RETAINED
    mirror = root / "mirrors/fixture__qa.git"
    worktrees.invoke(root, "sync", name=NAME)
    assert worktrees.invoke(root, "report", name=NAME)["orphan_review"] == "main_mirrored"
    data.mkdir(parents=True)
    (root / "repos/fixture__qa").rename(repo)
    initial = data.stat().st_ino
    head = worktrees.git(repo, "rev-parse", "HEAD")
    assert worktrees.git(mirror, "rev-parse", "refs/heads/main") == head
    tracked = repo / "fixture.txt"
    content = tracked.read_bytes()
    index = repo / ".git/index"
    original_index = index.read_bytes()

    def run(expected=False, **overrides):
        spec = dict(data=True, repositories={"qa": NAME}, assigned=[], held=[])
        spec.update(overrides)
        settings.write_text(json.dumps(dict(runner, synthetic={"departed": spec})))
        result = subprocess.run([integration.RUNNER, "maintenance", "departed"], **hub.options,
                                capture_output=True, timeout=30, check=True)
        report = json.loads(result.stdout)
        assert not hub.unexpected
        assert report["parked_data"] == ([DATA] if expected else [])
        assert report["freed_bytes"] == 0
        if not expected:
            assert data.stat().st_ino == initial and index.read_bytes() == original_index
        return report

    run()  # The complete checkout is still recent.
    age_tree(data)
    assert run(review_only=True)["reviewed_data"] == [DATA]
    assert not kept.exists()
    run(data=False)
    run(assigned=None)
    run(assigned=["qa"])
    run(returned=None)
    run(returned=["qa"])
    run(repositories={"qa": NAME, "alias": NAME}, returned=["alias"])
    run(repositories={"qa": "fixture/other"})
    run(held=None)
    run(held=[HELD])
    run(arriving_held=[HELD])
    assert not (repo / "app.log").exists()
    # A lock appeared after publication was proved. Age the lock too, so
    # the checkout is refused on Git activity alone, not on file freshness.
    lock = repo / ".git/index.lock"
    lock.touch()
    age_tree(data)
    assert run()["parked_data"] == [] and lock.is_file()
    assert tracked.read_bytes() == content
    lock.unlink()
    age_tree(data)
    tracked.touch()
    run()  # A recent nested file keeps the old data directory in place.
    tracked.write_bytes(content + b"synthetic draft\n")
    age_tree(data)
    run()
    assert tracked.read_bytes().endswith(b"synthetic draft\n")
    tracked.write_bytes(content)

    extra = data / "unrelated"
    extra.touch()
    age_tree(data)
    run()
    extra.unlink()
    alias = root / "checkout-alias"
    os.link(tracked, alias)
    age_tree(data)
    run()
    alias.unlink()
    age_tree(data)

    # A separate valid repository under the expected mirror name cannot
    # establish publication of the original checkout's objects.
    worktrees.invoke(root, "sync", name="fixture/other")
    other = root / "mirrors/fixture__other.git"
    assert worktrees.git(other, "rev-parse", "refs/heads/main") != head
    original = root / "saved-mirror.git"
    mirror.rename(original)
    run()
    mirror.symlink_to(original, target_is_directory=True)
    run()
    mirror.unlink()
    other.rename(mirror)
    (mirror / "tico-managed").write_text("fixture__qa")
    run()
    mirror.rename(other)
    original.rename(mirror)

    kept.mkdir(parents=True)
    sentinel = kept / "existing"
    sentinel.write_text("retain")
    run()
    assert sentinel.read_text() == "retain"
    kept.rename(root / "earlier-retention")
    assert run(review_only=True)["reviewed_data"] == [DATA]
    run(expected=True)
    assert not data.exists() and kept.stat().st_ino == initial
    assert (kept / "repo/fixture.txt").read_bytes() == content
    assert (kept / "repo/.git/index").read_bytes() == original_index
    assert worktrees.git(kept / "repo", "rev-parse", "HEAD") == head
    assert worktrees.git(mirror, "rev-parse", "refs/heads/main") == head
    assert not hub.unexpected


with integration.fixture() as fixture:
    exercise(fixture)
print("PASS departed bot data review, late lock, activity, mirror and recoverable parking")
