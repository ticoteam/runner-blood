"""Synthetic protocol traces. No installed CLIs, accounts, files or network services."""
import json
import pathlib
import subprocess
import sys
import tempfile


def inbound(**frame):
    return {"dir": "in", "frame": frame}


def outgoing(**frame):
    return {"dir": "out", "frame": frame}


def call(sequence, method, params):
    return outgoing(jsonrpc="2.0", id=sequence, method=method, params=params)


def check(harness, rows, expected, *, actions=None, prompts=("question",), closes=0, signals=0):
    spec = {"harness": harness, "turns": [
        {"prompt": text, "actions": (actions or []) if index == 0 else []} for index, text in enumerate(prompts)
    ]}
    expected_frames = [row["frame"] for row in rows if row["dir"] == "out"]
    body = json.dumps({"input": spec, "transcript": rows})
    with tempfile.TemporaryDirectory() as home:
        run = subprocess.run(
            [str(binary), "provider-replay"], input=body, text=True, capture_output=True,
            cwd=home, env={"HOME": home, "PATH": "/usr/bin:/bin"}, timeout=10,
        )
    assert run.returncode == 0, (harness, run.returncode)
    output = json.loads(run.stdout)
    assert output["turns"] == expected, (harness, "events", output["turns"])
    assert output["after"] == [], (harness, "late event")
    assert output["frames"] == expected_frames, (harness, "frames", output["frames"])
    assert output["closes"] == closes and output["signals"] == signals, (harness, "process controls")
    print("passed", harness, len(expected), "turn(s)", len(expected_frames), "frame(s)")


binary = pathlib.Path(sys.argv[1]).resolve(strict=True)
spawn = {"dir": "spawn"}
end = {"dir": "exit", "code": 0}
idle = {"kind": "status", "state": "idle"}
active = {"kind": "status", "state": "active"}
done = {"kind": "turn_completed", "status": "completed"}
chunk = {"type": "text", "text": "question"}
text = {"kind": "delta", "text": "hello", "delta_kind": "text"}
answer = {"kind": "message", "text": "hello", "final": True}

# A prompt goes only after both request acknowledgements. The init response
# below has no outbound payload to copy. Captured responses cannot drive output.
policy = {"approvalPolicy": {"granular": {
    "mcp_elicitations": True, "request_permissions": False, "rules": False,
    "sandbox_approval": False, "skill_approval": False,
}}, "approvalsReviewer": "user"}
codex_init = [
    spawn,
    call(1, "initialize", {
        "clientInfo": {"name": "tico-keeper", "title": "Tico keeper", "version": "0.1"},
        "capabilities": {"experimentalApi": True, "optOutNotificationMethods": ["turn/diff/updated"]},
    }),
    inbound(id=1, result={}),
    outgoing(jsonrpc="2.0", method="initialized", params={}),
    call(2, "thread/start", {**policy, "cwd": "<any>", "config": "<any>", "sandbox": "danger-full-access"}),
    inbound(id=2, result={"thread": {"id": "t"}}),
    call(3, "turn/start", {
        **policy, "threadId": "t", "input": [chunk], "cwd": "<any>", "summary": "auto",
        "sandboxPolicy": {"type": "dangerFullAccess"},
    }),
    inbound(id=3, result={"turn": {"id": "u"}}),
    inbound(method="turn/started", params={"threadId": "t", "turn": {"id": "u"}}),
]
route = {"thread_id": "t", "turn_id": "u"}
turn = {"threadId": "t", "turnId": "u"}
codex_active = {**route, **active, "tool_events": True}
codex_done = inbound(method="turn/completed", params={"threadId": "t", "turn": {"id": "u", "status": "completed"}})
codex_rows = [*codex_init,
    inbound(id="e", method="item/tool/requestUserInput", params={}),
    outgoing(jsonrpc="2.0", id="e", result={"answers": {}}),
    inbound(method="item/agentMessage/delta", params={**turn, "delta": "hello"}),
    inbound(method="item/completed", params={**turn, "item": {
        "type": "agentMessage", "id": "m", "text": "hello", "phase": "final_answer",
    }}),
    codex_done, codex_done, end,
]
codex_events = [[codex_active, {**route, "kind": "delta", "text": "hello"},
                 {**route, **answer, "item_id": "m"}, {**route, **done}]]
check("codex", codex_rows, codex_events)
wrong = list(codex_rows)
wrong[1] = call(1, "wrong", {})
try:
    check("codex", wrong, codex_events)
except AssertionError as error:
    assert error.args[0][1] == "frames"
else:
    raise AssertionError("frame mismatch undetected")
check("codex", [*codex_init,
    inbound(method="error", params={**turn, "willRetry": True, "error": {"message": "retrying"}}),
    {"dir": "tick", "now_ms": 600000},
    call(4, "turn/interrupt", turn), end,
], [[codex_active, {**route, "kind": "error", "error": "retrying", "limit": False},
     {**route, "kind": "turn_failed", "error": "retrying", "limit": False}]])

claude_start = {**active, "tool_events": True, "warm": False, "warm_miss": "not_reused"}


def user(content, **kwargs):
    return outgoing(type="user", uuid="<any>", message={
        "role": "user", "content": [{"type": "text", "text": content}],
    }, **kwargs)


claude_open = [spawn, user("question"), inbound(type="system", subtype="init", session_id="s")]
assistant = inbound(type="assistant", message={"id": "m", "content": [{"type": "text", "text": "hello"}]})
check("claude", [
    *claude_open, {"dir": "in", "line": "invalid"},
    inbound(type="stream_event", event={"type": "content_block_delta", "delta": {"type": "text_delta", "text": "hello"}}),
    user("change", priority="next"), assistant, assistant,
    inbound(type="result", subtype="success", stop_reason="end_turn", result="hello"),
    {"dir": "close"}, end, spawn, user("/compact"),
    inbound(type="system", subtype="compact_boundary"), inbound(type="result", subtype="success"),
    {"dir": "close"}, end,
], [[claude_start, text, {"act": "steer", "ok": True}, {**answer, "final": False, "item_id": "m"},
     answer, {**done, "stop_reason": "end_turn"}, idle], [claude_start, {**done, "stop_reason": None}, idle]],
    actions=[{"after_events": 2, "steer": "change"}], prompts=("question", "/compact"), closes=2)

check("claude", [
    *claude_open, outgoing(type="control_request", request_id="<any>", request={"subtype": "interrupt", "cancel_queued": True}),
    {"dir": "exit", "code": -15},
], [[claude_start, {"act": "interrupt", "ok": True}, {**done, "status": "interrupted"}, idle]],
    actions=[{"after_events": 1, "interrupt": True}], closes=1)

pi_open = [spawn, outgoing(type="prompt", id="1", message="question"),
           inbound(type="response", command="prompt", id="1", success=True)]
check("pi", [
    *pi_open,
    inbound(type="message_update", assistantMessageEvent={"type": "text_delta", "delta": "hello"}),
    inbound(type="message_end", message={"role": "assistant", "content": [{"type": "text", "text": "hello"}],
            "usage": {"input": 10, "cacheRead": 3, "cacheWrite": 1, "output": 2, "totalTokens": 16}}),
    inbound(type="agent_end"), inbound(type="agent_settled"), end,
], [[active, text, {"kind": "tokens", "input": 10, "output": 2, "total": 16, "usage": {
    "input": 14, "cached": 3, "cache_write": 1, "output": 2, "requests": [[11, 3, 2]],
}}, {**answer, "final": False}, answer, done, idle]])
check("pi", [
    *pi_open,
    inbound(type="extension_ui_request", method="confirm", id=15),
    outgoing(type="extension_ui_response", id=15, cancelled=True),
    inbound(type="error", error={"message": "429 Rate limit exceeded"}), inbound(type="agent_settled"), end,
], [[active, {"kind": "turn_failed", "error": "429 Rate limit exceeded", "limit": True}, idle]])

acp_open = [
    spawn, call(1, "initialize", {
        "protocolVersion": 1, "clientInfo": {"name": "tico", "title": "Tico", "version": "0.5.4"},
        "clientCapabilities": {"terminal": False, "fs": {"readTextFile": False, "writeTextFile": False}},
    }),
    inbound(id=1, result={"agentInfo": {"version": "1.5.0"}}),
    call(2, "authenticate", {"methodId": "oauth-personal"}), inbound(id=2, result={}),
    call(3, "session/new", {"cwd": ".", "mcpServers": []}), inbound(id=3, result={"sessionId": "s"}),
    call(4, "session/prompt", {"sessionId": "s", "prompt": [chunk]}),
]
update = {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "hello"}}
check("antigravity", [
    *acp_open, inbound(method="session/update", params={"sessionId": "other", "update": update}),
    inbound(id=13, method="session/request_permission", params={"sessionId": "s", "options": [
        {"kind": "allow_always", "optionId": "forever"}, {"kind": "allow_once", "optionId": "once"},
    ]}),
    outgoing(jsonrpc="2.0", id=13, result={"outcome": {"outcome": "selected", "optionId": "once"}}),
    inbound(method="session/update", params={"sessionId": "s", "update": update}),
    inbound(id=4, result={"stopReason": "end_turn", "usage": {"inputTokens": 20, "cachedReadTokens": 10, "outputTokens": 2}}), end,
], [[active, text, {"kind": "tokens", "input": 30, "cached": 10, "output": 2, "total": 32,
                    "usage": {"input": 30, "cached": 10, "output": 2}}, answer, done, idle]])
check("antigravity", [
    *acp_open, inbound(id=4, error={"message": "429 QUOTA_EXHAUSTED"}), end,
], [[active, {"kind": "turn_failed", "error": "429 QUOTA_EXHAUSTED", "limit": True, "class": "usage_limit",
              "code": "api_error_429", "retryable": True, "capacity": False}, idle]])
