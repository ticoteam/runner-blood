"""Exercise worktree operations only on synthetic local repositories."""

import json
import os
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

RUNNER = Path(sys.argv[1]).resolve()
ENV = {
    "PATH": os.defpath,
    "HOME": "/dev/null",
    "GIT_CONFIG_GLOBAL": "/dev/null",
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_TERMINAL_PROMPT": "0",
    "GIT_ALLOW_PROTOCOL": "",
}
NAME = "fixture/project"


def git(path, *args):
    return subprocess.run(
        ["/usr/bin/git", "-c", "maintenance.auto=false", "-c", "gc.auto=0", *args],
        capture_output=True, text=True, cwd=path,
        env=ENV, timeout=15, check=True,
    ).stdout.strip()


def invoke(root, action, task="task-1", *, name=NAME, refused=False, waiting=False):
    # Inherited Git settings must have no effect on a runner-owned command.
    env = dict(ENV, GIT_DIR="not-a-repository", GIT_WORK_TREE="unrelated")
    args = [RUNNER, "worktree", action, name]
    if task is not None:
        args.append(task)
    result = subprocess.run(
        args, env=env, cwd=root,
        capture_output=True, text=True, timeout=30,
    )
    row = json.loads(result.stdout)
    assert result.returncode == (3 if waiting else int(refused)), (action, result.returncode, row.get("error"))
    assert ("error" in row) == (refused or waiting), action
    return row


def registration():
    from integration import API, fixture

    class LinkAPI(API):
        def do_GET(self):
            seen.append((self.command, self.path[8:]))
            super().do_GET()

        do_POST = do_GET
        do_PATCH = do_GET

    with fixture() as hub:
        hub.RequestHandlerClass = LinkAPI
        root = hub.root
        invoke(root, "sync")
        config = root / "runner.json"
        base = root / "repos/fixture__project"
        task = "task-0007"
        seen = []
        patches = []
        patch_keys = []
        interrupt = []
        stalled = "initializing"

        def select(lane, branch, key):
            config.write_text(json.dumps(dict(json.loads(config.read_text()), synthetic={
                "worktree_turn": dict(repo=NAME, task_id=task, lane=lane, fast_retries=True),
            })))
            return dict(link_id=key, repo=NAME, branch=branch, path=f"tasks/{lane}/fixture__project",
                        state="pending", checkout_state="queued", setup_pending=True)

        def handle(route, data, key):
            if route == "tasks/t7":
                return 200, {"task": {"id": task}}
            if route == "runners/me/repositories":
                return 200, dict(configured=True, repositories=[
                    dict(full_name=NAME, access="write", default_branch="main", setup_command=setup),
                ])
            if route == f"tasks/{task}/worktrees":
                assert data == {"repo": NAME}
                return 200, record
            if route == f"tasks/{task}/worktrees/attach":
                assert data == dict(repo=NAME, path=record["path"], branch="tico/mine")
                return 200, {key: record[key] for key in ("link_id", "path", "branch", "state")}
            if route == f"tasks/{task}/links":
                return 200, dict(links=[dict(kind="worktree", id=record["link_id"], repo=NAME,
                                            path=record["path"], branch=record["branch"], detail=patches[-1])])
            if route == f"tasks/{task}/links/{record['link_id']}":
                assert seen[-1][0] == "PATCH"
                marker = root / "tasks/.checkout-state" / record["path"].split("/")[1] / "fixture__project.json"
                proof = json.loads(marker.read_text())
                assert all(data[field] == proof[field] for field in (
                    "state", "checkout_state", "setup_pending", "expected_head", "checkout_target", "expected_base",
                ))
                patches.append(data)
                assert key and proof["pending_for"]
                patch_keys.append(key)
                if interrupt and data["checkout_state"] == stalled:
                    return interrupt.pop(0), {}
                return 200, {}
            return 404, {}

        hub.handle = handle
        setup = "echo ok > ../setup-ran"
        record = select("t7", "tico/added", "link-0007")
        added = invoke(root, "add", "t7")
        assert seen[:3] == [("GET", "tasks/t7"), ("GET", "runners/me/repositories"),
                            ("POST", f"tasks/{task}/worktrees")]
        assert added["state"] == "present" and added["checkout_state"] == "ready" and not added["setup_pending"]
        tree = root / record["path"]
        assert Path(added["workspace_path"]) == tree.resolve()
        assert git(tree, "symbolic-ref", "--short", "HEAD") == "tico/added"
        assert (tree.parent / "setup-ran").read_text() == "ok\n"
        assert [p["state"] + "/" + p["checkout_state"] for p in patches] == [
            "pending/initializing", "pending/checkout_ready", "pending/setup_running", "present/ready",
        ]
        record.update(patches[-1])
        again = invoke(root, "add", None)
        assert again["state"] == "present" and again["checkout_state"] == "ready"
        assert len(patches) == 4 and again["setup_runs"] == 1
        record["expected_head"] = "0" * 40
        invoke(root, "add", None, refused=True)
        assert len(patches) == 4

        record = select("t8", "tico/retry", "link-0008")
        setup = "exit 3"
        failed = invoke(root, "add", None, refused=True)
        assert "setup failed (exit 3)" in failed["error"]["detail"]
        assert patches[-1]["state"] == "pending" and patches[-1]["checkout_state"] == "setup_failed"
        tree = root / record["path"]
        assert (tree / ".git").is_file() and not (tree.parent / "setup-ran").exists()
        setup = "echo ok > ../setup-ran"
        done = invoke(root, "setup", None)
        assert done["state"] == "present" and done["checkout_state"] == "ready" and done["setup_runs"] == 2
        assert (tree.parent / "setup-ran").read_text() == "ok\n"
        assert patches[-1]["state"] == "present" and patches[-1]["checkout_state"] == "ready"

        record = select("t9", "tico/mine", "link-0009")
        setup = ""
        tree = root / record["path"]
        tree.parent.mkdir()
        git(base, "worktree", "add", "-b", "tico/mine", str(tree), "main")
        attached = invoke(root, "attach", None, name=str(tree.resolve()))
        assert Path(attached["workspace_path"]) == tree.resolve()
        assert seen[-2:] == [("POST", f"tasks/{task}/worktrees/attach"), ("PATCH", f"tasks/{task}/links/link-0009")]
        assert patches[-1]["state"] == "present" and patches[-1]["checkout_state"] == "ready"
        assert patches[-1]["expected_head"] == git(tree, "rev-parse", "HEAD")
        proof = json.loads((root / "tasks/.checkout-state/t9/fixture__project.json").read_text())
        assert proof["registered"] == "link-0009" and proof["checkout_state"] == "ready"
        record = select("t10", "tico/unsafe", "link-0010")
        setup = "non-fixture setup"
        invoke(root, "add", None, refused=True)
        assert not (root / record["path"]).exists() and seen[-1] == ("GET", "runners/me/repositories")
        setup = "echo ok > ../setup-ran"
        record = select("t11", "tico/interrupted", "link-0011")
        start = len(patches)
        interrupt.extend([503, 429, 500, 502])
        failed = invoke(root, "add", None, refused=True)
        assert len(patches) == start + 4 and len(set(patch_keys[start:])) == 1
        assert "not acknowledged" in failed["error"]["detail"]
        assert patches[-1]["checkout_state"] == "initializing" and not (root / record["path"]).exists()
        marker = root / "tasks/.checkout-state/t11/fixture__project.json"
        held = json.loads(marker.read_text())
        assert held["pending_from"] == "queued" and held["pending_for"]
        record["link_id"] = "different"
        invoke(root, "add", None, refused=True)
        assert len(patches) == start + 4 and json.loads(marker.read_text()) == held
        record["link_id"] = "link-0011"
        retry = invoke(root, "add", None)
        assert retry["checkout_state"] == "ready" and retry["setup_runs"] == 1
        assert len(set(patch_keys[start:start+5])) == 1 and len(set(patch_keys[start:])) == 4
        assert all(row == patches[start] for row in patches[start:start+5])
        assert not json.loads(marker.read_text())["pending_for"]
        assert [row["checkout_state"] for row in patches[-5:]] == [
            "initializing", "initializing", "checkout_ready", "setup_running", "ready",
        ]
        # A terminal rejection is never retried implicitly. Only a later
        # invocation can retry the exact operation and then start setup.
        record = select("t12", "tico/paused", "link-0012")
        stalled = "setup_running"
        start = len(patches)
        interrupt.append(422)
        invoke(root, "add", None, refused=True)
        assert len(patches) == start + 3 and patches[-1]["checkout_state"] == stalled
        assert not (root / "tasks/t12/setup-ran").exists()
        record.update(patches[-2])
        done = invoke(root, "add", None)
        assert done["setup_runs"] == 1 and (root / "tasks/t12/setup-ran").is_file()
        assert patch_keys[-3] == patch_keys[-2] != patch_keys[-1]
        # The server applied the last PATCH, but all of its replies failed.
        # A restart acknowledges the same operation without rerunning setup.
        record = select("t13", "tico/replied", "link-0013")
        stalled = "ready"
        interrupt.extend([503] * 4)
        invoke(root, "add", None, refused=True)
        record.update(patches[-1])
        assert record["checkout_state"] == "ready"
        output = root / "tasks/t13/setup-ran"
        before = output.stat().st_mtime_ns
        done = invoke(root, "add", None)
        assert done["setup_runs"] == 1 and output.stat().st_mtime_ns == before
        assert len(set(patch_keys[-5:])) == 1 and not done["pending_for"]
        record = select("t14", "tico/transient", "link-0014")
        interrupt.extend([429, 503])
        assert invoke(root, "add", None)["checkout_state"] == "ready"
        assert not interrupt and len(set(patch_keys[-3:])) == 1
        # Simulate a stop just after acknowledging setup_running. There is no
        # proof that the setup executable ever finished. Only an explicit
        # setup request can start another execution.
        record = select("t15", "tico/ambiguous", "link-0015")
        stalled = "setup_running"
        interrupt.append(422)
        invoke(root, "add", None, refused=True)
        record.update(patches[-1])
        marker = root / "tasks/.checkout-state/t15/fixture__project.json"
        proof = json.loads(marker.read_text())
        assert proof["checkout_state"] == "setup_running"
        proof.update(pending_from="", pending_for="")
        marker.write_text(json.dumps(proof))
        invoke(root, "add", None, refused=True)
        assert not (root / "tasks/t15/setup-ran").exists()
        retried = invoke(root, "setup", None)
        assert retried["setup_runs"] == 2 and retried["checkout_state"] == "ready"


def registration_errors():
    from integration import API, fixture

    class FailureAPI(API):
        def do_PATCH(self):
            keys.append(self.headers.get("Idempotency-Key"))
            if drop:
                self.rfile.read(int(self.headers["Content-Length"]))
                self.close_connection = True
                return
            super().do_GET()

    with fixture() as hub:
        hub.RequestHandlerClass = FailureAPI
        root = hub.root
        invoke(root, "sync")
        config = root / "runner.json"
        task = "02dcaa7f-bb5a-40da-9ce4-c110f2b4ab47"
        turn = dict(repo=NAME, lane="t7", fast_retries=True)
        repo = dict(full_name=NAME, access="read", default_branch="main")
        seen, keys = [], []
        drop = False

        def configure():
            config.write_text(json.dumps(dict(json.loads(config.read_text()), synthetic={"worktree_turn": turn})))

        def handle(route, data, key):
            seen.append(route)
            if route == "tasks/%237":
                return 200, {"task": {"id": task}}
            if route == "runners/me/repositories":
                return 200, dict(configured=True, repositories=[repo])
            if route == f"tasks/{task}/worktrees":
                return post
            if route == f"tasks/{task}/links/link-7":
                return patch
            return 400, {}

        hub.handle = handle
        configure()
        missing = invoke(root, "add", None, refused=True)["error"]
        assert missing["detail"].startswith("Task worktrees need a bot run and a task") and not seen
        turn["task_id"] = task
        configure()
        denial = invoke(root, "add", task.upper(), refused=True)["error"]
        assert seen == ["runners/me/repositories"]
        assert denial["detail"] == f"This bot needs write access to this repository: Tico lists {NAME} as read-only for this run (writable here: none)"
        repo["access"] = "write"
        post = 409, {"error": dict(code="worktree_limit", detail="All worktree slots are in use",
                                   retryable=False, wait={"id": "wait-1", "hidden": "synthetic-private"})}
        wait = invoke(root, "add", "#7", waiting=True)["error"]
        assert seen[1] == "tasks/%237"
        assert wait == dict(status=409, code="worktree_limit", detail="All worktree slots are in use",
                            retryable=False, wait={"id": "wait-1"})
        post = 404, {"detail": "Not Found"}
        assert invoke(root, "add", None, refused=True)["error"]["detail"] == "The server is too old for task worktrees; update Tico"
        post = 404, {"error": {"code": "not_found", "detail": "Task not found"}}
        assert invoke(root, "add", None, refused=True)["error"] == dict(
            code="not_found", detail="Task not found", status=404, retryable=False)
        post = 409, {"error": dict(code="conflict", detail="synthetic-private", token="synthetic-private")}
        assert "synthetic-private" not in json.dumps(invoke(root, "add", None, refused=True))
        post = 200, dict(link_id="link-7", branch="tico/added", path="tasks/t7/fixture__project", repo=NAME,
                         state="pending", checkout_state="queued", setup_pending=True)
        patch = 503, {"error": dict(code="unavailable", detail="Tico is busy; try again")}
        busy = invoke(root, "add", None, refused=True)["error"]
        assert busy == dict(code="unavailable", detail="Tico is busy; try again", status=503, retryable=True)
        assert len(keys) == 4 and len(set(keys)) == 1
        drop = True
        lost = invoke(root, "add", None, refused=True)["error"]
        assert lost["code"] == "unavailable" and lost["retryable"] and lost["operation_id"] == keys[0]
        assert len(keys) == 8 and len(set(keys)) == 1
        drop = False
        patch = 404, {"error": dict(code="not_found", detail="Worktree not found")}
        deleted = invoke(root, "add", None, refused=True)["error"]
        assert deleted["code"] == "not_found" and deleted["detail"] == "Worktree not found"
        assert len(keys) == 9 and not (root / "tasks/t7/fixture__project").exists()


def mixed_heartbeat_refusals():
    from integration import fixture, run

    with fixture([], "stream-events") as hub:
        config = hub.root / "runner.json"
        config.write_text(json.dumps(dict(json.loads(config.read_text()), idle_exit_ms=15000, capacity=64)))
        checkout = invoke(hub.root, "add", "team")
        saved = invoke(hub.root, "backup", "team")
        head = git(hub.root / checkout["path"], "rev-parse", "--verify", saved["backup"])
        assert head == saved["head"]
        listing = dict(id="active", owner="bot:fixture", repo=NAME, path=checkout["path"],
                       task_id="team", updated="2026-01-02T03:04:05Z")
        events = [threading.Event(), threading.Event()]
        listings, posts = [], []
        normal = hub.handle
        capacity = "body.capacity: too high"
        stamp = "body.worktrees.0.backed_up: extra"
        caps = "body.capabilities.0: unknown; body.capabilities[2]: unknown"
        errors = [f"{capacity}; {stamp}; {caps}", f"{capacity}; {stamp}", capacity]

        def stream(path, out):
            for index, signal in enumerate(events, 1):
                if not signal.wait(10):
                    return
                out.write(f'event: runner\nid: {index}\ndata: {{"kind":"worktrees"}}\n\n'.encode())
                out.flush()
            hub.release.wait(10)

        def handle(route, data, key):
            if route == "runners/me/worktrees":
                events[len(listings)].set()
                listings.append(route)
                return 200, {"worktrees": [listing]}
            if route == "runners/heartbeat" and listings:
                posts.append(data)
                if len(posts) <= len(errors):
                    return 422, {"detail": errors[len(posts) - 1]}
            status, answer = normal(route, data, key)
            if route == "runners/assignments":
                answer[0]["fixture_repository"] = NAME
            if route == "runners/heartbeat":
                if len(posts) == 5:
                    answer["restart"] = True
                else:
                    answer.update(worktree_actions=[], worktree_record_stamp=True)
            return status, answer

        hub.stream, hub.handle = stream, handle
        run(hub)
        print("mixed heartbeat listings", len(listings), "posts", len(posts),
              "capacity", [p.get("capacity") for p in posts],
              "offer counts", [len(p.get("capabilities", [])) for p in posts],
              "worktree fields", [sorted(p.get("worktrees", [{}])[0]) for p in posts], flush=True)
        assert len(listings) == 2 and len(posts) == 5
        initial, fewer, unstamped, reduced, fresh = posts
        report, = initial["worktrees"]
        assert initial["capacity"] == 64 and report["backed_up"] == head
        assert report["record_updated"] == listing["updated"] and report["state"] == "present"
        retained = [v for i, v in enumerate(initial["capabilities"]) if i not in (0, 2)]
        assert fewer == dict(initial, capabilities=retained)
        stripped = {k: v for k, v in report.items() if k != "backed_up"}
        assert unstamped == dict(fewer, worktrees=[stripped])
        assert reduced == dict(unstamped, capacity=32)
        assert fresh["capacity"] == 64 and fresh["capabilities"] == retained
        assert fresh["worktrees"] == [stripped], sorted(
            key for key in set(fresh["worktrees"][0]) | set(stripped)
            if stripped.get(key) != fresh["worktrees"][0].get(key))
        print("PASS mixed heartbeat refusals, capacities", [p["capacity"] for p in posts],
              "offers", [len(p["capabilities"]) for p in posts],
              "backup present", ["backed_up" in p["worktrees"][0] for p in posts], flush=True)


def reporting():
    from integration import fixture, run

    with fixture([], "stream-events") as hub:
        config = hub.root / "runner.json"
        config.write_text(json.dumps(dict(json.loads(config.read_text()), idle_exit_ms=15000)))
        added = invoke(hub.root, "add", "team")
        proof = hub.root / "tasks/.checkout-state/team/fixture__project.json"
        original = proof.read_bytes()
        tree = hub.root / added["path"]
        (tree / "fixture.txt").write_text("synthetic change")
        git(tree, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
            "commit", "-am", "synthetic change")
        head = git(tree, "rev-parse", "HEAD")
        draft = tree / "private-draft"
        draft.write_bytes(b"x" * 1048576)
        (tree / "link").symlink_to(draft)
        listing = dict(id="link", owner="bot:fixture", repo=NAME, path=added["path"],
                       task_id="team", updated="2026-01-02T03:04:05Z")
        pending = dict(listing, id="pending", task_id="none", path="tasks/none/fixture__project")
        duplicate = dict(listing, id="duplicate")
        legacy = dict(listing, id="legacy", task_id="old", path="tasks/old/fixture__project",
                      state="present", branch="tico/old")
        old = hub.root / legacy["path"]
        old.parent.mkdir()
        git(hub.root / added["expected_base"], "worktree", "add", "-b", legacy["branch"], str(old), "main")
        (old / "draft").write_text("kept")
        historical = dict(checkout_state="unverified", last_commit=git(old, "rev-parse", "HEAD"),
                          dirty_files=1, current_branch=legacy["branch"])
        demoted = dict(legacy, id="demoted", state="pending", detail_json=json.dumps(historical))
        recorded = dict(legacy, id="recorded", state="unknown", detail_json={"checkout_state": "legacy_present"})
        wrong = dict(legacy, id="wrong", branch="tico/wrong")
        invalid = [dict(demoted, id=f"invalid-{n}", detail_json=dict(historical, **change))
                   for n, change in enumerate([{"dirty_files": -1}, {"dirty_files": "1"}, {"last_commit": "bad"},
                                               {"setup_pending": True}, {"current_branch": "unrelated"},
                                               {"expected_head": historical["last_commit"]}])]
        signals = [threading.Event() for _ in range(2)]
        stage = 0
        normal = hub.handle

        def stream(path, out):
            for i, signal in enumerate(signals, 1):
                if not signal.wait(10):
                    return
                out.write(f'event: runner\nid: {i}\ndata: {{"kind":"worktrees"}}\n\n'.encode())
                out.flush()
            hub.release.wait(10)

        def handle(route, data, key):
            nonlocal stage
            if route == "runners/me/worktrees":
                signals[stage].set()
                stage += 1
                stale = dict(listing, id="stale", branch="tico/other")
                return 200, {"worktrees": [listing, pending, stale, duplicate, duplicate,
                                           legacy, demoted, recorded, wrong, *invalid]}
            status, response = normal(route, data, key)
            if route == "runners/assignments":
                response[0]["fixture_repository"] = NAME
            if route == "runners/heartbeat":
                if stage:
                    report, missing, stale, old_report, previous, known, mismatch, *rejected = data["worktrees"]
                    assert len(rejected) == len(invalid)
                    assert all(row["checkout_state"] == "unverified" and row["state"] == "pending" for row in rejected)
                    assert mismatch["state"] == "unknown" and mismatch["error"] == "checkout branch changed"
                    for row in (old_report, previous, known):
                        if stage == 1:
                            assert row["state"] == "present" and row["checkout_state"] == "legacy_present"
                            assert row["last_commit"] == historical["last_commit"] and row["dirty_files"] == 1
                            assert row["branch"] == legacy["branch"] and "expected_head" not in row
                        else:
                            assert row["state"] == "pending" and row["checkout_state"] == "unverified"
                            assert "missing tracked files" in row["error"]
                    assert stale["link_id"] == "stale" and stale["error"] == "checkout refused"
                    assert report["link_id"] == "link" and report["state"] == "present"
                    assert report["branch"] == added["branch"] and report["last_commit"] == head
                    assert report["expected_head"] == added["head"]
                    assert report["checkout_target"] == added["checkout_target"]
                    assert report["repo"] == NAME and report["expected_base"] == added["expected_base"]
                    assert report["dirty"] and report["dirty_files"] == 2
                    assert report["ahead"] == 1 and report["behind"] == 0
                    assert report["size_mb"] == 1.0 and report["last_activity"] > 0
                    assert "private-draft" not in json.dumps(report)
                    assert missing["link_id"] == "pending" and missing["state"] == "pending"
                    assert missing["checkout_state"] == "unverified" and missing["branch"] is None
                    if stage == 1:
                        assert report["record_updated"] == missing["record_updated"] == listing["updated"]
                        (old / "fixture.txt").rename(hub.root / "saved-fixture")
                    else:
                        assert all("record_updated" not in row for row in data["worktrees"])
                        response["restart"] = True
                        return status, response
                response.update(worktree_actions=[], worktree_record_stamp=stage == 0)
            return status, response

        hub.stream = stream
        hub.handle = handle
        run(hub)
        assert stage == 2 and proof.read_bytes() == original
        assert not (hub.root / "tasks/none").exists()
        assert not (hub.root / "tasks/.checkout-state/old").exists()
        assert not (old / "fixture.txt").exists() and (old / "draft").read_text() == "kept"


def live_removal():
    from integration import fixture, run

    with fixture(["wait", "wait", "wait"], "stream-events") as hub:
        rows = []
        tasks = ["closed", "other", "parent"]
        for task in tasks:
            path = invoke(hub.root, "add", task)["path"]
            rows.append(dict(id=task, owner="bot:fixture", repo=NAME, path=path, task_id=task,
                             detail_json=dict(delete_requested=True, cleanup_retry_generation=7)))
        normal = hub.handle
        active = threading.Event()
        listed = threading.Event()
        checked = threading.Event()

        def stream(path, out):
            for i, signal in enumerate((active, listed), 1):
                if not signal.wait(10):
                    return
                out.write(f'event: runner\nid: {i}\ndata: {{"kind":"worktrees"}}\n\n'.encode())
                out.flush()
            hub.release.wait(15)

        def handle(route, data, key):
            if route == "runners/me/worktrees":
                listed.set()
                return 200, {"worktrees": rows}
            status, response = normal(route, data, key)
            if route == "runners/assignments":
                response[0]["fixture_repository"] = NAME
            if route == "jobs/claim" and response["attempt"]:
                attempt = response["attempt"]
                attempt["bot"] = "fixture"
                if attempt["id"] == "a2":
                    attempt.update(lane="task:other", task={"id": "other"})
                if attempt["id"] == "a3":
                    attempt.update(task={"id": "child", "session_task_id": "parent"})
            if route.endswith("/started") and len(hub.starts) == 3:
                active.set()
            if route.endswith("/inputs") and checked.is_set():
                response["stop"] = True
            if route == "runners/heartbeat" and active.is_set():
                if not listed.is_set():
                    response["worktree_actions"] = [
                        dict(link_id=task, action="remove", cleanup_retry_generation=7) for task in tasks
                    ]
                elif not checked.is_set():
                    assert not hub.completions
                    assert [row["state"] for row in data["worktrees"]] == ["removed", "busy", "busy"]
                    assert not (hub.root / rows[0]["path"]).exists()
                    assert all((hub.root / row["path"]).is_dir() for row in rows[1:])
                    checked.set()
                    response["restart"] = True
            return status, response

        hub.handle = handle
        hub.stream = stream
        run(hub)
        assert checked.is_set()


def action_backoff(*, late=False):
    from integration import fixture, run

    with fixture([], "stream-events") as hub:
        config = hub.root / "runner.json"
        config.write_text(json.dumps(dict(json.loads(config.read_text()), idle_exit_ms=15000)))
        current = invoke(hub.root, "add", "current")
        archived = invoke(hub.root, "add", "archived")
        live = hub.root / current["path"]
        (live / "draft").write_text("preserved")
        base = hub.root / current["expected_base"]
        nearby = live.parent
        clean, dirty, ahead, ignored = (nearby / f"suite-{n}" for n in range(1, 5))
        for extra in (clean, dirty, ahead, ignored):
            git(base, "worktree", "add", "--detach", str(extra), "main")
        if late:
            before = b"Synthetic repository fixture/project\n"
            after = b"synthetic repository fixture/project\n"
            assert len(before) == len(after) and before != after
            stamp = 1700000000123456789
            for name in ("before-check", "before-move"):
                lane = nearby / name
                git(base, "worktree", "add", "--detach", str(lane), "main")
                tracked = lane / "fixture.txt"
                assert tracked.read_bytes() == before
                os.utime(tracked, ns=(stamp, stamp))
                assert git(lane, "status", "--porcelain") == ""
        (dirty / "draft").write_text("unsaved")
        git(ahead, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
            "commit", "--allow-empty", "-qm", "unpublished")
        (base / ".git/info").mkdir(exist_ok=True)
        (base / ".git/info/exclude").write_text("notes-only\n")
        (ignored / "notes-only").write_text("ignored draft")
        venv = nearby / "venv"
        target = nearby / "validation/target"
        pytest = nearby / "tmp-pytest"
        outside = hub.root / "work/venv"
        for folder in (venv, target, pytest / "test_a0", dirty / "node_modules", nearby / "logs",
                       outside, nearby / ".left-behind/node_modules", nearby / "special"):
            folder.mkdir(parents=True)
        (venv / "pyvenv.cfg").write_text("synthetic")
        (outside / "pyvenv.cfg").write_text("synthetic")
        (target / "CACHEDIR.TAG").write_text("Signature: 8a477f597d28d172789f06886806bc55\n")
        (nearby / "logs/run.log").write_text("kept")
        (nearby / "linked-venv").symlink_to(venv)
        os.mkfifo(nearby / "special/CACHEDIR.TAG")
        parked = hub.root / "retired/current/fixture__project"
        invoke(hub.root, "cleanup", "archived")
        occupied = hub.root / archived["path"]
        occupied.mkdir()
        unrelated = hub.root / invoke(hub.root, "add", "blocked")["path"]
        invoke(hub.root, "cleanup", "blocked")
        unrelated.mkdir()
        git(unrelated, "init", "--quiet", "--template=", "--initial-branch=independent")
        (unrelated / "draft").write_text("keep me")
        parked.mkdir()
        lock = hub.root / current["expected_base"] / ".git/refs/heads/main.lock"
        removal = dict(id="remove", owner="bot:fixture", repo=NAME, path=current["path"], task_id="current")
        restore = dict(id="restore", owner="bot:fixture", repo=NAME, path=archived["path"], task_id="archived")
        blocked = dict(restore, id="blocked", task_id="blocked", path="tasks/blocked/fixture__project")
        signals = [threading.Event() for _ in range(7)]
        stage = 0
        normal = hub.handle

        def stream(path, out):
            for i, signal in enumerate(signals, 1):
                if not signal.wait(10):
                    return
                out.write(f'event: runner\nid: {i}\ndata: {{"kind":"worktrees"}}\n\n'.encode())
                out.flush()
            hub.release.wait(10)

        def handle(route, data, key):
            nonlocal stage
            if route == "runners/me/worktrees":
                signals[stage].set()
                stage += 1
                return 200, {"worktrees": [removal, restore, blocked]}
            status, response = normal(route, data, key)
            if route == "runners/assignments":
                response[0]["fixture_repository"] = NAME
            if route != "runners/heartbeat":
                return status, response
            if stage:
                attempt, remembered, named = data["worktrees"]
                assert named["error"] == ("Worktree action failed; history kept. Restore path already exists "
                                          "and is not a worktree; it holds another Git checkout; left as it is")
                assert (unrelated / "draft").read_text() == "keep me"
                if stage in (1, 2):
                    assert "destination already exists" in attempt["error"]
                if stage in (3, 4):
                    assert attempt["error"] == "Worktree action failed; history kept"
                if stage == 5:
                    assert attempt["state"] == "busy" and lock.read_text() == "still held"
                if stage < 6:
                    assert (live / "draft").read_text() == "preserved"
                else:
                    assert attempt["state"] == "removed" and not attempt.get("error")
                    assert not live.exists() and (parked / "draft").read_text() == "preserved"
                if stage in (1, 3):
                    assert remembered["error"] == "Could not find it: Tracked path is not a Git worktree; left as it is"
                if stage in (2, 6, 7):
                    assert remembered["error"] == (
                        "Worktree action failed; history kept. Restore path already exists and is not a worktree")
                if stage == 4:
                    assert remembered["error"].startswith("Could not read its remote: Git config failed")
                if stage == 1:
                    parked.rmdir()
                    occupied.rmdir()
                if stage == 2:
                    parked.mkdir()
                    occupied.mkdir()
                if stage == 3:
                    parked.rmdir()
                    (occupied / ".git").write_text("gitdir: invalid-registration\n")
                if stage == 4:
                    (occupied / ".git").unlink()
                    occupied.rmdir()
                    lock.write_text("still held")
                if stage == 5:
                    lock.unlink()
                if stage == 7:
                    response["restart"] = True
                    return status, response
            generation = 1 if stage < 4 else 2
            removal["detail_json"] = dict(delete_requested=True, cleanup_retry_generation=generation)
            action = dict(link_id="remove", action="remove")
            if stage >= 2:
                action["cleanup_retry_generation"] = generation
            response["worktree_actions"] = [action] if stage < 6 else []
            if stage == 0:
                response["worktree_actions"].append(dict(link_id="restore", action="restore"))
                response["worktree_actions"].append(dict(link_id="blocked", action="restore"))
            return status, response

        hub.handle = handle
        hub.stream = stream
        run(hub)
        assert stage == 7 and not occupied.exists()
        for gone in (venv, target, pytest, dirty / "node_modules", clean):
            assert not gone.exists()
        assert (nearby / "logs/run.log").read_text() == "kept"
        assert (dirty / "draft").read_text() == "unsaved"
        assert (ignored / "notes-only").read_text() == "ignored draft"
        assert git(ahead, "log", "-1", "--format=%s") == "unpublished"
        assert target.parent.is_dir() and (nearby / "linked-venv").is_symlink()
        assert outside.is_dir() and (nearby / ".left-behind/node_modules").is_dir()
        assert (nearby / "special/CACHEDIR.TAG").is_fifo()
        control, = (hub.root / "retired/current").glob(".scratch-*/suite-1/fixture.txt")
        if late:
            assert control.read_bytes() == before
            assert git(control.parent, "status", "--porcelain") == ""
            original = nearby / "before-check/fixture.txt"
            copies = list((hub.root / "retired/current").glob(".scratch-*/before-check/fixture.txt"))
            kept, = copies + ([original] if original.exists() else [])
            saved, = (hub.root / "retired/current").glob(".scratch-*/before-move/fixture.txt")
            assert not (nearby / "before-move").exists()
            for file in (kept, saved):
                assert file.read_bytes() == after and file.stat().st_mtime_ns == stamp
                assert git(file.parent, "show", "HEAD:fixture.txt") == before.decode().strip()
                assert git(file.parent, "hash-object", "--no-filters", "fixture.txt") != git(
                    file.parent, "rev-parse", "HEAD:fixture.txt")
            print("PASS late tracked edits, first", "retained" if kept == original else "parked verbatim",
                  "second parked verbatim, clean control parked")


def add_and_restore(root):
    base = root / "repos" / "fixture__project"
    sync = invoke(root, "sync")
    assert sync["head"] == git(base, "rev-parse", "main")
    assert not git(base, "remote")
    assert len(list((root / "mirrors").glob("*.bundle"))) == 1
    added = invoke(root, "add")
    path = root / added["path"]
    assert added["checkout_state"] == "ready" and not added["setup_pending"]
    assert added["expected_head"] == sync["head"]
    assert git(path, "symbolic-ref", "--short", "HEAD") == added["branch"]
    assert invoke(root, "add")["setup_runs"] == 1
    assert invoke(root, "setup")["setup_runs"] == 2
    (path / "draft.txt").write_text("synthetic draft")
    assert invoke(root, "inspect")["dirty"]
    backup = invoke(root, "backup")
    assert git(base, "rev-parse", backup["backup"]) == backup["head"]
    assert invoke(root, "grant")["granted"]
    retired = invoke(root, "cleanup")
    assert retired["state"] == "retired" and not retired["granted"]
    assert not path.exists()
    assert invoke(root, "cleanup")["state"] == "retired"
    restored = invoke(root, "restore")
    assert restored["group"] == added["group"]
    assert (path / "draft.txt").read_text() == "synthetic draft"
    assert restored["dirty"]


def attach_and_groups(root):
    first = invoke(root, "add")
    path = root / "tasks" / "task-2" / "fixture__project"
    path.parent.mkdir()
    git(root / "repos" / "fixture__project", "worktree", "add", "-b", "topic", str(path), "main")
    invoke(root, "add", "task-2", refused=True)
    attached = invoke(root, "attach", "task-2")
    assert attached["branch"] == "topic"
    assert attached["group"] != first["group"]
    assert invoke(root, "grant")["granted"]
    assert not invoke(root, "inspect", "task-2")["granted"]
    assert not invoke(root, "revoke")["granted"]
    git(path, "switch", "-c", "different")
    invoke(root, "inspect", "task-2", refused=True)
    (root / "turn-groups.json").write_text("not valid JSON")
    invoke(root, "grant", refused=True)


def group_recovery(root):
    ledger = root / "turn-groups.json"
    lost = root / "turn-groups.lost"

    def recover(refused=False):
        return invoke(root, "recover-groups", None, refused=refused)

    assert recover()["state"] == "recovered"
    assert not lost.exists() and not ledger.exists()
    one = invoke(root, "add", "one")
    two = invoke(root, "add", "two")
    invoke(root, "grant", "one")  # An explicit grant survives a restart.
    proof = root / "tasks/.checkout-state/two/fixture__project.json"
    borrowed = json.loads(proof.read_text())
    borrowed.update(granted=True, turn_grant=True)
    proof.write_text(json.dumps(borrowed))
    original = json.loads(ledger.read_text())
    assert original == {r["path"]: r["group"] for r in [one, two]}
    ledger.write_text("{incomplete")
    invoke(root, "grant", "two", refused=True)
    assert lost.is_file() and ledger.read_text() == "{incomplete"
    # Another writer's partial save cannot clear a loss. One unsafe folder
    # makes the entire scan incomplete, across multiple process launches.
    ledger.write_text(json.dumps({one["path"]: one["group"], "outside": 5}))
    blocker = root / "tasks/.checkout-state/blocked"
    blocker.symlink_to(proof.parent)
    recover(refused=True)
    assert lost.is_file() and json.loads(proof.read_text())["turn_grant"]
    assert json.loads(ledger.read_text()) == {one["path"]: one["group"], "outside": 5}
    invoke(root, "grant", "two", refused=True)
    blocker.unlink()
    recover()
    assert not lost.exists() and json.loads(ledger.read_text()) == original
    assert invoke(root, "inspect", "one")["granted"]
    assert not invoke(root, "inspect", "two")["granted"]
    assert not json.loads(proof.read_text())["turn_grant"]
    ledger.write_text(json.dumps(dict(original, outside=5)))
    assert invoke(root, "inspect", "one")["group"] == one["group"]
    assert not lost.exists() and json.loads(ledger.read_text()) == original

    ledger.rename(root / "before-loss")
    third = invoke(root, "add", "three")
    assert third["group"] not in original.values() and not lost.exists()
    original[third["path"]] = third["group"]
    assert json.loads(ledger.read_text()) == original
    invoke(root, "cleanup", "three")
    ledger.write_text("{malformed")
    staged = root / "turn-groups.json.next-0"
    staged.write_text("unfinished")
    recover()
    assert (root / "turn-groups.json.damaged-0").read_text() == "{malformed"
    assert staged.read_text() == "unfinished" and json.loads(ledger.read_text()) == original
    assert invoke(root, "restore", "three")["group"] == third["group"]
    ledger.rename(root / "valid-map")
    ledger.mkdir()
    recover(refused=True)
    assert lost.exists() and ledger.is_dir()
    ledger.rmdir()
    (root / "valid-map").rename(ledger)
    recover()
    assert not lost.exists()
    duplicate = dict(original)
    duplicate[two["path"]] = one["group"]
    ledger.write_text(json.dumps(duplicate))
    recover(refused=True)
    assert lost.exists() and json.loads(ledger.read_text()) == duplicate
    ledger.write_text(json.dumps(original))
    recover()
    assert not lost.exists() and json.loads(ledger.read_text()) == original


def managed_group_repair():
    from integration import fixture, run

    with fixture(["recovered"]) as hub:
        root = hub.root
        before = invoke(root, "session", "a1")
        manual = invoke(root, "add", "manual")
        invoke(root, "grant", "manual")
        folder = root / before["path"]
        (folder / "draft").write_text("unfinished")
        ledger = root / "turn-groups.json"
        groups = json.loads(ledger.read_text())
        ledger.write_text("{interrupted")
        proof = root / "tasks/.checkout-state/a1/fixture__project.json"
        proof.write_text(json.dumps(dict(before, granted=True, turn_grant=True)))
        normal = hub.handle
        observed = []

        def handle(route, data, key):
            status, answer = normal(route, data, key)
            if route == "runners/assignments":
                answer.append(dict(bot="bot1", runner_id="test", fixture_repository=NAME))
            if route == "jobs/claim" and answer.get("attempt"):
                assert not json.loads(proof.read_text())["granted"]
                assert json.loads(ledger.read_text()) == groups
                answer["attempt"]["fixture_repository"] = NAME
            if route == "attempts/a1/started":
                current = json.loads(proof.read_text())
                assert current["turn_grant"] and current["granted"]
                observed.append(current["group"])
            return status, answer

        hub.handle = handle
        run(hub)
        assert hub.completions["a1"]["outcome"] == "completed" and observed == [before["group"]]
        assert (folder / "draft").read_text() == "unfinished" and (folder / "launches").is_file()
        assert not json.loads(proof.read_text())["granted"]
        assert invoke(root, "inspect", "manual")["granted"]
        assert groups[manual["path"]] != before["group"]
        assert (root / "turn-groups.json.damaged-0").read_text() == "{interrupted"
        assert not (root / "turn-groups.lost").exists()


def session_parking(root):
    request(root, capacity=1)
    unrelated = root / "retired/one/.evicted-one"
    unrelated.mkdir(parents=True)
    (unrelated / "draft").write_text("unowned")
    first = invoke(root, "session", "one")
    lane = root / first["path"]
    assert invoke(root, "session", "one")["group"] == first["group"]
    assert (unrelated / "draft").read_text() == "unowned"
    (lane / "draft").write_text("original")
    second = root / invoke(root, "session", "two")["path"]
    (second / "draft").write_text("healthy")
    proof = root / "tasks/.checkout-state/one/fixture__project.json"
    record = json.loads(proof.read_text())
    parked = root / "retired/one/fixture__project"
    base = root / "repos/fixture__project"
    assert record["parking_owner"] == f"{parked.stat().st_dev}:{parked.stat().st_ino}"
    assert (unrelated / "draft").read_text() == "unowned"
    # A real linked worktree with exactly the same branch and HEAD still
    # cannot inherit the old owner's parking record by taking its name.
    keep = root / "original"
    git(base, "worktree", "move", str(parked), str(keep))
    git(keep, "switch", "-c", "original")
    git(base, "worktree", "add", str(parked), first["branch"])
    (parked / "draft").write_text("replacement")
    assert git(parked, "rev-parse", "HEAD") == first["head"]
    for action in ("cleanup", "restore", "session"):
        refusal = invoke(root, action, "one", refused=True)
        assert refusal["error"]["detail"] == "parked checkout was replaced"
        assert (second / "draft").read_text() == "healthy"
        assert (parked / "draft").read_text() == "replacement"
        assert (keep / "draft").read_text() == "original" and (keep / ".git").is_file()
        assert json.loads(proof.read_text()) == record and not lane.exists()
    assert git(base, "show", "refs/tico/session-wip/one^3:draft") == "original"
    assert (unrelated / "draft").read_text() == "unowned"


def session_receipts(root):
    request(root, capacity=1)
    first = root / invoke(root, "session", "one")["path"]
    (first / "draft").write_text("keep")
    (first / "fixture.txt").write_text("edited")
    second = root / invoke(root, "session", "two")["path"]
    base = root / "repos/fixture__project"
    proof = root / "tasks/.checkout-state/one/fixture__project.json"
    parked = root / "retired/one/fixture__project"
    ref = "refs/tico/session-wip/one"
    snap = git(base, "rev-parse", ref)
    saved = json.loads(proof.read_text())
    git(base, "worktree", "move", str(parked), str(first))
    # Simulate interruption before the parking move. Reopening the original
    # consumes no new slot and must work even with very little free space.
    request(root, capacity=2, free_bytes=1)
    proof.write_text(json.dumps(dict(saved, state="retiring")))
    live = invoke(root, "session", "one")
    assert live["state"] == "present" and not live["evicted"] and not live["session_wip"]
    assert not git(base, "for-each-ref", "--format=%(refname)", ref)
    assert (first / "draft").read_text() == "keep" and (first / "fixture.txt").read_text() == "edited"
    assert second.exists() and not git(base, "stash", "list")

    def receipt(key, value):
        proof.write_text(json.dumps(dict(live, **{key: value})))

    # Recovery before and after the conditional ref creation.
    receipt("draft_pending", snap)
    assert invoke(root, "session", "one")["draft_pending"] == ""
    git(base, "update-ref", ref, snap, "")
    receipt("draft_pending", snap)
    assert invoke(root, "session", "one")["draft_pending"] == ""
    assert git(base, "show", "refs/tico/session-recovery/one^3:draft") == "keep"
    assert not git(base, "for-each-ref", "--format=%(refname)", ref)
    # The release marker must survive a conflicting ref without deleting it.
    git(base, "update-ref", ref, saved["head"], "")
    receipt("draft_release", snap)
    invoke(root, "session", "one", refused=True)
    assert git(base, "rev-parse", ref) == saved["head"]
    assert json.loads(proof.read_text())["draft_release"] == snap
    git(base, "update-ref", ref, snap, saved["head"])
    assert invoke(root, "session", "one")["draft_release"] == ""
    assert not git(base, "for-each-ref", "--format=%(refname)", ref)
    receipt("draft_release", snap)
    assert invoke(root, "session", "one")["draft_release"] == ""
    assert (first / "draft").read_text() == "keep" and not git(base, "stash", "list")


def recovery(root):
    row = invoke(root, "add")
    path = root / row["path"]
    marker = root / "tasks/.checkout-state/task-1/fixture__project.json"
    (path / ".fixture-setup-fail").touch()
    invoke(root, "setup", refused=True)
    assert invoke(root, "inspect")["checkout_state"] == "setup_failed"
    (path / ".fixture-setup-fail").unlink()
    invoke(root, "add", refused=True)
    assert invoke(root, "setup")["state"] == "present"
    progress = json.loads(marker.read_text())
    progress["checkout_state"] = "setup_running"
    marker.write_text(json.dumps(progress))
    invoke(root, "add", refused=True)
    assert invoke(root, "setup")["checkout_state"] == "ready"
    progress["task_id"] = "wrong"
    marker.write_text(json.dumps(progress))
    invoke(root, "cleanup", refused=True)
    assert (path / "fixture.txt").exists()


def interrupted_move(root):
    proof = root / "tasks/.checkout-state/task-1/fixture__project.json"
    tree = root / invoke(root, "add")["path"]
    stage = proof.with_name(proof.name + ".next-0")
    stage.write_text('{"incomplete"')
    (tree / "draft").write_text("kept")
    marker = invoke(root, "backup")
    marker["state"] = "retiring"
    proof.write_text(json.dumps(marker))
    parked = root / "retired/task-1/fixture__project"
    assert invoke(root, "cleanup")["state"] == "retired"
    assert not tree.exists() and (parked / "draft").read_text() == "kept"
    proof.write_text(json.dumps(marker))
    assert invoke(root, "cleanup")["state"] == "retired"
    elsewhere = root / "unrelated"
    elsewhere.mkdir()
    (elsewhere / "unsaved").write_text("not ours")
    for replacement in ("file", "link", "dangling", "directory", "checkout"):
        if replacement == "file":
            tree.write_text("unrelated")
        elif replacement == "link":
            tree.symlink_to(elsewhere)
        elif replacement == "dangling":
            tree.symlink_to("unrelated")
        else:
            tree.mkdir()
            if replacement == "checkout":
                git(tree, "init", "--quiet", "--template=", "--initial-branch=unrelated")
                git(tree, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                    "commit", "--allow-empty", "-qm", "unrelated history")
                (tree / "unsaved").write_text("local draft")
        identity = tree.lstat().st_ino
        siblings = set(tree.parent.iterdir())
        refusal = invoke(root, "restore", refused=True)
        assert set(tree.parent.iterdir()) == siblings
        assert tree.lstat().st_ino == identity and (parked / "draft").read_text() == "kept"
        assert json.loads(proof.read_text())["state"] == "retired"
        if replacement == "checkout":
            assert "Restore path already exists and is not a worktree" in refusal["error"]["detail"]
            assert git(tree, "symbolic-ref", "--short", "HEAD") == "unrelated"
            assert (tree / "unsaved").read_text() == "local draft"
            tree.rename(root / "saved-unrelated")
        elif replacement == "directory":
            tree.rmdir()
        else:
            if replacement == "file":
                assert tree.read_text() == "unrelated"
            elif replacement == "link":
                assert tree.is_symlink() and tree.readlink() == elsewhere
                assert (elsewhere / "unsaved").read_text() == "not ours"
            tree.unlink()
    original = proof.read_text()
    assert invoke(root, "restore")["state"] == "present"
    proof.write_text(original)
    assert invoke(root, "restore")["state"] == "present"
    assert stage.read_text() == '{"incomplete"' and (tree / "draft").read_text() == "kept"


def safety(root):
    for invalid in ("../escape", "a/.git", "one/two/three", "https://invalid.example/repo"):
        invoke(root, "add", name=invalid, refused=True)
    invoke(root, "add", "../bad", refused=True)
    (root / "unrelated").mkdir()
    (root / "tasks").symlink_to("unrelated", target_is_directory=True)
    invoke(root, "add", refused=True)
    assert not list((root / "unrelated").iterdir())
    (root / "tasks").unlink()
    row = invoke(root, "add")
    path = root / row["path"]
    (path / ".git").write_text("gitdir: ../unrelated\n")
    invoke(root, "inspect", refused=True)
    base = root / "repos/fixture__project/.git"
    (base / "hooks").mkdir(exist_ok=True)
    (base / "hooks/test-marker").write_text("inert")
    invoke(root, "sync", refused=True)


def repositories(root):
    original = invoke(root, "sync")
    base = root / "repos/fixture__project"
    mirror = root / "mirrors/fixture__project.git"
    assert git(mirror, "rev-parse", "HEAD") == original["head"]
    assert git(mirror, "rev-parse", "--is-bare-repository") == "true"
    assert not git(mirror, "remote")
    invoke(root, "add")
    (base / "new.txt").write_text("synthetic change")
    report = invoke(root, "report")
    assert report["worktrees"] == 2 and report["dirty"]
    assert json.loads((root / "repositories.json").read_text())[NAME] == report
    git(mirror, "branch", "local-only")
    invoke(root, "sync", refused=True)
    assert git(mirror, "rev-parse", "local-only") == original["head"]
    assert (base / "new.txt").read_text() == "synthetic change"


def policy(root):
    (root / "repos/x").mkdir(parents=True)
    (root / "real").mkdir()
    (root / "link").symlink_to(root / "real")
    cases = {
        "../out": "Use a worktree inside the team workspace",
        "/abs": "Use a worktree inside the team workspace",
        "repos/x/y": "Worktree must stay outside repos",
        "Repos/x/y": "Worktree must stay outside repos",
        "link": "Use a worktree inside the team workspace",
        "link/inner": "Worktree path must not contain symlinks",
    }
    for path, reason in cases.items():
        request(root, path=path, link_id="abcdefgh")
        assert invoke(root, "policy", "0123456789", refused=True)["error"]["detail"] == reason
    builds = {"web/node_modules/x.js", "a/.terraform/providers/p", "app/.build/arm64-apple-macosx/debug/App.o",
              "app/.swiftpm/xcode/package.xcworkspace/x", "ios/DerivedData/Build/Products/x",
              "app/gen/schemas/desktop-schema.json"}
    other = {"src/main.rs", "main.rs", "app/gen/handwritten.rs", "gen/main.go",
             "app/gen/android/keystore.properties", "app/gen/apple/ExportOptions.plist"}
    sensitive = {".env.local", "server.pem", "directory/credentials.test"}
    for entry in sorted(builds | other | sensitive):
        request(root, path="work/product", entry=entry, link_id="abcdefgh")
        assert invoke(root, "policy", "0123456789") == {
            "branch": "wip/01234567-abcdef", "build_file": entry in builds, "sensitive": entry in sensitive,
        }
    assert not (root / "work").exists() and not list((root / "real").iterdir())


def placement(root):
    old = invoke(root, "sync")["head"]
    base = root / "repos/fixture__project"
    (base / "fixture.txt").write_text("next")
    identity = ("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid")
    git(base, *identity, "commit", "-am", "Next")
    new = invoke(root, "sync")["head"]
    git(base, "switch", "-c", "returning", old)
    (base / "untracked").write_text("uncommitted")
    updated = invoke(root, "place", "gen1")
    assert updated["state"] == "updated" and not updated["detail"]
    assert (base / "untracked").read_text() == "uncommitted"
    assert git(base, "rev-parse", "HEAD") == new
    git(base, "switch", "-c", "local", old)
    assert invoke(root, "place", "gen1")["head"] == new
    assert git(base, "rev-parse", "HEAD") == old
    git(base, *identity, "commit", "--allow-empty", "-qm", "local-only")
    divergent = git(base, "rev-parse", "HEAD")
    assert invoke(root, "place", "gen1") == updated and not updated["kept_reason"]
    kept = invoke(root, "place", "gen2")
    assert kept["kept_reason"] == "it has commits GitHub does not, and GitHub has commits it does not"
    assert git(base, "rev-parse", "HEAD") == divergent
    git(base, "switch", "-c", "edits", old)
    (base / "fixture.txt").write_text("pending local edits")
    dirty = invoke(root, "place", "edits")
    assert dirty["detail"] == "uncommitted changes"
    git(base, *identity, "commit", "-am", "Diverge")
    local = git(base, "rev-parse", "HEAD")
    assert invoke(root, "place", "edits") == dirty
    kept = invoke(root, "place", "gen3")
    assert kept["detail"] == "diverged" and kept["state"] == "kept"
    assert git(base, "rev-parse", "HEAD") == local
    assert (base / "fixture.txt").read_text() == "pending local edits"
    invoke(root, "fetchrepo", refused=True)
    base.rename(root / "previous")
    clone = invoke(root, "fetchrepo")
    assert clone == {"state": "cloned", "head": new}
    assert not (root / "repos/.fixture__project.part").exists()
    assert git(base, "rev-parse", "HEAD") == new and not git(base, "remote")
    assert (base / "fixture.txt").read_text() == "next"
    assert (root / "previous/fixture.txt").read_text() == "pending local edits"


def staged_clone(root):
    invoke(root, "sync")
    repos = root / "repos"
    base = repos / "fixture__project"
    staged = repos / ".fixture__project.part"
    mirror = root / "mirrors/fixture__project.git"
    (base / "AGENT.md").write_text("fixture instructions")
    git(base, "add", "AGENT.md")
    git(base, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
        "commit", "-qm", "fixture instructions")
    expected = invoke(root, "sync")["head"]
    base.rename(root / "source")
    assert invoke(root, "fetchrepo") == {"state": "cloned", "head": expected}
    assert (base / "AGENT.md").read_text() == "fixture instructions" and list(repos.iterdir()) == [base]
    blocked = invoke(root, "fetchrepo", refused=True)
    assert blocked["state"] == "failed"
    assert blocked["error"]["detail"] == "project already exists here and is not an empty folder; left as it is"
    base.rename(root / "first-clone")
    (staged / ".git").mkdir(parents=True)
    (staged / "draft").write_text("keep")
    invoke(root, "fetchrepo", refused=True)
    assert (staged / "draft").read_text() == "keep" and not base.exists()
    (staged / "draft").rename(root / "draft")
    assert invoke(root, "fetchrepo")["state"] == "cloned"
    assert list(repos.iterdir()) == [base] and (base / "AGENT.md").is_file()
    base.rename(root / "second-clone")
    git(mirror, "update-ref", "-d", "refs/heads/main", expected)
    empty = invoke(root, "fetchrepo", refused=True)
    assert empty["state"] == "failed" and empty["error"]["detail"].startswith(f"GitHub's {NAME} is empty")
    assert not base.exists() and not staged.exists()
    mirror.rename(root / "saved-mirror")
    assert invoke(root, "fetchrepo", refused=True)["state"] == "failed"
    assert not base.exists() and not staged.exists()


def preserve_metadata(root):
    first = invoke(root, "sync")["head"]
    mirror = root / "mirrors/fixture__project.git"
    folders = set(mirror.parent.iterdir())
    original = (mirror / "config").read_text()
    (mirror / "config").write_text("[broken\n")
    config_lock = mirror / "config.lock"
    config_lock.write_text("still owned")
    os.utime(config_lock, (1, 1))
    detail = invoke(root, "sync", refused=True)["error"]["detail"]
    assert "minutes old" in detail and "run: rm -- mirrors/fixture__project.git/config.lock" in detail
    assert config_lock.read_text() == "still owned"
    config_lock.unlink()
    detail = invoke(root, "sync", refused=True)["error"]["detail"]
    assert "repository format cannot be read safely" in detail
    assert (mirror / "config").read_text() == "[broken\n"
    assert set(mirror.parent.iterdir()) == folders
    (mirror / "config").write_text(original)
    assert invoke(root, "sync")["head"] == first
    lock = mirror / "refs/heads/main.lock"
    lock.write_text("held")
    inode = lock.stat().st_ino
    os.utime(lock, (1, 1))
    git(root / "repos/fixture__project", "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
        "commit", "--allow-empty", "-qm", "advance")
    detail = invoke(root, "sync", refused=True)["error"]["detail"]
    assert "minutes old" in detail and str(lock.relative_to(root)) in detail
    assert lock.read_text() == "held" and inode == lock.stat().st_ino
    assert git(mirror, "rev-parse", "HEAD") == first and not (mirror / "tico-lock-backups").exists()
    lock.unlink()
    assert invoke(root, "sync")["head"] != first
    base = root / "repos/fixture__project/.git"
    managed = base / "tico-managed"
    managed.unlink()
    managed.symlink_to("config")
    invoke(root, "sync", refused=True)


def locked_metadata(root):
    invoke(root, "sync")
    metadata = root / "repos/fixture__project/.git"
    tree = root / "tasks/task-1/fixture__project"
    tree.parent.mkdir(parents=True)
    git(metadata.parent, "worktree", "add", "-b", "topic", str(tree), "main")
    before = invoke(root, "inspect", refused=True)
    assert before["error"]["detail"] == "missing checkout proof"
    assert not (root / "turn-groups.json").exists()
    task = invoke(root, "attach")
    assert task["expected_base"] == "repos/fixture__project" and task["group"] >= 20000
    assert invoke(root, "inspect")["group"] == task["group"]
    original = (metadata / "index").read_bytes()
    assert root / task["path"] == tree
    linked = Path(git(tree, "rev-parse", "--absolute-git-dir"))
    assert linked.parent == (metadata / "worktrees").resolve()
    assert Path((linked / "gitdir").read_text().strip()) == (tree / ".git").resolve()
    assert (linked / (linked / "commondir").read_text().strip()).resolve() == metadata.resolve()
    assert (metadata / "tico-managed").read_text() == NAME
    (tree / "draft").write_text("task work\n")
    for lock in (metadata / "config.lock", metadata / "index.lock",
                 metadata / "refs/heads/main.lock", linked / "index.lock"):
        lock.write_text("held")
        inode = lock.stat().st_ino
        os.utime(lock, (1, 1))
        relative = str(lock.resolve().relative_to(root.resolve()))
        with lock.open() as holder:
            for held in (True, False):
                if not held:
                    holder.close()
                for action in ("sync", "inspect"):
                    detail = invoke(root, action, refused=True)["error"]["detail"]
                    assert "git lock present" in detail and "minutes old" in detail
                    assert f"Check no Git is running, then run: rm -- {relative}" in detail
                    assert lock.stat().st_ino == inode and lock.read_text() == "held"
                    assert (metadata / "index").read_bytes() == original
                    assert (tree / "draft").read_text() == "task work\n"
                    assert not (metadata / "tico-lock-backups").exists()
        lock.unlink()
    proof = root / "tasks/.checkout-state/task-1/fixture__project.json"
    proof.unlink()
    os.mkfifo(proof)
    invoke(root, "inspect", refused=True)
    assert proof.is_fifo()


def request(root, **options):
    (root / ".repository-request.json").write_text(json.dumps(options))


def session_space(root):
    request(root, capacity=3)
    active = root / invoke(root, "session", "active")["path"]
    invoke(root, "grant", "active")
    one = invoke(root, "session", "one")
    first = root / one["path"]
    base = root / "repos/fixture__project"
    (base / ".git/info").mkdir(exist_ok=True)
    (base / ".git/info/exclude").write_text("notes/\ntarget/\n")
    (base / "user-draft").write_text("user stash")
    git(base, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
        "stash", "push", "--include-untracked", "-m", "existing user stash")
    stash = git(base, "stash", "list", "--format=%H")
    assert stash
    (first / "target").mkdir()
    (first / "target/blob").write_text("build output")
    (first / "notes").mkdir()
    (first / "notes/ignored").write_text("keep")
    (first / "draft").write_text("staged")
    git(first, "add", "draft")
    (first / "draft").write_text("working")
    (first / "untracked").write_text("other")
    (root / "tasks/abandoned/fixture__project").mkdir(parents=True)
    second = root / invoke(root, "session", "two")["path"]
    os.utime(active, (0, 0))
    os.utime(first, (1, 1))
    os.utime(second, (2, 2))
    assert first.is_dir()
    invoke(root, "grant", "one")
    invoke(root, "grant", "two")
    assert invoke(root, "session", "three", refused=True)["error"]["detail"] == "no idle session worktree"
    assert first.is_dir() and second.is_dir()
    assert not (root / "tasks/three/fixture__project").exists()
    invoke(root, "revoke", "one")
    invoke(root, "revoke", "two")
    request(root, capacity=3, free_bytes=4 * 1024**3)
    refused = invoke(root, "session", "three", refused=True)
    assert refused["tracked"] == "" and "4.0 GB free" in refused["error"]["detail"]
    assert "needs 5 GB" in refused["error"]["detail"]
    assert not (root / "tasks/three/fixture__project").exists()
    assert not git(base, "branch", "--list", "task/three/fixture__project")
    kept = invoke(root, "session", "two")
    assert kept["checkout_state"] == "ready" and kept["tracked"] == "origin/main"
    assert git(base, "rev-parse", kept["tracked"]) == kept["expected_head"]
    request(root, capacity=3, free_bytes=5 * 1024**3 - 1)
    invoke(root, "session", "three", refused=True)
    assert first.is_dir() and second.is_dir()
    request(root, capacity=3, free_bytes=5 * 1024**3)
    made = invoke(root, "session", "three")
    assert made["checkout_state"] == "ready" and made["tracked"] == "origin/main"
    third = root / made["path"]
    assert made["path"] == "tasks/three/fixture__project"
    assert active.is_dir() and invoke(root, "inspect", "active")["granted"]
    assert not first.exists() and second.is_dir() and third.is_dir()
    wip = "refs/tico/session-wip/one"
    assert git(base, "show", f"{wip}^2:draft") == "staged"
    assert git(base, "show", f"{wip}:draft") == "working"
    assert git(base, "ls-tree", "-r", "--name-only", f"{wip}^3").splitlines() == ["notes/ignored", "untracked"]
    assert git(base, "show", f"{wip}^3:notes/ignored") == "keep"
    assert git(base, "stash", "list", "--format=%H") == stash
    restored = invoke(root, "session", "one")
    assert restored["group"] == one["group"] and not restored["evicted"]
    assert git(first, "show", ":draft") == "staged"
    assert (first / "draft").read_text() == "working"
    assert (first / "untracked").read_text() == "other"
    assert (first / "notes/ignored").read_text() == "keep"
    assert not (first / "target").exists()
    parked_blob, = (root / "retired/one").glob(".outputs-*/target/blob")
    assert parked_blob.read_text() == "build output"
    assert git(base, "stash", "list", "--format=%H") == stash
    assert not git(base, "for-each-ref", "--format=%(refname)", "refs/tico/session-wip", "refs/tico/session-recovery")
    assert not second.exists() and third.is_dir()
    invoke(root, "cleanup", "one")
    invoke(root, "session", "one", refused=True)
    assert not first.exists(), "ordinary retirement must remain explicit"


def replaced_session(root):
    request(root, capacity=1)
    one = invoke(root, "session", "one")
    first = root / one["path"]
    base = root / "repos/fixture__project"
    (base / ".git/info").mkdir(exist_ok=True)
    (base / ".git/info/exclude").write_text("draft\n")
    (first / "draft").write_text("saved draft")
    invoke(root, "session", "two")
    parked = root / "retired/one/fixture__project"
    assert git(base, "show", "refs/tico/session-wip/one^3:draft") == "saved draft"
    # Simulate a different checkout in the original slot. The superseded
    # worktree remains intact and is never force-removed.
    saved = root / "saved"
    git(base, "worktree", "move", str(parked), str(saved))
    git(saved, "switch", "-c", "saved")
    git(base, "worktree", "add", str(first), one["branch"])
    (first / "draft").write_text("new draft")
    assert invoke(root, "session", "one")["checkout_state"] == "ready"
    assert (first / "draft").read_text() == "new draft"
    recovery = "refs/tico/session-recovery/one"
    assert git(base, "show", f"{recovery}^3:draft") == "saved draft"
    (first / "draft").unlink()
    assert invoke(root, "session", "one")["checkout_state"] == "ready"
    assert not (first / "draft").exists()
    assert git(base, "for-each-ref", "--format=%(refname)", "refs/tico/session-recovery",
               "refs/tico/session-wip") == recovery
    assert (saved / "draft").read_text() == "saved draft"


def manifest_guards(root):
    request(root, capacity=1)
    lane = root / invoke(root, "session", "one")["path"]
    base = root / "repos/fixture__project"
    draft = lane / "credentials.test"
    draft.write_text("synthetic")
    denied = invoke(root, "session", "two", refused=True)
    assert denied["error"]["detail"] == "sensitive draft requires review"
    assert draft.read_text() == "synthetic" and not (root / "tasks/two").exists()
    draft.rename(lane / "draft")
    (lane / "alias").symlink_to(lane / "draft")
    invoke(root, "session", "two", refused=True)
    assert (lane / "alias").is_symlink() and (lane / "draft").read_text() == "synthetic"
    (lane / "alias").unlink()
    invoke(root, "session", "two")
    parked = root / "retired/one/fixture__project"
    ref = "refs/tico/session-wip/one"
    original = git(base, "rev-parse", ref)
    head = git(base, "rev-parse", "main")
    git(base, "update-ref", ref, head, original)
    invoke(root, "session", "one", refused=True)
    assert (root / "tasks/two/fixture__project").is_dir()
    invoke(root, "restore", "one", refused=True)
    assert not lane.exists() and (parked / "draft").read_text() == "synthetic"
    assert git(base, "rev-parse", ref) == head
    git(base, "update-ref", ref, original, head)
    assert invoke(root, "session", "one")["state"] == "present"
    assert (lane / "draft").read_text() == "synthetic"


def publish(root):
    identity = ("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid")
    base = root / "repos/fixture__project"
    mirror = root / "mirrors/fixture__project.git"
    branches = {}
    for task, leaf in [("first", "note"), ("second", "other"), ("conflict", "note")]:
        lane = root / invoke(root, "session", task)["path"]
        (lane / "memory").mkdir()
        (lane / "memory" / leaf).write_text(task)
        git(lane, "add", "memory")
        git(lane, *identity, "commit", "-q", "-m", task)
        branches[task] = git(lane, "rev-parse", "HEAD")
    old = git(base, "rev-parse", "main")
    (base / "fixture.txt").write_text("staged")
    git(base, "add", "fixture.txt")
    refused = invoke(root, "publish", "first", refused=True)
    assert refused["error"]["detail"] == "uncommitted base changes"
    assert git(base, "show", ":fixture.txt") == "staged"
    assert git(base, "rev-parse", "main") == old
    pending = invoke(root, "inspect", "first")
    assert pending["publish_base"] == old and pending["publish_target"] == branches["first"]
    invoke(root, "cleanup", "first", refused=True)
    # Resume after the local fast-forward but before refreshing the mirror.
    git(base, "restore", "--source=HEAD", "--worktree", "--staged", "fixture.txt")
    git(base, "merge", "--ff-only", branches["first"])
    assert git(mirror, "rev-parse", "main") == old
    done = invoke(root, "publish", "first")
    assert done["published"] == branches["first"] and not done["publish_target"]
    assert git(mirror, "rev-parse", "main") == branches["first"]
    merged = invoke(root, "publish", "second")["published"]
    assert git(base, "show", "--no-patch", "--format=%P", merged).split() == [branches["first"], branches["second"]]
    assert git(mirror, "show", "main:memory/note") == "first"
    assert git(mirror, "show", "main:memory/other") == "second"
    assert invoke(root, "publish", "second")["published"] == merged
    invoke(root, "publish", "conflict", refused=True)
    assert git(base, "rev-parse", "main") == git(mirror, "rev-parse", "main") == merged
    assert git(base, "status", "--porcelain") == ""
    assert invoke(root, "inspect", "conflict")["head"] == branches["conflict"]


def burst_checkout(root):
    base = root / "repos/fixture__project"
    mirror = root / "mirrors/fixture__project.git"
    initial = invoke(root, "sync")["head"]
    assert invoke(root, "burst-ready")["state"] == "published"
    invoke(root, "burst-ready", name="fixture/other", refused=True)
    invoke(root, "burst-publish", name="fixture/other", refused=True)
    assert git(mirror, "rev-parse", "HEAD") == initial
    invoke(root, "burst-publish", name="../unsafe", refused=True)
    marker = base / ".git/tico-managed"
    marker.write_text("fixture/other")
    invoke(root, "burst-ready", refused=True)
    invoke(root, "burst-publish", refused=True)
    marker.write_text(NAME)
    git(base, "switch", "-c", "alternate")
    invoke(root, "burst-ready", refused=True)
    invoke(root, "burst-publish", refused=True)
    git(base, "switch", "main")
    (base / "fixture.txt").write_text("synthetic result")
    invoke(root, "burst-ready", refused=True)
    invoke(root, "burst-publish", refused=True)
    git(base, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
        "commit", "-am", "completed turn")
    new = git(base, "rev-parse", "HEAD")
    invoke(root, "burst-ready", refused=True)
    assert git(mirror, "rev-parse", "HEAD") == initial
    assert invoke(root, "burst-publish")["state"] == "published"
    assert git(mirror, "show", "main:fixture.txt") == "synthetic result"
    assert git(mirror, "rev-parse", "HEAD") == new
    assert invoke(root, "burst-ready")["state"] == "published"
    (base / "draft").write_text("pending")
    invoke(root, "burst-ready", refused=True)
    assert (base / "draft").read_text() == "pending"
    (base / "draft").unlink()
    # A published ancestor is still safe even after the mirror moved ahead.
    git(base, "branch", "-m", "ahead")
    git(base, "switch", "-c", "main", initial)
    assert invoke(root, "burst-ready")["state"] == "published"
    unavailable = root / "unavailable.git"
    mirror.rename(unavailable)
    invoke(root, "burst-ready", refused=True)
    invoke(root, "burst-publish", refused=True)
    assert not mirror.exists() and git(unavailable, "rev-parse", "HEAD") == new


def freshness(root):
    first = invoke(root, "sync")["head"]
    base = root / "repos/fixture__project"
    assert invoke(root, "fetch")["mode"] == "foreground"
    request(root, now_ms=14999)
    assert invoke(root, "fetch")["mode"] == "fresh"
    assert invoke(root, "fetch", "other")["mode"] == "foreground"
    (base / "fixture.txt").write_text("synthetic next revision")
    git(base, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-am", "Change")
    second = invoke(root, "sync")["head"]
    assert first != second
    assert git(root / "mirrors/fixture__project.git", "rev-parse", "HEAD") == second
    request(root, now_ms=15500, chat=True)
    chat = invoke(root, "fetch", "chat")
    assert chat["mode"] == "background" and chat["state"]["tracked"] == first
    assert git(base, "rev-parse", "refs/tico/fetched/origin/main") == second
    assert git(base, "rev-parse", "refs/remotes/origin/main") == first
    assert not (base / ".git/FETCH_HEAD").exists()
    assert invoke(root, "fetch", "chat2")["state"]["tracked"] == second
    request(root, now_ms=16000, hint=True, chat=True)
    assert invoke(root, "fetch", "chat2")["mode"] == "foreground"
    request(root, now_ms=17000, pushed=True)
    assert invoke(root, "fetch", "push")["mode"] == "pushed"
    request(root, now_ms=18000)
    assert invoke(root, "fetch", "push")["mode"] == "fresh"
    request(root, now_ms=317000, chat=True)
    assert invoke(root, "fetch", "later")["mode"] == "foreground"


def fetch_history(root):
    invoke(root, "sync")
    base = root / "repos/fixture__project"
    git(base, "switch", "-c", "fixture-view")
    producer = root / "producer"
    git(base, "worktree", "add", str(producer), "main")
    remote = "refs/remotes/origin/main"
    behind = "refs/tico/fetched/origin/main"
    fetch_head = base / ".git/FETCH_HEAD"
    fetch_head.write_text("previous fetch\n")

    def advance(name):
        (producer / name).write_text(name)
        git(producer, "add", "--", name)
        git(producer, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
            "commit", "-qm", "Synthetic publication")
        return git(producer, "rev-parse", "HEAD")

    def fetch(turn, now, refused=False, **opts):
        request(root, checkout=True, now_ms=now, **opts)
        return invoke(root, "fetch", turn, refused=refused)

    assert fetch("a1", 0)["mode"] == "foreground"
    advance("late.md")
    assert fetch("a1", 14999)["mode"] == "fresh" and not (base / "late.md").exists()
    assert fetch("a1", 15000)["mode"] == "foreground" and (base / "late.md").is_file()
    advance("later.md")
    assert fetch("a2", 15001)["mode"] == "foreground" and (base / "later.md").is_file()
    advance("outside.md")
    assert fetch(None, 15002)["mode"] == "foreground" and (base / "outside.md").is_file()
    advance("outside-again.md")
    assert fetch(None, 15003, chat=True)["mode"] == "foreground" and (base / "outside-again.md").is_file()

    advance("mine.md")
    assert fetch("p1", 15004, pushed=True)["mode"] == "pushed"
    advance("after-push.md")
    assert fetch("p1", 15005)["mode"] == "fresh" and not (base / "after-push.md").exists()
    git(producer, "branch", "-m", "unavailable")
    fetch("p2", 15006, refused=True)
    git(producer, "branch", "-m", "main")
    assert fetch("p2", 15007)["mode"] == "foreground" and (base / "after-push.md").is_file()

    # A sibling read fetches first but keeps the same turn stamp.
    advance("sibling.md")
    sibling = fetch("r1", 15008, chat=True, read_first=True)
    assert sibling["state"]["turn"] == "r1" and not sibling["chat"]
    assert sibling["mode"] == "foreground" and (base / "sibling.md").is_file()
    resumed = fetch("r1", 15009, chat=True)
    assert resumed["mode"] == "fresh" and resumed["chat"] and resumed["state"]["turn"] == "r1"

    # Stage a divergent publication under a new main. Both lines of
    # synthetic history stay intact under local branch names.
    fetch(None, 15010, pushed=True)
    late = advance("arrived.md")
    chat = fetch("c1", 15011, chat=True)
    assert chat["chat"] and chat["mode"] == "background" and not (base / "arrived.md").exists()
    git(producer, "branch", "-m", "old-main")
    git(producer, "switch", "-c", "main", "HEAD^")
    rewritten = advance("rewritten.md")
    assert fetch("c2", 15012, chat=True)["mode"] == "background"
    assert git(base, "rev-parse", behind) == rewritten and git(base, "rev-parse", "HEAD") == late
    fetch("c3", 15013, refused=True, chat=True)
    assert git(base, "rev-parse", remote) == rewritten and git(base, "rev-parse", "HEAD") == late
    assert not git(base, "for-each-ref", "--format=%(refname)", behind)
    assert (base / "arrived.md").is_file() and not (base / "rewritten.md").exists()

    git(base, "branch", "-m", "old-view")
    git(base, "switch", "--no-track", "-c", "fixture-view", remote)
    assert fetch("rejoin", 15014, chat=True)["mode"] == "foreground"
    git(producer, "branch", "-m", "unavailable")
    failed = fetch("c4", 15015, chat=True)
    assert failed["mode"] == "background" and failed["state"]["stale"]
    git(producer, "branch", "-m", "main")
    advance("recovered.md")
    assert fetch("c5", 15016, chat=True)["mode"] == "foreground" and (base / "recovered.md").is_file()
    assert fetch_head.read_text() == "previous fetch\n"


def damaged_mirror(root):
    original = invoke(root, "sync")["head"]
    base = root / "repos/fixture__project"
    mirror = root / "mirrors/fixture__project.git"
    saved = root / "preserved"
    saved.mkdir()
    hidden = "local-only-fixture"
    git(mirror, "branch", hidden, original)
    (mirror / "config").write_text("[broken\n")
    inode = mirror.stat().st_ino

    def refusal(reason):
        response = invoke(root, "sync", refused=True)
        assert response["error"]["detail"] == "refresh_mirror " + reason
        assert hidden not in json.dumps(response)
        assert mirror.stat().st_ino == inode and (mirror / "config").read_text() == "[broken\n"
        assert (mirror / "refs/heads/main").read_text().strip() == original

    refusal("local non-main ref is unpublished")
    local = mirror / "refs/heads" / hidden
    assert local.read_text().strip() == original
    local.rename(saved / "branch")
    packed = mirror / "packed-refs"
    content = f"{original} refs/heads/{hidden}\n"
    packed.write_text(content)
    refusal("local non-main ref is unpublished")
    assert packed.read_text() == content
    packed.rename(saved / "packed")

    git(base, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
        "commit", "--allow-empty", "-qm", "New local main")
    assert git(base, "rev-parse", "HEAD") != original
    refusal("local ref refs/heads/main is unpublished or differs")
    invoke(root, "sync", name="fixture/dependent")
    objects = root / "repos/fixture__dependent/.git/objects"
    (objects / "info").mkdir(exist_ok=True)
    alternate = objects / "info/alternates"
    target = (mirror / "objects").resolve()
    for line in (str(target), os.path.relpath(target, objects.resolve())):
        alternate.write_text(line + "\n")
        refusal("another repository uses this mirror's objects")
        assert alternate.read_text() == line + "\n"
    alternate.rename(saved / "alternate")
    alternate.symlink_to(saved / "alternate")
    refusal("local ref refs/heads/main is unpublished or differs")
    assert alternate.is_symlink()


def orphan_review(root):
    identity = ("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid")

    def inspect(name, reason):
        base = root / "repos" / name.replace("/", "__")
        index = base / ".git/index"
        before = index.read_bytes(), git(base, "show-ref")
        report = invoke(root, "report", name=name)
        assert report["orphan_review"] == reason, (reason, report["orphan_review"])
        assert json.loads((root / "repositories.json").read_text())[name] == report
        assert (index.read_bytes(), git(base, "show-ref")) == before
        return report

    invoke(root, "sync")
    base = root / "repos/fixture__project"
    inspect(NAME, "main_mirrored")
    git(base, *identity, "commit", "--allow-empty", "-qm", "local only")
    inspect(NAME, "different_main")
    invoke(root, "sync")
    inspect(NAME, "main_mirrored")
    git(base, "update-index", "--assume-unchanged", "fixture.txt")
    (base / "fixture.txt").write_text("hidden draft")
    assert not inspect(NAME, "hidden_index")["dirty"]
    assert (base / "fixture.txt").read_text() == "hidden draft"
    git(base, "update-index", "--no-assume-unchanged", "fixture.txt")
    assert inspect(NAME, "local_changes")["dirty"]
    git(base, *identity, "stash", "push", "-q", "-m", "saved")
    inspect(NAME, "stash")
    assert git(base, "show", "refs/stash:fixture.txt") == "hidden draft"

    name = "fixture/other"
    invoke(root, "sync", name=name)
    other = root / "repos/fixture__other"
    (other / "notes").write_text("unsaved")
    assert inspect(name, "local_changes")["dirty"]
    info = other / ".git/info"
    info.mkdir(exist_ok=True)
    (info / "exclude").write_text("notes\n")
    assert not inspect(name, "ignored_files")["dirty"]
    assert (other / "notes").read_text() == "unsaved"
    git(other, "switch", "-c", "side")
    git(other, *identity, "commit", "--allow-empty", "-qm", "side draft")
    side = git(other, "rev-parse", "HEAD")
    git(other, "switch", "main")
    inspect(name, "other_refs")
    assert git(other, "rev-parse", "side") == side
    linked = root / "another"
    git(other, "worktree", "add", "--detach", str(linked), "main")
    (linked / "draft").write_text("keep")
    inspect(name, "linked_worktree")
    assert (linked / "draft").read_text() == "keep"

    name = "fixture/missing"
    invoke(root, "sync", name=name)
    mirror = root / "mirrors/fixture__missing.git"
    (mirror / "commondir").write_text("invalid\n")
    inspect(name, "unverified")
    (root / "repos/fixture__missing/.git/commondir").write_text("invalid\n")
    assert invoke(root, "report", name=name, refused=True)["error"]["detail"] == "redirected git metadata"


def repository_guards(root):
    initial = invoke(root, "sync")["head"]
    base = root / "repos/fixture__project"
    mirror = root / "mirrors/fixture__project.git"
    info = base / ".git/objects/info"
    info.mkdir(exist_ok=True)
    for i, target in enumerate([base / ".git/tico-managed", info / "alternates", mirror / "HEAD", mirror / "packed-refs"]):
        saved = root / f"saved-{i}"
        if target.exists():
            target.rename(saved)
        os.mkfifo(target)
        identity = target.lstat().st_ino
        invoke(root, "sync", refused=True)
        assert target.is_fifo() and target.lstat().st_ino == identity
        target.unlink()
        if saved.exists():
            saved.rename(target)
        assert invoke(root, "sync")["head"] == initial
    alias = root / "repos/fixture__alias"
    alias.symlink_to(base)
    invoke(root, "sync", name="fixture/alias", refused=True)
    assert alias.is_symlink() and "fixture/alias" not in json.loads((root / "repositories.json").read_text())

    task = root / "registered"
    git(mirror, "worktree", "add", "--detach", str(task), "main")
    (task / "draft").write_text("unpublished")
    (mirror / "config").write_text("[broken\n")
    assert invoke(root, "sync", refused=True)["error"]["detail"] == "refresh_mirror mirror has registered worktrees"
    assert (task / "draft").read_text() == "unpublished"
    assert (task / ".git").is_file() and (mirror / "config").read_text() == "[broken\n"


def fetch_view(root):
    invoke(root, "sync")
    base = root / "repos/fixture__project"
    request(root, checkout=True, chat=True)
    assert invoke(root, "fetch", "c1", refused=True)["error"]["detail"] == "missing fixture view"
    git(base, "switch", "-c", "fixture-view")
    producer = root / "producer"
    git(base, "worktree", "add", str(producer), "main")

    def advance(name):
        (producer / name).write_text(name)
        git(producer, "add", name)
        git(producer, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
            "commit", "-qm", "local change")
        return invoke(root, "sync")["head"]

    tracked = advance("first.md")
    assert invoke(root, "fetch", "c1")["mode"] == "foreground"
    assert (base / "first.md").read_text() == "first.md"
    assert git(base, "rev-parse", "refs/remotes/origin/main") == tracked
    fetch_head = base / ".git/FETCH_HEAD"
    fetch_head.write_text("previous fetch\n")
    latest = advance("late.md")
    assert invoke(root, "fetch", "c2")["mode"] == "background"
    assert not (base / "late.md").exists()
    assert git(base, "rev-parse", "refs/tico/fetched/origin/main") == latest
    assert git(base, "rev-parse", "refs/remotes/origin/main") == tracked
    assert fetch_head.read_text() == "previous fetch\n"
    assert invoke(root, "fetch", "c3")["mode"] == "background"
    assert (base / "late.md").is_file()
    assert git(base, "rev-parse", "refs/remotes/origin/main") == latest
    advance("task.md")
    request(root, checkout=True)
    assert invoke(root, "fetch", "t1")["mode"] == "foreground"
    assert (base / "task.md").is_file()
    assert invoke(root, "place", "new")["state"] == "current"
    advance("placed.md")
    request(root, checkout=True, chat=True)
    assert invoke(root, "fetch", "c4")["mode"] == "foreground"
    assert (base / "placed.md").is_file()
    advance("paused.md")
    request(root, checkout=True, chat=True, now_ms=300000)
    assert invoke(root, "fetch", "c5")["mode"] == "foreground"
    assert (base / "paused.md").is_file()


def watcher(root):
    invoke(root, "sync")
    program = root / "repos/fixture__project/watcher-task-1.txt"
    lines = ["synthetic-private", "tico-event invalid", 'tico-event {"op":"invalid","key":"bad"}']
    lines += ["tico-event " + json.dumps(dict(op="task", key=str(i), incident=i == 1,
                                               unknown=True, title="synthetic-private")) for i in range(51)]
    program.write_text("\n".join(lines))
    request(root, accepted=False)
    first = invoke(root, "watch")
    assert len(first["events"]) == 50 and first["counter"] == 0
    assert "invalid" in first["log"] and '"50"' in first["log"]
    assert "synthetic-private" not in json.dumps(first)
    assert "incident" not in first["events"][0] and first["events"][1]["incident"]
    assert "unknown" not in first["events"][1]
    request(root, now_ms=59999)
    assert invoke(root, "watch")["state"] == "waiting"
    request(root, now_ms=60000)
    assert invoke(root, "watch")["counter"] == 1
    request(root, now_ms=120000, every=59)
    invoke(root, "watch", refused=True)
    request(root, now_ms=120000, timeout=1, fixture_timeout=True)
    invoke(root, "watch", refused=True)
    request(root, now_ms=120000)
    assert invoke(root, "watch")["counter"] == 2
    detail = ["starting", 'tico-event {"op": "nope", "key": "k"}',
              'tico-event {"op": "done", "key": "  "}', "tico-event not json", "done"]
    valid = "tico-event " + json.dumps(dict(op="task", key="hq:1", title="λ"*400, extra=1))
    program.write_text("\r\n".join([detail[0], valid, *detail[1:]]))
    request(root, now_ms=180000)
    normalized = invoke(root, "watch")
    assert normalized["events"] == [dict(op="task", key="hq:1", title="λ"*300)]
    assert normalized["log"] == "\n".join(detail)
    comments = [dict(op="comment", key=f"k{i}") for i in range(60)]
    all_lines = ["tico-event " + json.dumps(event) for event in comments]
    program.write_text("\n".join(all_lines) + "\n")
    request(root, now_ms=240000)
    capped = invoke(root, "watch")
    assert capped["events"] == comments[:50] and capped["log"].splitlines() == all_lines[50:]
    variants = [dict(op="task", key="a", incident=True), dict(op="comment", key="b", incident="yes"),
                dict(op="task", key="c", incident=False)]
    program.write_text("\n".join("tico-event " + json.dumps(event) for event in variants))
    request(root, now_ms=300000)
    assert invoke(root, "watch")["events"] == [
        variants[0], dict(op="comment", key="b"), dict(op="task", key="c"),
    ]


if __name__ == "__main__":
    from burst_recovery import burst_recovery

    for test in (add_and_restore, attach_and_groups, recovery, interrupted_move, safety, policy, repositories,
                 preserve_metadata, locked_metadata, freshness, fetch_view, watcher, placement, staged_clone,
                 session_space, replaced_session, manifest_guards, publish, burst_checkout,
                 group_recovery, session_parking, session_receipts, repository_guards, fetch_history, orphan_review,
                 damaged_mirror):
        with tempfile.TemporaryDirectory(prefix="blood-runner-", dir="/tmp") as tmp:
            workspace = Path(tmp)
            (workspace / ".synthetic").touch()
            test(workspace)
        print("PASS", test.__name__)
    burst_recovery()
    print("PASS burst_recovery")
    mixed_heartbeat_refusals()
    reporting()
    print("PASS reporting")
    registration()
    print("PASS registration")
    registration_errors()
    print("PASS registration_errors")
    action_backoff()
    print("PASS action_backoff")
    live_removal()
    print("PASS live_removal")
    managed_group_repair()
    print("PASS managed_group_repair")
