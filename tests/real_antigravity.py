"""Registered ACP turns on synthetic plans and Google credentials."""
import json
import sys

sys.dont_write_bytecode = True
import full_providers_login as live  # noqa: E402


def prepare(hub):
    (hub.root / "inspect-agy").touch()
    config = hub.root / ".gemini"
    (config / "antigravity-cli").mkdir(parents=True, exist_ok=True)
    (config / "GEMINI.md").write_text("synthetic rules")
    (config / "antigravity-cli/settings.json").write_text("{}")


def grant(hub, name, keys, plan=None):
    row = live.attempt(name, "antigravity")
    credentials = [dict(id=i, name=key, env=key, value="synthetic-grant-for-" + key)
                   for i, key in enumerate(keys, start=1)]
    if plan:
        row["subscriptions"] = [{k: v for k, v in plan.items() if k != "value"}]
    hub.grants[row["token"]] = dict(credentials=credentials, subscriptions=[plan] if plan else [])
    hub.turns.append(row)
    return row


def selected(hub):
    return [json.loads(line) for line in (hub.root / "agy-auth").read_text().splitlines()]


def subscription(label, revision=1, unified=False):
    value = dict(token=dict(access_token=f"synthetic-{label}-login-{revision}"), unified=unified, label=label)
    return dict(id=label, runtime="antigravity", billing="subscription", kind="antigravity_login",
                revision=revision, file="antigravity-cli/antigravity-oauth-token", value=json.dumps(value))


def switch():
    with live.fixture() as hub:
        prepare(hub)
        plans = [subscription("first"), subscription("second", unified=True), subscription("second", 2)]
        for i, plan in enumerate(plans):
            grant(hub, f"t{i}", ["GOOGLE_API_KEY", "GEMINI_API_KEY", "AGY_ADC_AUTH"], plan)
        log = live.runs(hub, lambda: len(hub.completions) == 3)
        assert all(v["outcome"] == "completed" for v in hub.completions.values()), (hub.completions, log[-2000:])
        rows = selected(hub)
        assert [(r["auth"], r["plan"]) for r in rows] == [
            ("oauth-personal", "first"), ("oauth-personal", "second"), ("oauth-personal", "second")], rows
        assert len({r["home"] for r in rows}) == 3
        for command in live.journal_rows(hub, "agy"):
            env = command["env"]
            assert not {"GOOGLE_API_KEY", "GEMINI_API_KEY", "AGY_ADC_AUTH"} & env.keys()
            assert env["AGY_CLI_FORCE_FILE_TOKEN_STORAGE"] == "1"
        memory = [json.loads(line) for line in (hub.root / "memory").read_text().splitlines()]
        assert [(r["resumes"], r["found"]) for r in memory] == [(False, False), (True, True), (True, True)], memory
        assert not list((hub.state / "real-turns").glob("agy-*"))
        live.absent(hub, log, "synthetic-first-login", "synthetic-second-login")
        print("PASS Antigravity plan rotation and switch preserve chat and retire private logins", flush=True)


def methods():
    with live.fixture() as hub:
        prepare(hub)
        grant(hub, "google", [])
        grant(hub, "gemini", ["GEMINI_API_KEY", "GOOGLE_API_KEY"])
        grant(hub, "platform", ["GOOGLE_APPLICATION_CREDENTIALS"])
        grant(hub, "unsupported", ["GOOGLE_API_KEY"])
        grant(hub, "browser", [])
        grant(hub, "missing", [], subscription("never"))
        hub.grants["missing-attempt-token"]["subscriptions"] = []
        grant(hub, "different", [], subscription("other"))["subscriptions"][0]["id"] = "expected"
        log = live.runs(hub, lambda: len(hub.completions) == 7)
        rows = selected(hub)
        assert [r["auth"] for r in rows] == [
            "oauth-personal", "gemini-api-key", "agent-platform", "agent-platform", "oauth-personal"], rows
        for name, result in hub.completions.items():
            expected = "failed" if name in {"browser", "missing", "different"} else "completed"
            assert result["outcome"] == expected, (name, result, log[-2000:])
        assert "private-link" not in log + json.dumps([hub.events, hub.completions])
        print("PASS Antigravity names the granted method and refuses missing or wrong plans", flush=True)


if __name__ == "__main__":
    switch()
    methods()
