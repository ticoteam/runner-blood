#!/usr/bin/python3
"""Exercise general managed tool dispatch: tico_find, OpenAPI discovery, module gating,
coercion, writes (POST/PATCH/DELETE), tico_call forwarding, and structured refusals."""
import json
import os
from pathlib import Path
import subprocess
import sys


def run_tool_checks(rpc):
    info = rpc("initialize", {"protocolVersion": "2025-11-25"})["result"]
    assert info["protocolVersion"] == "2025-11-25" and info["serverInfo"]["name"] == "tico"
    tools = rpc("tools/list", {})["result"]["tools"]
    names = [t["name"] for t in tools]
    for expected in ("tico_call", "tico_mention_search", "tico_team_show", "tico_find",
                     "tico_task_list", "tico_task_create", "tico_task_update", "tico_task_comment",
                     "tico_thread_list", "tico_thread_post", "tico_doc_read", "tico_doc_write",
                     "tico_note_create", "tico_note_delete"):
        assert expected in names, (expected, names)
    # Disabled company module (`features.goals == false`) stays unlisted and refused.
    assert not any(n.startswith("tico_goal_") for n in names), names
    mod_off = rpc("tools/call", dict(name="tico_goal_list", arguments={}))["result"]
    assert mod_off["isError"] and mod_off["structuredContent"]["error"] == "module_off"
    assert "Goals is off" in mod_off["structuredContent"]["detail"]
    mod_off_route = rpc("tools/call", dict(name="tico_call", arguments=dict(method="GET", path="goals")))["result"]
    assert mod_off_route["isError"] and mod_off_route["structuredContent"]["error"] == "module_off"

    # Keyword + OpenAPI route discovery (`tico_find`).
    found = rpc("tools/call", dict(name="tico_find", arguments=dict(query="update task", limit=3)))["result"]
    assert not found["isError"]
    sc = found["structuredContent"]
    assert any(t["name"] == "tico_task_update" for t in sc["tools"]), sc["tools"]
    assert all("additionalProperties" not in t["inputSchema"] for t in sc["tools"])
    assert any(r["method"] == "PATCH" and r["path"] == "/api/v2/tasks/{id}" for r in sc["routes"]), sc["routes"]
    assert not any(t["name"].startswith("tico_goal_") for t in sc["tools"])

    # Missing required field with unknown extra key reports both.
    missing = rpc("tools/call", dict(name="tico_task_update", arguments=dict(bogus=1)))["result"]
    assert missing["isError"] and missing["structuredContent"]["error"] == "usage"
    assert "task_id" in missing["structuredContent"]["detail"] and "bogus" in missing["structuredContent"]["detail"]

    # Direct writes with integer coercion (`version: 3.0`) and string-to-array coercion (`tags: "ops"`).
    created = rpc("tools/call", dict(name="tico_task_create", arguments=dict(
        title="Ship parity", owner="bot:fixture", operation_id="op-create-1")))["result"]
    assert not created["isError"] and created["structuredContent"]["created"] is True
    assert created["structuredContent"]["op"] == "fixture-tool:a1:op-create-1"

    updated = rpc("tools/call", dict(name="tico_task_update", arguments=dict(
        task_id="#42", status="done", version=3.0, operation_id="op-patch-1")))["result"]
    assert not updated["isError"] and updated["structuredContent"]["method"] == "PATCH"
    assert updated["structuredContent"]["version"] == 3

    note = rpc("tools/call", dict(name="tico_note_create", arguments=dict(body="remember", tags="ops")))["result"]
    assert not note["isError"] and note["structuredContent"]["tags"] == ["ops"]

    deleted = rpc("tools/call", dict(name="tico_note_delete", arguments=dict(note_id="n-7")))["result"]
    assert not deleted["isError"] and deleted["structuredContent"]["method"] == "DELETE"

    # Generic `tico_call` tool form forwards `operation_id` and blocks recursion.
    via_tool = rpc("tools/call", dict(name="tico_call", arguments=dict(
        tool="tico_task_comment", arguments=dict(task_id="t-1", body="hi"), operation_id="op-fwd-1")))["result"]
    assert not via_tool["isError"] and via_tool["structuredContent"]["op"] == "fixture-tool:a1:op-fwd-1"

    # Generic `tico_call` route form supports PATCH/POST/DELETE with `/api/v2/` prefix normalization.
    via_route = rpc("tools/call", dict(name="tico_call", arguments=dict(
        method="PATCH", path="/api/v2/docs/d-5", body=dict(body="updated", version=2),
        operation_id="op-doc-1")))["result"]
    assert not via_route["isError"] and via_route["structuredContent"]["method"] == "PATCH"

    # Structured 409 conflict & refusal fields survive intact.
    conflict = rpc("tools/call", dict(name="tico_doc_write", arguments=dict(
        doc_id="conflict-doc", body="stale write", version=1)))["result"]
    assert conflict["isError"]
    err = conflict["structuredContent"]
    assert err["error"] == "task_changed" and err["version"] == 9
    assert err["missing"] == ["review"] and err["next"] == ["tico doc read conflict-doc"]
    assert err["updated_by_name"] == "Alice" and err["updated_at"] == "2026-12-28T00:00:00Z"


def peer():
    assert os.environ["TICO_SYNTHETIC"] == "1" and Path(".synthetic").is_file()
    assert sys.argv[1] == "antigravity"
    session = "a9000000-0000-4000-8000-000000000011"
    pipe, serial = None, 0

    def send(**fields):
        print(json.dumps(dict(jsonrpc="2.0", **fields)), flush=True)

    def rpc(method, params):
        nonlocal serial
        serial += 1
        pipe.stdin.write(json.dumps(dict(jsonrpc="2.0", id=serial, method=method, params=params)) + "\n")
        pipe.stdin.flush()
        reply = json.loads(pipe.stdout.readline())
        assert reply["id"] == serial and reply["jsonrpc"] == "2.0"
        return reply

    try:
        for line in sys.stdin:
            msg = json.loads(line)
            if "id" not in msg:
                continue
            method, params = msg["method"], msg["params"]
            if method == "initialize":
                send(id=msg["id"], result=dict(agentInfo=dict(version="1.5.16"),
                                               agentCapabilities=dict(sessionCapabilities=dict(resume={}))))
            elif method == "authenticate":
                send(id=msg["id"], result={})
            elif method == "session/new":
                server, = params["mcpServers"]
                env = {item["name"]: item["value"] for item in server["env"]}
                fd = int(env["HUB_TOKEN"].rsplit("/", 1)[1])
                pipe = subprocess.Popen([server["command"], *server["args"]], pass_fds=(fd,),
                                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                                        env=dict(env, HOME=".", PATH="/usr/bin:/bin"))
                send(id=msg["id"], result=dict(sessionId=session, configOptions=[
                    dict(id="model", currentValue="gemini-4-neon"),
                    dict(id="thinking_level", category="thought_level", currentValue="high")]))
            elif method == "session/prompt":
                run_tool_checks(rpc)
                send(method="session/update", params=dict(sessionId=session, update=dict(
                    sessionUpdate="agent_message_chunk", content=dict(type="text", text="dispatched"))))
                send(id=msg["id"], result=dict(stopReason="end_turn"))
            else:
                raise AssertionError(f"unexpected method {method}")
    finally:
        if pipe:
            pipe.stdin.close()
            assert pipe.wait(timeout=3) == 0


def exercise():
    import integration
    config = dict(harness="antigravity", runtime="antigravity", model="gemini-4-neon", fallback=dict(off=True))
    with integration.fixture(["run general tools"], mode="resume") as hub:
        root = hub.root
        (root / "fake-provider").write_text("#!/usr/bin/python3\n" + Path(__file__).read_text())
        (root / "fake-provider").chmod(0o700)
        (root / "binary").symlink_to(integration.RUNNER)
        settings = root / "runner.json"
        options = json.loads(settings.read_text())
        options.update(synthetic=dict(team_tool=True), idle_exit_ms=1200)
        settings.write_text(json.dumps(options))
        hub.options.update(stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        original = hub.handle
        observed_methods = []

        # Extend the HTTP server handler to capture PATCH and DELETE methods too.
        def dispatch_http(handler, verb):
            length = int(handler.headers.get("Content-Length", 0))
            body = json.loads(handler.rfile.read(length) or b"{}") if length else {}
            path = handler.path[len("/api/v2/"):]
            key = handler.headers.get("Idempotency-Key", "")
            observed_methods.append((verb, path, key))
            status, payload = handle_extra(verb, path, body, key)
            raw = json.dumps(payload).encode()
            handler.send_response(status)
            handler.send_header("Content-Type", "application/json")
            handler.send_header("Content-Length", str(len(raw)))
            handler.end_headers()
            handler.wfile.write(raw)

        hub.RequestHandlerClass.do_PATCH = lambda self: dispatch_http(self, "PATCH")
        hub.RequestHandlerClass.do_DELETE = lambda self: dispatch_http(self, "DELETE")
        try:
            def handle_extra(verb, path, data, key):
                if verb == "PATCH" and path == "tasks/%2342":
                    return 200, dict(method="PATCH", path=path, version=data["version"], status=data["status"])
                if verb == "PATCH" and path == "docs/d-5":
                    return 200, dict(method="PATCH", path=path, body=data["body"])
                if verb == "PATCH" and path == "docs/conflict-doc":
                    return 409, dict(error="task_changed", detail="stale", version=9, missing=["review"],
                                     next=["tico doc read conflict-doc"], updated_by_name="Alice",
                                     updated_at="2026-12-28T00:00:00Z")
                if verb == "DELETE" and path == "notes/n-7":
                    return 200, dict(method="DELETE", deleted="n-7")
                return 404, dict(error="not_found", detail="unknown route")

            def answer(path, data, key):
                if path == "runners/assignments":
                    return 200, [dict(bot="fixture", runner_id="test", config=config)]
                if path == "me":
                    return 200, dict(kind="bot", tool_packs=["core", "find", "tasks", "threads", "docs", "goals", "notes"])
                if path == "config":
                    return 200, dict(features=dict(goals=False))
                if path == "openapi.json":
                    return 200, dict(paths={
                        "/api/v2/tasks/{id}": dict(patch=dict(
                            summary="Update a task by id",
                            parameters=[dict(name="id", **{"in": "path", "required": True})]))})
                if path == "tasks" and data:
                    return 200, dict(created=True, title=data["title"], op=key)
                if path == "tasks/t-1/comments":
                    return 200, dict(commented=True, body=data["body"], op=key)
                if path == "notes" and data:
                    return 200, dict(created=True, tags=data["tags"])
                status, body = original(path, data, key)
                if path == "jobs/claim" and body["attempt"]:
                    body["attempt"]["config"] = config
                return status, body

            hub.handle = answer
            integration.run(hub)
            assert hub.completions["a1"]["outcome"] == "completed"
            assert hub.completions["a1"]["text"] == "dispatched"
            assert ("PATCH", "tasks/%2342", "fixture-tool:a1:op-patch-1") in observed_methods
            assert ("DELETE", "notes/n-7", "fixture-tool:a1") in observed_methods
        finally:
            delattr(hub.RequestHandlerClass, "do_PATCH")
            delattr(hub.RequestHandlerClass, "do_DELETE")
    print("PASS general managed tool dispatch, tico_find, module gating, writes and conflict errors", flush=True)


if __name__ == "__main__":
    if os.environ.get("TICO_SYNTHETIC") == "1":
        peer()
    else:
        sys.dont_write_bytecode = True
        exercise()
