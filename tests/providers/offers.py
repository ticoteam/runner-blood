"""Capability checks through managed claims, saved sessions and synthetic peers."""
from pathlib import Path
import sqlite3

from continuation import bound

FALLBACK = {"harness": "codex", "fallback": {"harness": "antigravity", "model": "gemini-4-neon"}}


def sessions(hub):
    with sqlite3.connect(hub.root / "runner.sqlite") as db:
        return dict(db.execute("SELECT conversation, thread FROM sessions"))


def pages(integration, claim):
    page = {"make_page": {"task": {"id": "report", "name": "page-report"}},
            "history": [{"id": "private", "body": "private-history"}],
            "learned": {"personal": "private-history"}, "github_repository": "team/repository",
            "fixture_grants": [{"env": "FIXTURE_PRIVATE", "source": "synthetic", "revision": 1}]}
    words = ["ordinary", "page-one", "page-crash", "page-two", "offer-fallback", "ordinary-again"]
    settings = {"a1": {}, "a2": page, "a3": {**page, "config": {"harness": "codex", "fallback": {"off": True}}},
                "a4": page, "a5": {**page, "config": FALLBACK}, "a6": {}}
    with integration.fixture(words, mode="resume") as hub:
        untouched = hub.root / "page-preserved"
        untouched.write_text("unchanged")
        claim(hub, "codex", settings)
        original = hub.handle

        def handle(path, data, key):
            if path.endswith("/complete"):
                assert not list(hub.root.glob(".page-*"))
                assert untouched.read_text() == "unchanged"
            return original(path, data, key)

        hub.handle = handle
        integration.run(hub)
        assert hub.completions["a3"]["outcome"] == "failed"
        for aid, expected in (("a1", "codex-a1"), ("a2", "codex-a2"), ("a4", "codex-a4"),
                              ("a5", "antigravity-a5"), ("a6", "codex-a1")):
            assert hub.completions[aid]["outcome"] == "completed", aid
            assert hub.completions[aid]["text"] == expected, aid
        assert hub.completions["a5"]["fallback"] == "antigravity"
        assert sessions(hub) == {"bot": "codex-a1"}
    print("PASS disposable page directory, fallback, failure cleanup and reassignment", flush=True)


def fresh(integration, claim, feature):
    settings = {f"a{i}": {"config": FALLBACK, "fresh_session": i == 2} for i in range(1, 4)}
    with integration.fixture(["offer-fallback"] * 3, mode="resume") as hub:
        claim(hub, "codex", settings)
        feature(hub)
        integration.run(hub)
        assert hub.starts == {"a1": "local-a1", "a2": "local-a2", "a3": "codex-a1"}
        assert [hub.completions[f"a{i}"]["text"] for i in range(1, 4)] == [
            "antigravity-a1", "antigravity-a2", "antigravity-a1"]
        side = sessions(hub)["bot#side:gemini-4-neon"]
        assert sessions(hub) == {"bot": "codex-a1", "bot#side:gemini-4-neon": side}
        bound(hub, side, "antigravity-a1")
    print("PASS fresh_session skips primary and fallback history without replacing either", flush=True)


def first_release(integration, claim, feature):
    settings = {f"a{i}": {"fresh_session": i in (1, 3), "bot_session_epoch": 7, "session_fence": 2}
                for i in range(1, 5)}
    with integration.fixture(["first", "ordinary", "another", "original"], mode="resume") as hub:
        claim(hub, "codex", settings)
        feature(hub)
        integration.run(hub)
        for i, origin in enumerate((1, 1, 3, 1), 1):
            row = hub.completions[f"a{i}"]
            assert row["text"] == f"codex-a{origin}", i
            assert row["session"]["kind"] == ("new" if i == origin else "resumed")
            if i == origin:
                assert row["session"]["why"] == "fresh"
        assert sessions(hub) == {"bot": "codex-a1"}
    print("PASS acknowledged first fresh session seeds an empty conversation exactly once", flush=True)


def roots(integration, claim):
    public = {"root_id": "tree", "audience_class": "public"}
    direct = {**public, "audience_class": "private"}
    settings = {}
    for i, conversation in enumerate((public, direct, public, direct, public, direct), 1):
        settings[f"a{i}"] = {"conversation": {**conversation, "id": f"chat-{i}", "parent_message_id": f"p{i}"},
                             "session_epoch": 2 if i >= 5 else 1}
    settings["a3"]["message"] = {"body": "third", "parent_message_id": "override"}
    with integration.fixture(["message"] * 6, mode="resume") as hub:
        claim(hub, "codex", settings)
        integration.run(hub)
        for i, origin in enumerate((1, 2, 1, 2, 5, 6), 1):
            row = hub.completions[f"a{i}"]
            assert row["text"] == f"codex-a{origin}", i
            assert row["parent_message_id"] == ("override" if i == 3 else f"p{i}")
        assert sessions(hub) == {"root:tree:public": "codex-a5", "root:tree:private": "codex-a6"}
    print("PASS per-root session, private audience, epoch and parent targeting", flush=True)


def plans(integration, claim, session):
    settings = {f"a{i}": {"subscriptions": [{"runtime": "claude", "id": plan, "revision": i}]}
                for i, plan in enumerate(("first", "second", "first"), 1)}
    with integration.fixture(["window-claude-4", "window-claude-5", "window-claude-6"], mode="resume") as hub:
        claim(hub, "claude-code", settings)
        integration.run(hub)
        assert hub.starts == {"a1": "local-a1", "a2": session, "a3": session}
        rows = [line.split() for line in (hub.root / "synthetic-process-events").read_text().splitlines()]
        assert [event for pid, event in rows if event in ("spawn", "new", "resume")] == [
            "spawn", "new", "spawn", "resume", "spawn", "resume"]
        assert [hub.completions[f"a{i}"]["outcome"] for i in range(1, 4)] == ["completed"] * 3
    print("PASS Claude plan switch replaces process and resumes the same thread", flush=True)


def exercise(integration, claim, feature, session):
    plans(integration, claim, session)
    previous = integration.FAKE
    integration.FAKE = Path(__file__).with_name("fake-offers")
    try:
        pages(integration, claim)
        fresh(integration, claim, feature)
        first_release(integration, claim, feature)
        roots(integration, claim)
    finally:
        integration.FAKE = previous
