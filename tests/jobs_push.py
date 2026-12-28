"""Managed checkout freshness after a synthetic repository push hint."""

import json
from threading import Event
import time

from integration import fixture, run
from worktrees import git


def pushed_checkout():
    with fixture([], "stream-events") as hub:
        normal = hub.handle
        first_claim, caught_up, settled = Event(), Event(), Event()
        base = hub.root / "repos/fixture__push"
        cache = hub.root / "mirrors/fixture__push.fetch.json"
        linked = hub.root / "mirrors/fixture__linked.fetch.json"
        unrelated = hub.root / "mirrors/fixture__other.fetch.json"
        sentinel = hub.root / "other-data"
        sentinel.write_text("unchanged")
        revisions = []
        config = hub.root / "runner.json"
        config.write_text(json.dumps(dict(json.loads(config.read_text()), idle_exit_ms=10000)))

        def change(text):
            (base / "fixture.txt").write_text(text)
            git(base, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                "commit", "-am", "Synthetic publication")
            revisions.append(git(base, "rev-parse", "HEAD"))

        def stream(_, out):
            assert first_claim.wait(8)
            out.write(b'event: ready\ndata: {"seq":1}\n\n')
            out.flush()
            assert caught_up.wait(8)
            linked.symlink_to(sentinel)
            change("first")
            head = base / ".git/FETCH_HEAD"
            original = head.read_bytes() if head.exists() else None
            out.write(b'event: runner\nid: 2\ndata: {"kind":"pushed","bots":["bot2","bot1","bot1"]}\n\n')
            out.flush()
            deadline = time.monotonic() + 5
            while True:
                if cache.is_file():
                    try:
                        state = json.loads(cache.read_text())
                    except json.JSONDecodeError:
                        state = {}
                    # The invalidation record precedes the ref movements.
                    # Wait for a committed observation of this push.
                    if state.get("turn") == "push-hint" and state.get("stale") is False:
                        break
                assert time.monotonic() < deadline, "push was deferred until another turn"
                time.sleep(.01)
            assert not hub.claims and state["tracked"] == revisions[0]
            assert git(base, "rev-parse", "refs/tico/fetched/origin/main") == revisions[0]
            assert (head.read_bytes() if head.exists() else None) == original
            assert linked.is_symlink() and sentinel.read_text() == "unchanged" and not unrelated.exists()

            # A second publication before the next chat must still be seen.
            change("second")
            hub.pending.append("chat")
            out.write(b'event: runner\nid: 3\ndata: {"kind":"work","bots":["bot1"]}\n\n')
            out.flush()
            assert settled.wait(8)
            out.write(b'event: runner\nid: 4\ndata: {"kind":"capacity"}\n\n')
            out.flush()
            hub.release.wait(15)

        def handle(path, data, key):
            status, answer = normal(path, data, key)
            if path == "runners/assignments":
                for index, suffix in enumerate(("push", "linked", "other"), 1):
                    answer.append(dict(bot=f"bot{index}", runner_id="test", config={"harness": "pi"},
                                       fixture_repository=f"fixture/{suffix}"))
            elif path == "runners/heartbeat":
                assert "push_hints_v1" in data["capabilities"]
                answer.update(start_places=True, restart=settled.is_set())
            elif path == "jobs/claim":
                assert data["start_places"] is True
                first_claim.set()
                if hub.heartbeat >= 2:
                    caught_up.set()
                if answer["attempt"]:
                    answer["attempt"].update(chat=True, fixture_repository="fixture/push")
            elif path == "attempts/a1/started":
                state = json.loads(cache.read_text())
                assert state["turn"] == "a1" and state["tracked"] == revisions[1] and state["stale"] is False
                assert not state.get("behind")
                assert (hub.root / "tasks/a1/fixture__push/fixture.txt").read_text() == "second"
            elif path == "attempts/a1/complete":
                settled.set()
            return status, answer

        hub.handle, hub.stream = handle, stream
        run(hub)
        assert hub.claims == 1 and hub.completions["a1"]["outcome"] == "completed"
        assert linked.is_symlink() and sentinel.read_text() == "unchanged" and not unrelated.exists()


if __name__ == "__main__":
    pushed_checkout()
    print("PASS pushed_checkout", flush=True)
