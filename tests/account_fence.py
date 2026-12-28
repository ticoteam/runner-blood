"""Synthetic payer matching and delayed subscription activation from managed claims."""
import json
from pathlib import Path

import integration


def exercise(cases, reply=None, *, homes=False):
    # Each case owns one attempt. No provider sees a credential or reads a real home.
    prompts = [word for word, changes in cases]
    with integration.fixture(prompts, mode="resume") as hub:
        if homes:
            config = hub.root / "runner.json"
            settings = json.loads(config.read_text())
            settings["synthetic"] = {"account_offers": {"turn_homes": True}}
            config.write_text(json.dumps(settings))
            (hub.root / "check-turn-homes").touch()
        original = hub.handle
        sequence = []

        def handle(path, data, key):
            if path == "runners/assignments":
                return 200, [dict(bot="fixture", runner_id="test", config=dict(harness="codex"))]
            if path.startswith("credential-runtime"):
                assert not key and not data and path == "credential-runtime?subscription_runtime=antigravity"
                sequence.append("activate")
                assert reply is not None
                return reply
            if path.endswith("/skills") or path.endswith("/started") or path.endswith("/complete"):
                sequence.append(path.removeprefix("attempts/"))
            status, body = original(path, data, key)
            if path == "jobs/claim" and body["attempt"]:
                attempt = body["attempt"]
                index = int(attempt["id"][1:]) - 1
                attempt.update(config=dict(harness="codex", runtime="codex"), fresh_session=True)
                attempt.update(cases[index][1])
            return status, body

        hub.handle = handle
        integration.run(hub)
        assert len(hub.completions) == len(cases)
        if homes:
            parent = hub.root / "subscription-fixture"
            assert not list(parent.glob("turn-*"))
            observations = hub.root / "home-launches"
            seen = observations.read_text().splitlines() if observations.exists() else []
            sequence += ["observed-" + row for row in seen]
        return sequence, [hub.completions[f"a{i+1}"] for i in range(len(cases))]


def payer():
    credential = dict(runtime="codex", id="one", kind="login", revision=2)
    plan = dict(credential, source="agent")
    base = dict(subscriptions=[plan], attempt_credential_required=True)
    mismatches = [dict(base, attempt_credential=dict(credential, **mismatch)) for mismatch in (
        {"id": "other"}, {"runtime": "claude"}, {"kind": "other"}, {"revision": 3},
        {"shell": dict(credential, revision=1)})]
    valid = dict(base, attempt_credential=credential)
    denied = [base, *mismatches, dict(valid, subscriptions=[dict(plan, source="computer")]),
              dict(valid, subscriptions=[dict(plan, id="first"), plan])]
    calls, rows = exercise([("ordinary", item) for item in [*denied, valid]])
    assert all(row["outcome"] == "failed" and row["text"] == "The attempt’s provider credential is unavailable"
               for row in rows[:-1])
    assert rows[-1]["outcome"] == "completed" and rows[-1]["text"] == f"codex-a{len(rows)}"
    assert [item for item in calls if item.endswith("/skills")] == [f"a{len(rows)}/skills"]


def routed():
    nested = dict(runtime="codex", id="one", delivery="model_exit", exit_generation=5)
    held = dict(harness="codex", primary_held="held",
                fallback=dict(harness="antigravity", model="gemini-4-neon"))
    cases = [dict(model_exit={"runtime": "codex"}), dict(subscriptions=[nested], config=held),
             dict(subscriptions=[dict(nested, runtime="claude")], config={"harness": "claude-code"})]
    calls, rows = exercise([("ordinary", item) for item in cases])
    assert all(row["outcome"] == "failed" and row["text"] == "Model exit is unavailable" for row in rows)
    assert not any(item.endswith("/skills") or item == "activate" for item in calls)


def activation():
    plan = dict(id="next", runtime="antigravity")
    fallback = dict(harness="antigravity", model="gemini-4-neon")
    settings = dict(config=dict(harness="codex", fallback=fallback),
                    subscriptions=[dict(plan, activate=True)])
    calls, rows = exercise([("ordinary", settings)])
    assert rows[0]["outcome"] == "completed" and "activate" not in calls
    actual = dict(plan, revision=2)
    for response, success in (
        ((200, dict(subscriptions=[actual])), False),
        ((200, dict(subscription_activated=True, subscriptions=[dict(actual, id="wrong")])), False),
        ((200, dict(subscription_activated=True, subscriptions=[dict(actual, runtime="codex")])), False),
        ((200, dict(subscription_activated=True, subscriptions=[dict(actual, delivery="model_exit")])), False),
        ((200, dict(subscription_activated=True, subscriptions=[dict(actual, token="discard")])), False),
        ((200, dict(subscription_activated=True, subscriptions=[dict(actual, data={"bad": True})])), False),
        ((409, {}), False),
        ((200, dict(subscription_activated=True, subscriptions=[dict(actual, id="skip"), actual])), True),
    ):
        calls, rows = exercise([("offer-fallback", settings)], response)
        assert calls.count("activate") == 1 and calls.index("a1/started") < calls.index("activate") < calls.index("a1/complete")
        if success:
            assert rows[0]["outcome"] == "completed" and rows[0]["text"] == "antigravity-a1"
        else:
            assert rows[0]["outcome"] == "failed"
            assert rows[0]["text"] == "Automatic fallback subscription could not be activated"


def materialized():
    one = dict(runtime="codex", id="one", kind="login", revision=2)
    plan = dict(one, source="agent")
    case = dict(subscriptions=[plan], attempt_credential_required=True, attempt_credential=one)
    bad = [dict(subscriptions=[dict(plan, revision=0)]), dict(subscriptions=[plan, plan]),
           dict(subscriptions=[dict(plan, id="../bad")]), dict(subscriptions=[dict(plan, value="fixture")])]
    calls, rows = exercise([("ordinary", req) for req in [*bad, case]], homes=True)
    assert all(r["outcome"] == "failed" for r in rows[:-1]) and rows[-1]["outcome"] == "completed"
    assert [c for c in calls if c.startswith("observed-")] == ["observed-codex-2"]
    target = dict(runtime="antigravity", id="next")
    settings = dict(config=dict(harness="codex", fallback=dict(harness="antigravity", model="gemini-4-neon")),
                    subscriptions=[plan, dict(target, activate=True)])
    activated = dict(subscription_activated=True, subscriptions=[dict(target, revision=4)])
    calls, rows = exercise([("offer-fallback", settings)], (200, activated), homes=True)
    assert calls.count("activate") == 1 and rows[0]["outcome"] == "completed"
    assert [c for c in calls if c.startswith("observed-")] == ["observed-codex-2", "observed-antigravity-4"]
    print("PASS isolated plan revisions and cleanup after actual fallback")


if __name__ == "__main__":
    integration.FAKE = Path(__file__).with_name("providers") / "fake-offers"
    materialized()
    payer()
    routed()
    activation()
    print("managed payer, model exit refusal and delayed subscription checks passed")
