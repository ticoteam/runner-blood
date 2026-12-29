"""A held checkout, competing claims, and maintenance during a subtask turn."""

import sys
import threading

sys.dont_write_bytecode = True
from integration import fixture, run  # noqa: E402
from worktrees import NAME, invoke  # noqa: E402


def queue(*, same_lane=False):
    with fixture(["hold-primary", "routine", "person"]) as hub:
        normal = hub.handle
        provider = hub.root / "fake-provider"
        source = provider.read_text()
        assert source.count('if text == "wait":') == 1
        provider.write_text(source.replace('if text == "wait":', '''
    if "hold-primary" in text:
        open("holder", "x").close()
        wait_for_marker("release")
    if text == "wait":'''))
        # A single physical session checkout and three spare places make
        # the checkout the only reason the two subsequent leases must wait.
        folder = hub.root / "tasks/assistant/fixture__project"
        release = folder / "release"
        lanes = ["main", "routine:nightly", "routine:nightly" if same_lane else "chat:person"]
        claims, grants, polls = [], [], []
        keys = set()
        expected = ["a1", "a2", "a3"] if same_lane else ["a1", "a3", "a2"]

        def handle(route, data, key):
            if route.endswith("/start-place"):
                assert data == {} and key and key not in keys
                keys.add(key)
                grants.append(route.split("/")[1])
                if len(grants) > 1:
                    assert release.exists() and expected[len(grants) - 2] in hub.completions
                return 200, {"reserved": True}
            status, answer = normal(route, data, key)
            if route == "runners/assignments":
                answer[0]["fixture_repository"] = NAME
            elif route == "runners/heartbeat":
                answer.update(turns_at_once=4, start_places=True)
            elif route == "jobs/claim":
                claims.append(data["busy_lanes"])
                attempt = answer["attempt"]
                if attempt:
                    attempt.update(bot="bot:fixture" if hub.claims == 3 else "fixture",
                                   lane=lanes[hub.claims - 1], task_id="assistant",
                                   fixture_repository=NAME, start_reservation_seconds=180)
                    attempt["config"]["stateless"] = True
                    if hub.claims == 3:
                        attempt["message"]["from_actor"] = "human:test"
            elif route == "attempts/a1/inputs" and hub.claims == 3 and not release.exists():
                if (folder / "holder").is_file():
                    assert list(hub.starts) == grants == ["a1"] and not hub.completions
                    polls.append(True)
                    if len(polls) == 2:
                        release.touch()
            return status, answer

        hub.handle = handle
        run(hub)
        assert len(polls) == 2 and release.is_file()
        assert claims[:3] == [[], ["fixture|main"], ["fixture|main", "fixture|routine:nightly"]]
        assert list(hub.starts) == grants == list(hub.completions) == expected
        assert all(c["outcome"] == "completed" for c in hub.completions.values())
        assert (folder / "launches").read_text().splitlines() == ["started"] * 3
        assert not invoke(hub.root, "inspect", "assistant")["granted"]
        print("PASS checkout queue", "same lane FIFO" if same_lane else "person before routine")


def subtask():
    with fixture(["wait"], "stream-events") as hub:
        normal = hub.handle
        # Task context adds instructions around the message. Acknowledge
        # the prompt and hold the process until the checked stop arrives.
        provider = hub.root / "fake-provider"
        source = provider.read_text()
        assert source.count('if text == "wait":') == 1
        provider.write_text(source.replace('if text == "wait":', 'if "wait" in text:'))
        rows = []
        actions = []
        # Include removal by a different bot and a non-destructive probe of
        # its own checkout on that same task.
        operations = (
            ("parent", "dev", "t1", "backup"),
            ("child", "dev", "t2", "backup"),
            ("unrelated", "dev", "t3", "backup"),
            ("review", "qa", "t2", "backup"),
            ("review-parent", "qa", "t1", "remove"),
            ("review-child", "qa", "t2", "remove"),
            ("review-other", "qa", "t3", "remove"),
        )
        for link, bot, task, action in operations:
            repo = f"fixture/{bot}"
            checkout = invoke(hub.root, "add", task, name=repo)
            rows.append(dict(id=link, owner=f"bot:{bot}", repo=repo, path=checkout["path"],
                             task_id=task, detail_json=dict(delete_requested=action == "remove")))
            actions.append(dict(link_id=link, action=action))
        live = threading.Event()
        listed = threading.Event()
        checked = threading.Event()
        busy = []

        def stream(path, out):
            for seq, signal in enumerate((live, listed), 1):
                if not signal.wait(12):
                    return
                out.write(f'event: runner\nid: {seq}\ndata: {{"kind":"worktrees"}}\n\n'.encode())
                out.flush()
            hub.release.wait(15)

        def handle(route, data, key):
            if route == "runners/me/worktrees":
                listed.set()
                return 200, {"worktrees": rows}
            status, answer = normal(route, data, key)
            if route == "runners/assignments":
                return 200, [dict(bot=b, runner_id="test", fixture_repository=f"fixture/{b}",
                                  config={"harness": "pi"}) for b in ("dev", "qa")]
            if route == "jobs/claim":
                if answer["attempt"]:
                    answer["attempt"].update(bot="bot:dev", lane="task:t1",
                                             task=dict(id="t2", session_task_id="t1"))
                else:
                    busy.append(data["busy_lanes"])
            if route == "attempts/a1/inputs":
                if checked.is_set():
                    answer["stop"] = True
                elif busy:
                    live.set()
            if route == "runners/heartbeat" and live.is_set():
                if not listed.is_set():
                    answer["worktree_actions"] = actions
                elif not checked.is_set():
                    assert not hub.completions and busy[0] == ["dev|task:t1"]
                    reports = {r["link_id"]: r for r in data["worktrees"]}
                    for link in ("parent", "child", "review-parent", "review-child"):
                        assert reports[link]["state"] == "busy", link
                    for link in ("unrelated", "review"):
                        assert reports[link]["state"] == "present" and reports[link]["backed_up"], link
                    assert reports["review-other"]["state"] == "removed"
                    checked.set()
                    answer["restart"] = True
            return status, answer

        hub.handle = handle
        hub.stream = stream
        run(hub)
        assert checked.is_set() and list(hub.starts) == ["a1"], (
            len(hub.starts), len(busy), live.is_set(), listed.is_set(), hub.heartbeat,
            [c["outcome"] for c in hub.completions.values()])
        for item in rows:
            assert (hub.root / item["path"]).exists() == (item["id"] != "review-other")
        print("PASS subtask and session root kept busy across worktree owners")


if __name__ == "__main__":
    queue()
    queue(same_lane=True)
    subtask()
