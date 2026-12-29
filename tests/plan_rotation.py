"""Synthetic integer-only plan send-back from a real child and transport."""
import json
import sqlite3
from contextlib import closing
from pathlib import Path
import sys

sys.dont_write_bytecode = True
from integration import fixture, run  # noqa: E402


def scenario(status, response, expected, *, attempt_only=False, invalid=False):
    with fixture(["one", "two"], mode="resume") as hub:
        config = hub.root / "runner.json"
        config.write_text(json.dumps(dict(json.loads(config.read_text()),
                               synthetic={"account_offers": {"turn_homes": True}})))
        peer = hub.root / "fake-provider"
        source = Path(__file__).with_name("providers").joinpath("fake-offers").read_text()
        marker = '        inspect_prompt(text)'
        assert source.count(marker) == 1
        peer.write_text(source.replace(marker, marker + """
        folder = Path(os.environ['TICO_FIXTURE_HOME'])
        assert folder.parent == Path.cwd() / "subscription-fixture"
        path = folder / "revision.json"
        revision = int(path.read_text())
        with open("observed", "a") as log:
            print(revision, file=log)
        if aid == "a1":
            if Path("malformed").exists():
                path.write_text("not-numeric")
            else:
                path.write_text("9")
"""))
        if invalid:
            (hub.root / "malformed").touch()
        original = hub.handle
        posts = []
        order = []

        def handle(route, data, key):
            if route == "runner-model-subscription-refresh":
                assert key == "subscription:a1:fixtureplan"
                assert data == dict(subscription="fixtureplan", attempt="a1", revision=2, value="fixture-9")
                posts.append(key)
                order.append("refresh")
                return status, response
            if route.endswith("/complete"):
                assert "fixture-9" not in json.dumps(data)
                order.append("complete")
            status_code, body = original(route, data, key)
            if route == "jobs/claim" and body["attempt"]:
                turn = body["attempt"]
                rev = response.get("revision", 2) if turn["id"] == "a2" else 2
                plan = dict(runtime="codex", kind="codex_login", revision=rev,
                            source="attempt" if attempt_only else "agent", id="fixtureplan")
                turn.update(config=dict(harness="codex", runtime="codex"), fresh_session=True,
                            subscriptions=[plan])
            return status_code, body

        hub.handle = handle
        run(hub)
        assert len(hub.completions) == 2 and all(r["outcome"] == "completed" for r in hub.completions.values())
        assert len(posts) == (0 if invalid else 1)
        assert order == ([] if invalid else ["refresh"]) + ["complete", "complete"]
        assert (hub.root / "observed").read_text().splitlines() == ["2", str(expected)]
        left = list((hub.root / "subscription-fixture").glob("turn-*"))
        if invalid:
            assert len(left) == 1 and (left[0] / "revision.json").read_text() == "not-numeric"
        else:
            assert not left


scenario(200, dict(stored=True, revision=5), 9)
scenario(200, dict(stored=False), 2)
scenario(503, {}, 9)
scenario(200, dict(stored=True), 9)
scenario(503, {}, 2, attempt_only=True)
scenario(200, {}, 2, invalid=True)
print("PASS changed plan report, retained revision, refusal, unavailable hub, attempt and malformed isolation")


def shell_case():
    with fixture(["pi", "wrong", "pi", "absent"], mode="resume") as hub:
        config = hub.root / "runner.json"
        config.write_text(json.dumps(dict(json.loads(config.read_text()),
                               synthetic={"account_offers": {"turn_homes": True}})))
        peer = hub.root / "fake-provider"
        peer.write_text(peer.read_text().replace('assert sys.argv[1] == "pi"', '''
from pathlib import Path
assert sys.argv[1] == "pi"
slot = Path(os.environ["TICO_FIXTURE_HOME"])
shell = Path(os.environ["TICO_FIXTURE_SHELL_HOME"])
assert slot != shell and shell.parent == slot.parent == Path.cwd() / "subscription-fixture"
assert (slot / "revision.json").read_text() == "3"
assert (shell / "revision.json").read_text() == "4"
assert slot.stat().st_mode & 0o077 == shell.stat().st_mode & 0o077 == 0
assert "CODEX_HOME" not in os.environ
with open("slots", "a") as out:
    print(slot.name, shell.name, file=out)
'''))
        original = hub.handle

        def handle(route, data, key):
            if route == "runners/heartbeat":
                assert {"model_subscription_activation_v1", "attempt_credentials_v1",
                        "model_subscriptions_v1"} <= set(data["capabilities"])
            status, body = original(route, data, key)
            if route == "jobs/claim" and body["attempt"]:
                claim = body["attempt"]
                pi = dict(id="pi-one", runtime="pi", revision=3, kind="login")
                shell = dict(id="separate", runtime="codex", revision=4, kind="codex_login")
                cred = dict(pi, shell=dict(shell, revision=5 if claim["id"] == "a2" else 4))
                claim.update(config=dict(harness="pi", runtime="pi"), attempt_credential_required=True,
                             attempt_credential=cred if claim["id"] != "a4" else {},
                             subscriptions=[dict(pi, source="agent"), dict(shell, source="agent")])
            return status, body

        hub.handle = handle
        run(hub)
        assert [hub.completions[f"a{i}"]["outcome"] for i in range(1, 5)] == [
            "completed", "failed", "completed", "failed"]
        assert len(set((hub.root / "slots").read_text().split())) == 4
        assert not list((hub.root / "subscription-fixture").iterdir())
        with closing(sqlite3.connect(hub.root / "runner.sqlite")) as db:
            rows = db.execute("select payload from attempts").fetchall()
            assert len(rows) == 4 and all("attempt_credential" not in json.loads(row[0]) for row in rows)
        print("PASS independent attempt and shell revisions, refusal, cleanup and durable omission")


shell_case()


def rejected_metadata():
    plan = dict(id="plan", runtime="codex", revision=2, kind="codex_login", source="agent")
    sentinel = "discard-synthetic-field"
    cases = [dict(subscriptions=[dict(plan, **{field: sentinel})]) for field in ("value", "token", "data", "file")]
    cases += [
        dict(subscriptions=[plan, dict(runtime="pi", id="other", revision=3, extra={"data": sentinel})]),
        dict(subscriptions=[plan], attempt_credential_required=True, attempt_credential=dict(plan, data=sentinel)),
        dict(subscriptions=[plan], attempt_credential=dict(shell=dict(plan, data=sentinel))),
        dict(subscriptions={"unsupported": sentinel}),
    ]
    with fixture(["invalid"] * len(cases), mode="resume") as hub:
        cfg = hub.root / "runner.json"
        cfg.write_text(json.dumps(dict(json.loads(cfg.read_text()), synthetic=dict(account_offers=dict(turn_homes=True)))))
        (hub.root / "fake-provider").write_text(
            "#!/usr/bin/python3\nfrom pathlib import Path\nPath('unexpected-child').touch()\n")
        normal = hub.handle

        def handle(route, data, key):
            assert sentinel not in json.dumps(data)
            assert route != "runner-model-subscription-refresh"
            status, body = normal(route, data, key)
            if route == "jobs/claim" and body["attempt"]:
                claim = body["attempt"]
                claim.update(cases[int(claim["id"][1:]) - 1], token=sentinel,
                             config=dict(harness="codex", runtime="codex", unused=sentinel))
            return status, body

        hub.handle = handle
        run(hub)
        assert not (hub.root / "unexpected-child").exists()
        assert len(hub.completions) == len(cases) and all(
            row["outcome"] == "failed" for row in hub.completions.values())
        with closing(sqlite3.connect(hub.root / "runner.sqlite")) as db:
            receipts = db.execute("SELECT id,payload FROM attempts").fetchall()
            assert len(receipts) == len(cases)
            for aid, encoded in receipts:
                receipt = json.loads(encoded)
                assert receipt["id"] == aid and receipt["bot"]
                assert not {"token", "subscriptions", "attempt_credential", "config"} & receipt.keys()
            assert sentinel not in "\n".join(db.iterdump())
        assert not list((hub.root / "subscription-fixture").glob("*"))


PAIR = r'''
folder = Path(os.environ["TICO_FIXTURE_HOME"])
base = Path.cwd() / "subscription-fixture"
assert folder.parent == base and not folder.is_symlink()
assert folder.stat().st_mode & 0o077 == 0
kind = Path("pair-kind").read_text()
shell = os.environ.get("TICO_FIXTURE_SHELL_HOME")
first = not Path("prior-payer").exists()
if provider == "codex":
    assert not shell
    codex = folder
elif kind == "paired":
    codex = Path(shell)
    assert codex != folder and codex.parent == base
else:
    assert not shell
    codex = None
if provider != "codex":
    assert (folder / "revision.json").read_text() == "4"
if first:
    Path("prior-payer").write_text(folder.name)
    assert codex and (codex / "revision.json").read_text() == "2"
    Path("prior-codex").write_text(codex.name)
    if kind == "paired":
        (codex / "revision.json").write_text("6")
else:
    old = base / Path("prior-payer").read_text()
    if not codex or provider == "codex":
        assert not old.exists()
    if codex:
        assert codex.name == Path("prior-codex").read_text()
        assert (codex / "revision.json").read_text() == "6"
        (codex / "revision.json").write_text("9")
with open("paired-launches", "a") as observed:
    print(provider, file=observed)
if provider == "pi":
    for raw in sys.stdin:
        row = json.loads(raw)
        assert row["type"] == "prompt"
        print(json.dumps(dict(type="response", command="prompt", id=row["id"], success=True)))
        print(json.dumps(dict(type="message_end", message=dict(role="assistant", content=[], stopReason="error",
                                                              errorMessage="429 Rate limit exceeded"))))
        print('{"type":"agent_settled"}', flush=True)
    sys.exit(0)
'''


def paired(primary, kind):
    target = "antigravity" if primary == "codex" else "codex"
    model = "gemini-4-neon" if target == "antigravity" else "substitute"
    word = "offer-fallback" if primary == "codex" else "limited-primary"
    with fixture([word], mode="resume") as hub:
        cfg = hub.root / "runner.json"
        cfg.write_text(json.dumps(dict(json.loads(cfg.read_text()), synthetic=dict(account_offers=dict(turn_homes=True)))))
        peer = Path(__file__).with_name("providers").joinpath("fake-offers").read_text()
        marker = 'assert provider in {"codex", "antigravity"}'
        assert peer.count(marker) == 1
        (hub.root / "fake-provider").write_text(peer.replace(marker, PAIR))
        (hub.root / "pair-kind").write_text(kind)
        codex = dict(runtime="codex", kind="codex_login", billing="subscription", revision=2, id="paired")
        if kind == "api":
            codex.update(kind="openai_key", billing="api")
        elif kind == "external":
            codex.update(auth_mode="chatgptAuthTokens")
        other = dict(runtime="antigravity" if primary == "codex" else "pi", id="other", revision=4)
        normal = hub.handle
        reports = []

        def handle(route, data, key):
            if route == "runner-model-subscription-refresh":
                assert key == "subscription:a1:paired"
                assert data == dict(attempt="a1", subscription="paired", revision=2, value="fixture-9")
                reports.append(data)
                return 200, {"stored": True, "revision": 10}
            status, body = normal(route, data, key)
            if route == "jobs/claim" and body["attempt"]:
                config = dict(runtime=primary, harness=primary, model="synthetic-primary",
                              fallback=dict(harness=target, model=model))
                body["attempt"].update(config=config, fresh_session=True, subscriptions=[codex, other])
            return status, body

        hub.handle = handle
        run(hub)
        assert (hub.root / "paired-launches").read_text().splitlines() == [primary, target]
        assert hub.completions["a1"]["outcome"] == "completed" and hub.completions["a1"]["fallback"] == target
        assert len(reports) == (1 if kind == "paired" else 0)
        assert not list((hub.root / "subscription-fixture").glob("turn-*"))
        assert not list((hub.root / "subscription-fixture").glob("shell-*"))


rejected_metadata()
paired("pi", "paired")
paired("codex", "paired")
paired("codex", "api")
paired("codex", "external")
print("PASS durable claim projection and isolated two-way Codex shell fallback")
