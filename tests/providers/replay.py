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


def normalized_frame(harness, frame):
    frame = dict(frame)
    if harness == "claude":
        if "uuid" in frame:
            frame["uuid"] = "<any>"
        if frame["type"] == "control_request":
            frame["request_id"] = "<any>"
    elif harness == "codex":
        if frame.get("method") in ("thread/start", "thread/resume"):
            frame["params"] = {**frame["params"], "cwd": "<any>", "config": "<any>"}
        if frame.get("method") == "turn/start" and "cwd" in frame["params"]:
            frame["params"] = {**frame["params"], "cwd": "<any>"}
    return frame


def check(harness, rows, expected, *, actions=None, prompts=("question",), closes=0, signals=0, spec=None, after=None, strict=True):
    spec = spec or {"harness": harness, "turns": [
        {"prompt": text, "actions": (actions or []) if index == 0 else []} for index, text in enumerate(prompts)
    ]}
    expected_frames = [normalized_frame(harness, row["frame"]) for row in rows if row["dir"] == "out"]
    body = json.dumps({"input": spec, "transcript": rows})
    with tempfile.TemporaryDirectory() as home:
        run = subprocess.run(
            [str(binary), "provider-replay"], input=body, text=True, capture_output=True,
            cwd=home, env={"HOME": home, "PATH": "/usr/bin:/bin"}, timeout=10,
        )
    assert run.returncode == 0, (harness, run.returncode)
    output = json.loads(run.stdout)
    assert output["turns"] == expected, (harness, "events", output["turns"])
    assert output["after"] == (after or []), (harness, "late event", output["after"])
    assert output["frames"] == expected_frames, (harness, "frames", output["frames"])
    if strict:
        boundaries = []
        processes = []
        process = 0
        controls = []
        seen = 0
        for row in rows:
            if row["dir"] == "spawn":
                process += 1
            if row["dir"] in ("in", "tick"):
                seen += 1
            if row["dir"] == "out":
                boundaries.append(seen)
                processes.append(process)
            if row["dir"] in ("close", "signal"):
                controls.append((row.get("signal", "close"), seen))
        assert output["offsets"] == boundaries, (harness, "order", output["offsets"])
        assert output["processes"] == processes and output["writes_after_close"] == 0
        if controls:
            assert list(zip(output["controls"], output["control_offsets"], strict=True)) == controls, (harness, "controls")
        if harness == "claude":
            written = {r["frame"]["uuid"] for r in rows if r["dir"] == "out" and "uuid" in r["frame"]}
            echoes = [r["frame"] for r in rows if r["dir"] == "in" and r.get("frame", {}).get("isReplay")]
            by_order = any(f.get("uuid") not in written for f in echoes
                           if f.get("type") == "user" and not f.get("parent_tool_use_id"))
            assert output["echo_by_order"] == by_order, (harness, "echo identity", output["echo_by_order"])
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
     {**route, "kind": "turn_failed", "error": "retrying (still retrying 10 minutes after the first notice, so this turn was ended)", "limit": False}]])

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
    user("change", priority="next"), inbound(type="user", isReplay=True, uuid="<any>"), assistant, assistant,
    inbound(type="result", subtype="success", stop_reason="end_turn", result="hello",
            total_cost_usd=0.0, modelUsage={"test": {"inputTokens": 0}}),
    {"dir": "close"}, end, spawn, user("/compact"),
    inbound(type="system", subtype="compact_boundary"),
    inbound(type="result", subtype="success", total_cost_usd=1.0, modelUsage={"test": {"inputTokens": 23}}),
    {"dir": "close"}, end,
], [[claude_start, text, {"act": "steer", "ok": True}, {**answer, "final": False, "item_id": "m"},
     answer, {**done, "stop_reason": "end_turn"}, idle], [claude_start, {**done, "stop_reason": None}, idle]],
    actions=[{"after_events": 2, "steer": "change"}], prompts=("question", "/compact"), closes=2)

check("claude", [
    *claude_open[:2], outgoing(type="control_request", request_id="<any>", request={"subtype": "interrupt", "cancel_queued": True}),
    claude_open[2],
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

gateway_errors = {
    "cap_reached": (429, "Gateway cap reached: this gateway key has used its monthly spend limit"),
    "out_of_credit": (429, "Tico models are paused: this company is out of credit. Your bots use their other models until credit is added"),
    "rate_limited": (429, "Tico AI Gateway: rate limited; retrying after the Gateway's requested wait"),
    "revoked_key": (401, "Tico AI Gateway: key not recognised"),
    "unknown_key": (401, "Tico AI Gateway: key not recognised"),
    "no_route": (502, "Tico AI Gateway: no Tico route for this request"),
    "upstream_unavailable": (503, "Tico AI Gateway is unavailable, try again"),
    "unknown_model": (400, "Tico AI Gateway: this model isn't offered. Choose another in the agent's Model controls"),
    "upstream_refused": (400, "Tico AI Gateway refused the request as sent: unsupported choice"),
    "unsupported_field": (400, "Tico AI Gateway refused the request as sent: unsupported choice"),
    "bad_request": (400, "Tico AI Gateway refused the request as sent: unsupported choice"),
}
for code, (status, explanation) in gateway_errors.items():
    refusal = {"code": code, "message": "unsupported choice"}
    if status == 401:
        refusal = {"error": refusal}
    reason = f"{status}: " + json.dumps(refusal)
    expected = {"kind": "turn_failed", "limit": status == 429, "error": f"{explanation} ({code})"}
    if status in (401, 429):
        expected["class"] = "permission_error" if status == 401 else "usage_limit"
        expected["code"] = f"api_error_{status}"
    if status == 401:
        expected["error"] = f"{explanation} (api key invalid: {code})"
    check("pi", [*pi_open, inbound(type="message_end", message={
        "role": "assistant", "provider": "tico", "stopReason": "error", "content": [],
        "usage": {"input": 0, "output": 0, "totalTokens": 0}, "errorMessage": reason,
    }), inbound(type="agent_settled"), end], [[active, expected, idle]])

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


# The delayed settlement belongs to an earlier prompt. The extension dialog
# has to be answered on this process before the summary arrives.
check("pi", [
    spawn, outgoing(type="compact", id="1"),
    inbound(type="response", id="1", success=True, command="compact", data={"disposition": "handled"}),
    inbound(type="agent_settled"), inbound(type="extension_ui_request", method="editor", id="dialog"),
    outgoing(type="extension_ui_response", id="dialog", cancelled=True),
    inbound(type="compaction_end", reason="manual", result={
        "summary": "hidden", "estimatedTokensAfter": 14, "usage": {"input": 5, "output": 1},
    }), end,
], [[active, {"kind": "tokens", "input": 5, "output": 1, "total": 6, "usage": {
    "input": 5, "cached": 0, "cache_write": 0, "output": 1, "requests": [[5, 0, 1]],
}}, done, idle]], prompts=("/compact",))
check("pi", [
    *pi_open, inbound(type="queue_update", steering=["extra"], followUp=["later"]),
    inbound(type="agent_end"), inbound(type="agent_settled"),
    outgoing(type="clear_queue"), outgoing(type="prompt", id="2", message="extra\n\nlater"),
    inbound(type="response", id="2", command="prompt", success=True),
    inbound(type="message_update", assistantMessageEvent={"type": "text_delta", "delta": "hello"},
            usage={"inputTokens": 8, "outputTokens": 1}),
    inbound(type="turn_end", message={"role": "assistant", "content": "hello"}),
    inbound(type="agent_settled"), end,
], [[active, text, {"kind": "tokens", "input": 8, "output": 1, "total": 9}, answer, done, idle]])
check("pi", [
    *pi_open, inbound(type="message_end", message={"role": "assistant", "provider": "tico", "content": []}),
    inbound(type="error", error={"message": '429: {"code":"cap_reached"}'}),
    inbound(type="agent_settled"), end,
], [[active, {"kind": "turn_failed", "limit": True, "class": "usage_limit", "code": "api_error_429",
              "error": gateway_errors["cap_reached"][1] + " (cap_reached)"}, idle]])


def acp_update(session="s", **event):
    return inbound(method="session/update", params={"sessionId": session, "update": event})


def acp_chunk(value, session="s"):
    return acp_update(session, sessionUpdate="agent_message_chunk", content={"type": "text", "text": value})


acp_terminal = inbound(id=4, result={"stopReason": "end_turn"})
notice = "⚠ Weekly quota reached. Resets in 2h."
check("antigravity", [
    *acp_open, acp_chunk(notice), acp_chunk("\n"), acp_chunk("Quoted text."), acp_terminal, end,
], [[active, {**text, "text": notice + "\n"}, {**text, "text": "Quoted text."},
     {**answer, "text": notice + "\nQuoted text."}, done, idle]])
for reply, why in (
    (None, "Antigravity answered the prompt with no result"),
    ({"stopReason": "max_tokens"}, "Antigravity stopped: the answer reached the model's output token limit"),
    ({"stopReason": "max_turn_requests"}, "Antigravity stopped: the turn reached its limit of model requests"),
):
    check("antigravity", [
        *acp_open, acp_chunk("hello"), inbound(id=4, result=reply), end,
    ], [[active, text, {"kind": "turn_failed", "error": why, "limit": False}, idle]])
tool_update = acp_update(sessionUpdate="tool_call_update", toolCallId="saved", status="completed")
check("antigravity", [
    *acp_open, tool_update, tool_update, inbound(id=4, result={"stopReason": "refusal"}), end,
], [[active, {"kind": "tool", "tool": "tool", "status": "started", "item_id": "saved"},
     {"kind": "turn_failed", "limit": True, "class": "usage_limit", "code": "api_error_429",
      "capacity": False, "retryable": True,
      "error": "Antigravity usage limit: you have reached your Antigravity quota for this period (QUOTA_EXHAUSTED)"}, idle]])

legacy = {"id": "model", "currentValue": "old", "options": [
    {"group": "synthetic", "options": [{"value": "gemini-4-neon-low"}]}]}
check("antigravity", [
    *acp_open[:-2], inbound(id=3, result={"sessionId": "ABC", "configOptions": [legacy]}),
    call(4, "session/set_config_option", {"sessionId": "ABC", "configId": "model", "value": "gemini-4-neon-low"}),
    inbound(id=4, result={"configOptions": [{**legacy, "currentValue": "gemini-4-neon-low"}]}),
    call(5, "session/prompt", {"sessionId": "ABC", "prompt": [chunk]}),
    acp_chunk("discard", "abc"), acp_chunk("hello", "ABC"), inbound(id=5, result={"stopReason": "end_turn"}), end,
], [[active, text, answer, done, idle]], spec={"harness": "antigravity", "effort": "low",
                                              "turns": [{"prompt": "question"}]})

# Late replies to the old resume cannot bind a new prompt to stale input.
resume_spec = {"harness": "antigravity", "session_id": "previous", "turns": [{"prompt": "question"}]}
resume_open = [
    *acp_open[:2], inbound(id=1, result={"agentCapabilities": {"sessionCapabilities": {"resume": {}}}}),
    *acp_open[3:5], call(3, "session/resume", {"sessionId": "previous", "cwd": ".", "mcpServers": []}),
]
check("antigravity", [
    *resume_open, {"dir": "tick", "now_ms": 89999}, {"dir": "tick", "now_ms": 90000},
    call(4, "session/new", {"cwd": ".", "mcpServers": []}),
    inbound(id=3, result={"sessionId": "previous"}), inbound(id=4, result={"sessionId": "s"}),
    call(5, "session/prompt", {"sessionId": "s", "prompt": [chunk]}),
    acp_chunk("wrong", "previous"), acp_chunk("hello"), inbound(id=5, result={"stopReason": "end_turn"}), end,
], [[active, text, answer, done, idle]], spec=resume_spec)
check("antigravity", [
    *resume_open, inbound(id=3, error={"code": 403, "message": "Permission denied"}), end,
], [[active, {"kind": "turn_failed", "error": "Permission denied", "limit": False}, idle]], spec=resume_spec)

# Cover the recorded failure families with newly authored synthetic frames.
for number, info, classification, reason in [
    (401, "unauthorized", "permission_error", "401 Unauthorized"),
    (429, "usageLimitExceeded", "usage_limit", "Quota exceeded"),
]:
    err = {"message": "stream error", "additionalDetails": reason, "codexErrorInfo": info}
    check("codex", [*codex_init,
          inbound(method="thread/status/changed", params={"threadId": "t", "status": {"type": "systemError"}}),
          inbound(method="turn/completed", params={"threadId": "t", "turn": {
              "id": "u", "status": "failed", "error": err}}), end,
          ], [[codex_active, {"kind": "status", "thread_id": "t", "turn_id": None, "state": "systemError"},
               {**route, "kind": "turn_failed", "error": reason, "limit": number == 429,
                "code": f"api_error_{number}", "class": classification}]])

check("claude", [*claude_open, inbound(type="result", subtype="error", is_error=True,
                                      result="Failed to authenticate"), end],
      [[claude_start, {"kind": "turn_failed", "error": "Failed to authenticate", "limit": False,
                       "auth_retry": False, "auth_rejected": True, "class": "permission_error",
                       "code": "authentication_failed", "retryable": False}, idle]], closes=1)

check("claude", [*claude_open, inbound(type="rate_limit_event", rate_limit_info={
    "status": "rejected", "rateLimitType": "five_hour", "resetsAt": 1760000000,
}), inbound(type="result", subtype="error", is_error=True, result="usage limit"), end], [[
    claude_start,
    {"kind": "rate_limits", "status": "rejected", "used_percent": None, "window_minutes": 300,
     "resets_at": "2025-10-09T08:53:20+00:00"},
    {"kind": "turn_failed", "error": "usage limit", "limit": True, "auth_retry": False,
     "code": "api_error_429", "class": "usage_limit", "retryable": True}, idle,
]], closes=1)

fallback_prompt = "[Historical message past from human:reader at T]\n  favorite color is green\n\nWhat color?"
success = inbound(type="result", subtype="success", stop_reason="end_turn", result="hello")
check("claude", [spawn, user(fallback_prompt), assistant, success, end],
      [[claude_start, {**answer, "item_id": "m", "final": False}, answer, {**done, "stop_reason": "end_turn"}, idle]],
      prompts=(fallback_prompt,), closes=1)

shell = {"kind": "tool", "tool": "Bash", "item_id": "c", "parent_id": None, "background": True}
check("claude", [*claude_open, inbound(type="assistant", message={
    "id": "launch", "content": [{"type": "tool_use", "id": "c", "name": "Bash",
                                 "input": {"command": "sleep 1", "run_in_background": True}}]}),
    user("change", priority="next"), inbound(type="result", subtype="success", result="in progress"),
    inbound(type="user", isReplay=True, uuid="<any>"),
    inbound(type="system", subtype="task_notification", tool_use_id="c", status="completed"),
    success, end], [[claude_start, {**shell, "status": "started", "summary": "sleep", "outside_actions": [],
                                  "reads_only": False}, {"act": "steer", "ok": True},
                     {**shell, "status": "completed"}, answer, {**done, "stop_reason": "end_turn"}, idle]],
    actions=[{"after_events": 2, "steer": "change"}], closes=1)

agent = {"kind": "tool", "tool": "Agent", "item_id": "a", "parent_id": None}
metadata = {"id": "a", "parent_id": None, "type": "helper", "model": None}
usage = {"tool_uses": 1, "duration_ms": 15}
check("claude", [*claude_open, inbound(type="assistant", message={
    "id": "launch", "content": [{"type": "tool_use", "id": "a", "name": "Agent",
                                 "input": {"subagent_type": "helper"}}]}),
    inbound(type="assistant", parent_tool_use_id="a", message={"id": "child", "content": [chunk]}),
    inbound(type="system", subtype="task_notification", tool_use_id="a", status="completed", usage=usage),
    success, end], [[claude_start, {**agent, "summary": "", "status": "started",
                                    "subagent": {**metadata, "status": "started"}},
                     {**agent, "status": "completed", "subagent": {**metadata, **usage, "status": "completed"}},
                     answer, {**done, "stop_reason": "end_turn"}, idle]], closes=1)

check("pi", [
    *pi_open,
    inbound(type="message_end", message={"role": "assistant", "content": "part", "stopReason": "error",
                                        "provider": "tico", "errorMessage": "timeout"}),
    inbound(type="turn_end", message={"role": "assistant", "content": "part"}), inbound(type="agent_settled"), end,
], [[active, *[{"kind": "message", "text": "part\n\n(The Tico AI Gateway cut this reply off: timeout)", "final": final}
               for final in (False, True)], done, idle]])

note = ("Antigravity asked a question during the run that no one could answer, so it was cancelled: "
        "Choose (choices: A, B). Ask it on the task to get an answer.")
check("antigravity", [*acp_open, inbound(id=15, method="session/request_permission", params={
    "sessionId": "s", "toolCall": {"toolCallId": "interaction_2", "title": "Choose"},
    "options": [{"kind": "allow_once", "optionId": "a", "name": "A"},
                {"kind": "allow_always", "optionId": "b", "name": "B"}]}),
    outgoing(jsonrpc="2.0", id=15, result={"outcome": {"outcome": "cancelled"}}),
    inbound(id=4, result={"stopReason": "end_turn"}), end,
], [[active, {**text, "text": "\n\n" + note}, {**answer, "text": note}, done, idle]])


# Standalone synthetic fixtures follow the three-file contract. Compare each
# outbound frame's location between incoming records in addition to contents.
trace_root = pathlib.Path(__file__).with_name("traces")
scenarios = {
    "claude": ["auth-expired", "compaction", "fallback-replay", "interrupt-mid-tool", "steer-during-background",
               "steer-mid-turn", "subagent", "turn"],
    "codex": ["auth-rejected", "limit-notice"],
}
directories = [trace_root / host / "replay" / name for host in scenarios for name in scenarios[host]]
assert set(directories) == set(trace_root.glob("*/replay/*"))
for root in [trace_root / "codex-control", trace_root / "claude-control", *directories]:
    spec = json.loads((root / "input.json").read_text())
    assert not spec["source"]["real"]
    rows = [json.loads(line) for line in (root / "transcript.ndjson").read_text().splitlines()]
    result = json.loads((root / "output.json").read_text())
    opts = dict(spec=spec, after=result["after"], strict=True,
                closes=sum(r["dir"] == "close" for r in rows), signals=sum(r["dir"] == "signal" for r in rows))
    print("synthetic", root.relative_to(trace_root), flush=True)
    check(spec["harness"], rows, result["turns"], **opts)
    displaced = list(rows)
    i = next(i for i, row in enumerate(rows) if row["dir"] == "out" and rows[i + 1]["dir"] == "in")
    displaced[i:i+2] = [rows[i+1], rows[i]]
    try:
        check(spec["harness"], displaced, result["turns"], **opts)
    except AssertionError as error:
        assert error.args[0][1] == "order"
    else:
        raise AssertionError("early input was not detected")


# Independent foreground controls. The interrupt arrives before the command
# finishes. Steering during the command must preserve the model's later output.
tool = {"kind": "tool", "item_id": "tool", "parent_id": None, "status": "started", "summary": "cat",
        "reads_only": True, "outside_actions": []}
foreground = inbound(type="assistant", message={"id": "launch", "content": [
    {"type": "tool_use", "id": "tool", "name": "Bash", "input": {"command": "cat synthetic-result"}},
]})
interrupt = outgoing(type="control_request", request_id="<any>", request={"subtype": "interrupt", "cancel_queued": True})
stop = {"act": "interrupt", "ok": True}
steered = {"act": "steer", "ok": True}
check("claude", [*claude_open, foreground, interrupt, inbound(type="result", subtype="success"),
                 {"dir": "close"}, end], [[
    claude_start, {**tool, "tool": "Bash"}, stop, {**done, "status": "interrupted"}, idle,
]], actions=[{"after_events": 2, "interrupt": True}], closes=1, strict=True)
result_block = inbound(type="user", message={"content": [
    {"type": "tool_result", "tool_use_id": "tool", "content": "SYNTHETIC-17"},
]})
after_command = inbound(type="assistant", message={"id": "report", "content": [
    {"type": "text", "text": "SYNTHETIC-17"},
]})
check("claude", [*claude_open, foreground, user("quote the result", priority="next"), result_block,
                 inbound(type="user", isReplay=True, uuid="<any>"), after_command,
                 inbound(type="result", subtype="success", result="SYNTHETIC-17", stop_reason="end_turn"), end], [[
    claude_start, {**tool, "tool": "Bash"}, steered,
    {"kind": "tool", "tool": "Bash", "item_id": "tool", "parent_id": None, "status": "completed"},
    {"kind": "message", "text": "SYNTHETIC-17", "final": False, "item_id": "report"},
    {"kind": "message", "text": "SYNTHETIC-17", "final": True}, {**done, "stop_reason": "end_turn"}, idle,
]], actions=[{"after_events": 2, "steer": "quote the result"}], closes=1, strict=True)
running = inbound(method="item/started", params={**turn, "item": {
    "type": "commandExecution", "id": "tool", "command": "cat synthetic-note",
}})
cancelled = inbound(method="turn/completed", params={"threadId": "t", "turn": {"id": "u", "status": "interrupted"}})
settle = "thread/backgroundTerminals/list"
lost_shell = {**route, **tool, "tool": "shell", "status": "interrupted"}
del lost_shell["summary"]
check("codex", [*codex_init, running, call(4, "turn/interrupt", turn), inbound(id=4, result={}), cancelled,
                call(5, settle, {"threadId": "t"}), inbound(id=5, result={"data": []}), end], [[
    codex_active, {**route, **tool, "tool": "shell"}, stop, lost_shell, {**route, **done, "status": "interrupted"},
]], actions=[{"after_events": 2, "interrupt": True}], strict=True)
check("codex", [*codex_init, running, codex_done, call(4, settle, {"threadId": "t"}),
                inbound(id=4, result={"data": [], "nextCursor": "rest"}),
                call(5, settle, {"threadId": "t", "cursor": "rest"}),
                inbound(id=5, result={"data": [{"processId": "live"}]}), end], [[
    codex_active, {**route, **tool, "tool": "shell"}, {**route, **done},
]], strict=True)
steer_call = call(4, "turn/steer", {"threadId": "t", "expectedTurnId": "u", "clientUserMessageId": "replay-steer",
                                     "input": [{"type": "text", "text": "late"}]})
check("codex", [*codex_init, steer_call, inbound(id=4, error={"message": "no active turn to steer"}), codex_done, end], [[
    codex_active, {"act": "steer", "ok": False}, {**route, **done},
]], actions=[{"after_events": 1, "steer": "late"}], strict=True)
