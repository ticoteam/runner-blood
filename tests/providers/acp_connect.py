"""Exercise Connect through the managed login poll and guarded process host."""
import json
from pathlib import Path
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import integration


def stages(hub):
    journal = hub.root / "synthetic-connect-stages"
    return journal.read_text().splitlines() if journal.exists() else []


def exercise(mode):
    with integration.fixture() as hub:
        (hub.root / "synthetic-connect-mode").write_text(mode)
        fixture = dict(accepted=True)
        if mode != "disabled":
            fixture.update(acp_check=True, acp_timeout_ms=1000 if mode == "timeout" else 10000)
        cfg = hub.root / "runner.json"
        config = json.loads(cfg.read_text())
        config.update(computer_logins_v1=True, synthetic={
            "installed": {"antigravity": True},
            "accounts": {"operations": []},
            "account_offers": {"logins": {"probe": fixture}},
        })
        cfg.write_text(json.dumps(config))
        normal = hub.handle
        states, saves = [], []
        expected = ["launch", "initialize", "authenticate", "session/new"]
        accepted = mode in ("grouped", "direct", "legacy")
        # An offer cannot turn on the locally disabled probe.
        offer = dict(id="probe", runtime="agy" if mode == "legacy" else "antigravity",
                     kind="connect", subscription_kind="antigravity_login", acp_check=True)

        def handle(path, data, key):
            assert "fixture-private" not in json.dumps(data)
            if path == "runners/heartbeat":
                assert ("antigravity_acp_v1" in data["capabilities"]) == (mode != "disabled")
                assert "antigravity_plan_v1" not in data["capabilities"]
            if path == "runners/assignments":
                return 200, [dict(bot="fixture", runner_id="test", computer_logins_v1=True,
                                  config=dict(runtime="antigravity", harness="antigravity"))]
            if path == "runner-logins":
                assert not data and not key
                withdrawn = mode == "withdraw" and stages(hub) == expected
                offered = not withdrawn and (not states or states[-1] == "starting")
                return 200, {"logins": [offer] if offered else []}
            if path == "runner-logins/probe/report":
                assert key and data["message"] == data["code"] == data["url"] == ""
                assert data["lines"] == []
                if not states:
                    assert not stages(hub)
                states.append(data["state"])
                return 200, {"state": data["state"]}
            if path == "runner-logins/probe/subscription":
                assert accepted and states == ["starting"] and stages(hub) == expected
                assert not list(hub.root.glob(".page-*"))
                assert key == "connect:probe" and data == {"value": "fixture"}
                saves.append((key, data))
                if mode == "grouped" and len(saves) == 1:
                    return 503, {}
                return 200, {"state": "done"}
            return normal(path, data, key)

        hub.handle = handle
        integration.run(hub)
        count = {"disabled": 0, "exit": 2, "oversize": 2, "refused": 3}.get(mode, 4)
        assert stages(hub) == expected[:count], (mode, len(stages(hub)))
        assert not list(hub.root.glob(".page-*")), mode
        if mode == "withdraw":
            assert states == ["starting"] and not saves
        elif accepted:
            assert states == ["starting", "done"], mode
            assert len(saves) == (2 if mode == "grouped" else 1)
        else:
            assert states == ["starting", "failed"] and not saves, mode


if __name__ == "__main__":
    integration.FAKE = Path(__file__).with_name("fake-acp-connect")
    for case in ("direct", "grouped", "legacy", "disabled", "empty", "refused",
                 "exit", "oversize", "timeout", "withdraw"):
        exercise(case)
    print("managed ACP Connect checks passed")
