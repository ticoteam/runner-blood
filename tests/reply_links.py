"""Only echoed protocol strings are used. No link is opened or resolved."""
from pathlib import Path
import sys

sys.dont_write_bytecode = True
import integration  # noqa: E402


def exercise(host, cases):
    # The existing synthetic peers return the submitted text. This also
    # checks that the prompt and stream were not rewritten before settlement.
    with integration.fixture([case[0] for case in cases], mode="resume") as hub:
        previous = hub.handle

        def handle(path, data, key):
            if path == "runners/assignments":
                return 200, [dict(bot="fixture", runner_id="test", config=dict(harness=host))]
            status, body = previous(path, data, key)
            if path == "jobs/claim" and body["attempt"]:
                attempt = body["attempt"]
                _, _, probe, _, extra = cases[int(attempt["id"][1:]) - 1]
                attempt.update(config=dict(harness=host), probe=dict(fixture_status=probe), **extra)
            return status, body

        hub.handle = handle
        integration.run(hub)
        assert len(hub.completions) == len(cases)
        for i, (raw, expected, _, billing, _) in enumerate(cases, 1):
            aid = f"a{i}"
            result = hub.completions[aid]
            assert result["outcome"] == "completed" and result["text"] == expected, (host, aid)
            assert result["usage"]["billing"] == billing, (host, aid)
            segment, = result["usage"]["segments"]
            assert segment["billing"] == billing and segment["harness"] == host, (host, aid)
            messages = [row["payload"]["text"] for row in hub.events[aid].values() if row["kind"] == "message"]
            assert raw in messages, (host, aid)


integration.FAKE = Path(__file__).with_name("providers") / "fake-provider"
plan = dict(reply=dict(loggedIn=True, authMethod="claude.ai"))
key = dict(reply=dict(loggedIn=True, authMethod="ANTHROPIC_API_KEY"))
local = "(a file on the runner's Mac)"
exercise("claude-code", [
    ("see [the log](file:///fixture/run.log) and file:///fixture/report.", f"see the log and {local}",
     plan, "subscription", {}),
    ("A [note](file://local/path) [web](https://fixture.invalid/help)", "A note [web](https://fixture.invalid/help)",
     key, "api", {}),
    ("'file://fixture/one' and [file://fixture/two]", f"'{local}' and [{local}]",
     plan, "api", {"billing": "api"}),
    ("No link.", "No link.", key, "subscription", {"billing": "subscription"}),
])
exercise("codex", [
    ("one", "one", dict(ok=True, stdout="Logged in with ChatGPT"), "subscription", {}),
    ("two", "two", dict(ok=True, stdout="Logged in with an API key"), "api", {}),
])
print("PASS local reply links, unchanged messages and synthetic sign-in billing", flush=True)
