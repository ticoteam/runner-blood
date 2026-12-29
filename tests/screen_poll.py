"""Screen metadata on a loopback hub. Never opens a host display."""
import json
from threading import Event
import time

from integration import fixture, run


def await_state(hub, label, predicate, seconds=5):
    path = hub.root / "screen.json"
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if path.exists():
            state = json.loads(path.read_text())
            if predicate(state):
                return state
        time.sleep(0.01)
    raise AssertionError(label)


def managed_screens():
    with fixture(["sqlite-lease"], "stream-events") as hub:
        config = hub.root / "runner.json"
        doc = json.loads(config.read_text())
        doc["synthetic"] = dict(screen_sessions=True, observe_bridge=True)
        config.write_text(json.dumps(doc))
        normal = hub.handle
        offers, lists = [], []
        held, unblock, delta, finished, retired = (Event() for _ in range(5))
        first = dict(session_id="kept-view", bot="bot1", display=":121")
        display = [{"bot": "bot1", "display": ":121"}]

        def stream(_, out):
            def send(*ids, kind="screen_open"):
                out.write(b"".join(
                    f'event: runner\nid: {seq}\ndata: {{"kind":"{kind}"}}\n\n'.encode()
                    for seq in ids))
                out.flush()

            await_state(hub, "initial list or provider launch missing",
                        lambda s: s["listings"] == 1 and (hub.root / "lease-provider-ready").exists())
            out.write(b'event: ready\ndata: {"seq":1}\n\n')
            out.flush()
            await_state(hub, "ready did not wake list", lambda s: s["listings"] == 2)
            send(2)
            active = await_state(hub, "targeted view not opened", lambda s: s["listings"] == 3)
            assert active["opened"] == 2
            assert [(v["session_id"], v["display"], v["attempt"]) for v in active["views"]] == [
                ("kept-view", ":121", "a1"), ("short", ":121", "a1")]
            until = active["views"][0]["until_ms"]
            send(3)
            assert held.wait(3)
            # The outstanding request stays single while multiple hints queue.
            send(*range(4, 20))
            assert delta.wait(2), "listing blocked the provider event"
            assert len(lists) == 4
            unblock.set()
            pruned = await_state(hub, "expiry or coalesced poll missing",
                                 lambda s: s["listings"] == 5 and s["expired"] == 1)
            assert pruned["rejected"] == 1 and pruned["opened"] == 2
            assert len(pruned["views"]) == 1 and pruned["views"][0]["until_ms"] == until
            send(20)
            final = await_state(hub, "stale response did not settle", lambda s: s["listings"] == 6)
            assert final["closed"] == 1 and final["opened"] == 2 and not final["views"]
            assert finished.wait(3)
            # The release itself must schedule a report, even with no hint
            # after the server has accepted the completion.
            assert retired.wait(3), "display release not reported"
            hub.release.wait(15)

        def handle(path, data, key):
            if path == "runners/me/screen/sessions":
                assert not data and not key
                lists.append(path)
                n = len(lists)
                if n <= 2:
                    return 200, {"sessions": []}
                if n == 3:
                    return 200, {"sessions": [
                        first, first, dict(first, session_id="short", expires_in=1.5),
                        dict(first, session_id="control", control=True),
                        dict(first, session_id="stale", expires_in=0),
                        dict(first, session_id="expired", expires_in=-3),
                        dict(first, session_id="bad.id"), dict(first, session_id="../escape"),
                        dict(first, session_id="wrong", display=":122"),
                        dict(first, session_id="malformed", display="display121"),
                        dict(first, session_id="other", bot="bot2"),
                    ]}
                if n == 4:
                    held.set()
                    (hub.root / "lease-writer-locked").touch()
                    assert unblock.wait(2.5)
                    return 200, {"sessions": [first]}
                if n == 5:
                    return 200, {"sessions": [dict(first, session_id=f"extra-{i}") for i in range(65)]}
                assert n == 6
                (hub.root / "lease-delta-received").touch()
                await_state(hub, "display held after provider release", lambda s: s["closed"] == 1, 2.5)
                return 200, {"sessions": [dict(first, session_id="late")]}

            status, answer = normal(path, data, key)
            if path == "runners/heartbeat":
                screen = data["readiness"].get("screen")
                caps = data["capabilities"]
                if not offers:
                    assert screen is None and "screen_v1" not in caps
                    answer["fixture_screen"] = dict(op="screen", verb="configure", enabled=True,
                                                    available=True, displays_supported=True)
                    offers.append(False)
                else:
                    assert screen["available"] and (screen["width"], screen["height"]) == (1440, 900)
                    offers.append("screen_v1" in caps)
                    if len(offers) == 2:
                        assert offers[-1]
                        detail = f"body.capabilities.{caps.index('screen_v1')}: unsupported"
                        return 422, {"error": {"code": "validation", "detail": detail}}
                    assert not offers[-1]
                    if finished.is_set() and "displays" not in screen:
                        retired.set()
                    if "displays" in screen:
                        assert screen["displays"] == display
                        hub.observed_turn = True
            if path == "jobs/claim" and answer.get("attempt"):
                answer["attempt"]["fixture_turn_display"] = True
            if path == "attempts/a1/events" and any(r["kind"] == "delta" for r in data["events"]):
                delta.set()
            if path == "attempts/a1/complete":
                finished.set()
            return status, answer

        hub.observed_turn = False
        hub.stream, hub.handle = stream, handle
        run(hub)
        assert retired.is_set(), "released display remained advertised"
        assert hub.observed_turn, "no heartbeat advertised the held display"
        assert len(lists) == 6, len(lists)
        assert offers[:3] == [False, True, False]
        assert hub.completions["a1"]["outcome"] == "completed"


if __name__ == "__main__":
    managed_screens()
    print("managed_screens passed")
