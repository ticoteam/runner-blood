"""Compare the full legacy prompt with lossless application-context delivery."""
import json
from pathlib import Path
import sys

sys.dont_write_bytecode = True
import integration  # noqa: E402

integration.FAKE = Path(__file__).with_name("fake-context")
strategy = "é" * 2500 + "\n" + "rule " * 1500
question = "Question 0"
title = "Watch the Acme release"


def exchange(agent, supported):
    with integration.fixture([question]) as hub:
        peer = {} if agent is None else {"userAgent": agent}
        (hub.root / "context-peer").write_text(json.dumps(peer))
        original = hub.handle

        def handle(route, data, key):
            status, reply = original(route, data, key)
            if route == "jobs/claim" and reply["attempt"]:
                reply["attempt"].update(config=dict(harness="codex", runtime="codex"),
                                        task=dict(id="item", title=title), learned=dict(strategy=strategy))
            return status, reply

        hub.handle = handle
        integration.run(hub)
        assert hub.completions["a1"]["outcome"] == "completed"
        params = json.loads((hub.root / "context-frame").read_text())
        text = params["input"][0]["text"]
        assert question in text and title in text
        role = "an AI teammate at"
        if not supported:
            assert "additionalContext" not in params and role in text and strategy in text
            return text
        assert role not in text and strategy not in text
        context = params["additionalContext"]
        assert len(context) >= 4
        assert list(context) == [f"tico_instructions_{i + 1:02}" for i in range(len(context))]
        for entry in context.values():
            assert entry["kind"] == "application" and 0 < len(entry["value"].encode()) <= 4000
        joined = "".join(item["value"] for item in context.values())
        assert role in joined and strategy in joined and question not in joined and title not in joined
        return joined + "\n\n" + text


legacy = exchange(None, False)
for version, modern in [("0.170.2", False), ("1.x", False), ("0.171.0", True), ("0.172.0", True), ("1.0.0", True)]:
    assert exchange(f"tico-keeper/{version} (Ubuntu)", modern) == legacy, version
print("Codex context retained the entire prompt across six synthetic version reports")
