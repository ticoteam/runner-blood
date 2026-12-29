"""Managed provider session keys across synthetic plan, profile and epoch changes."""
from pathlib import Path
import sqlite3

from continuation import bound


def saved(hub):
    with sqlite3.connect(hub.root / "runner.sqlite") as db:
        return {(key, host): thread for key, host, thread in db.execute(
            "SELECT conversation,runtime,thread FROM sessions WHERE bot='fixture'")}


def run_series(integration, hub, claim, host, cases, origins, text="message", split=0):
    claim(hub, host, {f"a{i}": case for i, case in enumerate(cases, 1)})
    hub.pending.extend([text] * (split or len(cases)))
    integration.run(hub)
    if split:
        hub.pending.extend([text] * (len(cases) - split))
        integration.run(hub)
    for i, origin in enumerate(origins, 1):
        row = hub.completions[f"a{i}"]
        assert row["outcome"] == "completed" and row["text"] == origin, (host, i)


def codex(integration, claim, feature):
    a = dict(runtime="codex", id="a", revision=1)
    b = dict(a, id="b")
    work = dict(name="team", binding="first")
    cases = [
        {}, dict(subscriptions=[a]), dict(subscriptions=[b]),
        dict(subscriptions=[dict(a, revision=2)]), {},
        dict(subscriptions=[a], profile=work),
        dict(subscriptions=[a], profile=dict(work, binding="second")),
        dict(subscriptions=[a], profile=work),
        dict(subscriptions=[a], fresh_session=True),
        dict(subscriptions=[a]), dict(subscriptions=[a], session_fence=1),
        dict(subscriptions=[a], session_fence=1), dict(subscriptions=[b]),
    ]
    with integration.fixture(mode="resume") as hub:
        feature(hub)
        origins = (1, 2, 3, 2, 1, 6, 7, 6, 9, 2, 11, 11, 3)
        run_series(integration, hub, claim, "codex", cases, [f"codex-a{i}" for i in origins], split=3)
        assert saved(hub) == {
            ("bot", "codex"): "codex-a1",
            ("bot:subscription:a", "codex"): "codex-a11",
            ("bot:subscription:b", "codex"): "codex-a3",
            ("bot:profile:team:first:subscription:a", "codex"): "codex-a6",
            ("bot:profile:team:second:subscription:a", "codex"): "codex-a7",
        }


def legacy(integration, claim):
    a = dict(runtime="antigravity", id="a")
    b = dict(a, id="b")
    with integration.fixture(mode="resume") as hub:
        integration.run(hub)
        with sqlite3.connect(hub.root / "runner.sqlite") as db:
            entries = [("bot:subscription:a", "before"), ("bot:subscription:b", "stale"),
                       ("bot:profile:team:v1:subscription:a", "fenced"),
                       ("bot:profile:team:v2:subscription:b", "another-plan")]
            # Each saved thread is the runner's own. The peer's conversation is only in its mapping.
            local = {remote: f"10ca1000-0000-4000-8000-{n:012d}" for n, (_, remote) in enumerate(entries, 1)}
            db.executemany("INSERT INTO sessions VALUES ('fixture',?,'antigravity',?)",
                           [(key, local[remote]) for key, remote in entries])
            db.executemany("INSERT INTO session_repo_rules VALUES (?,?)",
                           [("acp-conversation:" + thread, remote) for remote, thread in local.items()])
            db.executemany("INSERT INTO session_epochs VALUES ('fixture','',?,7)", [(k,) for k, _ in entries])
        cases = [
            dict(subscriptions=[a], bot_session_epoch=7),
            dict(subscriptions=[b], bot_session_epoch=7),
            dict(subscriptions=[b], bot_session_epoch=8),
            dict(subscriptions=[a], profile=dict(name="team", binding="v1"), session_fence=1, bot_session_epoch=7),
            dict(subscriptions=[a], profile=dict(name="team", binding="v2"), bot_session_epoch=7),
            {}, dict(subscriptions=[a], bot_session_epoch=8),
        ]
        origins = ["before", "before", "antigravity-a3", "antigravity-a4",
                   "antigravity-a5", "antigravity-a6", "antigravity-a3"]
        run_series(integration, hub, claim, "antigravity", cases, origins, split=1)
        keys = saved(hub)
        assert ("bot:subscription:a", "antigravity") not in keys
        assert ("bot:subscription:b", "antigravity") not in keys
        starts = hub.starts
        assert starts["a1"] == starts["a2"] == local["before"] and starts["a3"] == starts["a7"]
        fresh = {starts[f"a{i}"] for i in range(3, 7)}
        assert len(fresh) == 4 and not fresh & set(local.values())
        assert keys["bot:subscriptions", "antigravity"] == starts["a3"]
        bound(hub, starts["a3"], "antigravity-a3")
        for i in (4, 5, 6):
            bound(hub, starts[f"a{i}"], f"antigravity-a{i}")
        assert keys["bot:profile:team:v2:subscription:b", "antigravity"] == local["another-plan"]
        bound(hub, local["another-plan"], "another-plan")


def legacy_claude(integration, claim, session):
    with integration.fixture(mode="resume") as hub:
        integration.run(hub)
        with sqlite3.connect(hub.root / "runner.sqlite") as db:
            db.execute("INSERT INTO sessions VALUES ('fixture','bot:subscription:old','claude',?)", (session,))
        claim(hub, "claude-code", {"a1": {"subscriptions": [{"runtime": "claude", "id": "old"}]}})
        hub.pending.append("window-claude-4")
        integration.run(hub)
        assert hub.starts == {"a1": session} and hub.completions["a1"]["outcome"] == "completed"
        assert saved(hub) == {("bot:subscriptions", "claude-code"): session}
        assert [r.split()[1] for r in (hub.root / "synthetic-process-events").read_text().splitlines()] == [
            "spawn", "resume", "window-claude-4"]


def fallbacks(integration, claim):
    config = dict(harness="codex", fallback=dict(harness="antigravity", model="gemini-4-neon"))
    company = dict(runtime="antigravity", id="shared")
    cases = [
        dict(config=config), dict(config=config, subscriptions=[company]),
        dict(config=dict(config, primary_held="held"), subscriptions=[company]),
        dict(config=config, subscriptions=[company, dict(runtime="codex", id="individual")]),
        dict(config=config),
    ]
    with integration.fixture(mode="resume") as hub:
        origins = [f"antigravity-a{i}" for i in (1, 2, 2, 4, 1)]
        run_series(integration, hub, claim, "codex", cases, origins, text="offer-fallback")
        assert hub.completions["a3"]["primary_held"]
        keys = saved(hub)
        sides = [("bot#side:gemini-4-neon", 1), ("bot#side:gemini-4-neon:subscriptions", 2),
                 ("bot:subscription:individual#side:gemini-4-neon:subscriptions", 4)]
        for key, origin in sides:
            bound(hub, keys[key, "antigravity"], f"antigravity-a{origin}")
        assert len({keys[key, "antigravity"] for key, _ in sides}) == 3


def roots(integration, claim):
    with integration.fixture(mode="resume") as hub:
        integration.run(hub)
        with sqlite3.connect(hub.root / "runner.sqlite") as db:
            db.executemany("INSERT INTO sessions VALUES ('fixture',?,'codex',?)",
                           [("conversation:one", "native"), ("conversation:two", "fenced")])
        cases = [dict(conversation=dict(root_id="one"), subscriptions=[dict(runtime="codex", id="a")]),
                 dict(conversation=dict(root_id="one")), dict(conversation=dict(root_id="two"), session_fence=2)]
        run_series(integration, hub, claim, "codex", cases, ["codex-a1", "native", "codex-a3"])
        assert saved(hub)["root:one:public", "codex"] == "native"


def exercise(integration, claim, feature, session):
    legacy_claude(integration, claim, session)
    old = integration.FAKE
    integration.FAKE = Path(__file__).with_name("fake-offers")
    try:
        codex(integration, claim, feature)
        legacy(integration, claim)
        fallbacks(integration, claim)
        roots(integration, claim)
    finally:
        integration.FAKE = old
    print("PASS primary and side plan scopes, profile binding, legacy adoption, fence and epoch", flush=True)
