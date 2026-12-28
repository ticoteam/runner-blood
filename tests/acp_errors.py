"""Synthetic ACP error settlement against the guarded, loopback-only managed runner."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys

sys.dont_write_bytecode = True
import integration  # noqa: E402

SESSION = "abc10101-0000-4000-8000-000000000001"
QUOTA = "Antigravity usage limit: you have reached your Antigravity quota for this period (QUOTA_EXHAUSTED)"
VERIFY = ("Authentication required: verify the Google account Antigravity signs in with, "
          "then retry this turn (VALIDATION_REQUIRED)")


def verify(case, aid, hub, methods):
    result = hub.completions[aid]
    rows = list(hub.events[aid].values())
    messages = [e["payload"]["text"] for e in rows if e["kind"] == "message"]
    assert result["outcome"] == ("completed" if case in ("fresh", "ask") else "failed"), case
    assert all(part not in json.dumps([rows, result]) for part in
               ["synthetic-private", "never-follow", "accounts.google.com", "fixture.invalid"]), case
    if case not in ("fresh", "ask"):
        assert not messages, case
    assert methods.count("session/prompt") == (0 if case == "refused" else 1), case
    if case in ("overloaded", "fresh", "quota", "refusal", "verify", "ask"):
        charges = [e["payload"] for e in rows if e["kind"] == "tokens"]
        assert [(e["input"], e["output"]) for e in charges] == [(7, 3)], case
        assert (result["tokens_in"], result["tokens_out"]) == (7, 3), case
    text = result["text"]
    if case == "overloaded":
        assert text == "Antigravity stopped this turn: HTTP 503 UNAVAILABLE: The model is overloaded."
    elif case == "fresh":
        assert "session/resume" in methods and "session/new" not in methods
        assert text == "New answer." and messages == [text]
    elif case in ("quota", "refusal"):
        assert text == QUOTA and result.get("limited") is True, case
    elif case == "ask":
        assert "ab " * 162 in text and "[redacted] ok?" in text and len(text) < 700
        assert messages == [text] and "synthetic" not in text
        assert [e["payload"]["text"] for e in rows if e["kind"] == "delta"] == ["\n\n" + text]
    elif case in ("verify", "refused"):
        assert not result.get("limited") and text.startswith("Authentication required:")
        assert result["failure"] == dict(kind="permission_error", code="authentication_failed", retryable=False)
        if case == "verify":
            assert text == VERIFY
    elif case == "ordinary":
        assert text == "Internal error" and not result.get("limited") and "failure" not in result
    elif case == "network":
        assert text == "Antigravity could not reach Google (network error)" and "failure" not in result
    elif case == "link":
        assert text == "Antigravity request failed"
    elif case == "private-quota":
        assert result.get("limited") and text == "Antigravity usage limit: Internal error"
    else:
        raise AssertionError("unexpected case")


def exercise(cases):
    with integration.fixture([], mode="resume") as hub:
        config = hub.root / "runner.json"
        config.write_text(json.dumps({**json.loads(config.read_text()), "synthetic": {"follow": True}}))
        log = hub.root / f"synthetic-acp-{SESSION}.db"
        with closing(sqlite3.connect(log)) as db, db:
            db.execute("PRAGMA journal_mode=DELETE")
            db.execute("PRAGMA application_id=0x46414350")
            db.execute("CREATE TABLE steps(idx INTEGER PRIMARY KEY, step_type INTEGER, step_payload BLOB)")
        previous = hub.handle
        provider = dict(harness="antigravity", fallback={"off": True})

        def handle(path, body, key):
            if path == f"runners/desired?kind={integration.KIND}":
                return 200, {"version": "0.5.4", "features": {"run_failure": True}}
            if path == "runners/assignments":
                return 200, [dict(bot="fixture", runner_id="test", config=provider)]
            result = previous(path, body, key)
            if path == "jobs/claim" and result[1]["attempt"]:
                result[1]["attempt"].update(config=provider, fixture_acp_steps=SESSION)
            return result

        hub.handle = handle
        for i, case in enumerate(cases, 1):
            (hub.root / "synthetic-acp-scenario").write_text(case)
            journal = hub.root / "synthetic-acp-methods"
            journal.write_text("")
            hub.pending.append("hello")
            integration.run(hub)
            verify(case, f"a{i}", hub, journal.read_text().splitlines())


integration.FAKE = Path(__file__).with_name("fake-acp-errors")
exercise(["overloaded", "fresh", "quota", "refusal", "ask", "verify"])
exercise(["ordinary", "link", "network", "private-quota"])
exercise(["refused"])
print("PASS synthetic ACP diagnostics, current-turn log settlement, redaction and cancellation", flush=True)
