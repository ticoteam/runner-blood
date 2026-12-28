#!/usr/bin/python3
"""A disposable Pi process exercises turn boundaries through the managed runner."""
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import sys

sys.dont_write_bytecode = True
NOTE = "synthetic-pipeline-guidance"
CASES = ("pi-metered", "pi-unmetered", "pi-refresh", "pi-threshold", "pi-summary",
         "pi-tool", "pi-delta", "pi-answer", "pi-crash", "pi-recovered", "pi-credit", "pi-cap")


def fake_pi():
    assert os.environ["TICO_SYNTHETIC"] == "1" and Path(".synthetic").is_file()
    assert sys.argv[1:4] == ["pi", "--mode", "rpc"]
    session = sys.argv[sys.argv.index("--session-id") + 1]
    assert session.startswith("local-")

    def send(**frame):
        print(json.dumps(frame), flush=True)

    def observe(label, full=False):
        with open("pi-lifecycle", "a") as log:
            print(os.getpid(), session, label, int(full), file=log)

    observe("spawn")
    for line in sys.stdin:
        row = json.loads(line)
        assert row["type"] == "prompt"
        message = row["message"]
        case, = [name for name in CASES if name in message]
        observe(case, NOTE in message)
        send(type="response", id=row["id"], command="prompt", success=True)
        if case == "pi-crash":
            os._exit(3)
        send(type="agent_start")
        if case in ("pi-credit", "pi-cap"):
            assert sys.argv[2:10] == ["--mode", "rpc", "--provider", "tico",
                                      "--model", "tico-medium-1.0", "--thinking", "high"]
            directory = Path(os.environ["PI_CODING_AGENT_DIR"])
            settings = json.loads((directory / "settings.json").read_text())
            assert settings["retry"]["enabled"] is False
            assert settings["shellCommandPrefix"] == "unset TICOAI_GATEWAY_KEY"
            models = json.loads((directory / "models.json").read_text())["providers"]["tico"]
            assert models["api"] == "openai-completions" and models["apiKey"] == "$TICOAI_GATEWAY_KEY"
            assert models["baseUrl"] == os.environ["HUB_API_URL"] + "/v1/gateway"
            code = "out_of_credit" if case == "pi-credit" else "cap_reached"
            error = "429: " + json.dumps({"code": code, "type": "insufficient_quota"})
            send(type="message_end", message={"role": "assistant", "provider": "tico", "content": [],
                 "stopReason": "error", "errorMessage": error, "usage": {"input": 0, "output": 0, "totalTokens": 0}})
            send(type="turn_end", message={"role": "assistant", "content": []})
        elif case == "pi-threshold":
            send(type="compaction_start", reason="threshold")
            send(type="compaction_end", reason="threshold", aborted=False, willRetry=False,
                 result={"summary": "shorter", "tokensBefore": 41000})
        elif case in ("pi-tool", "pi-delta"):
            send(type="message_update", assistantMessageEvent={"type": "text_delta", "delta": "unfinished"})
            if case == "pi-tool":
                send(type="message_end", message={"role": "assistant", "content": "planning"})
            send(type="tool_execution_start", toolName="read")
            send(type="tool_execution_end", toolName="read")
        else:
            output = {"role": "assistant", "content": [{"type": "text", "text": "answer"}]}
            if case != "pi-unmetered":
                output["usage"] = {"input": 120, "cacheRead": 40, "output": 9}
            send(type="message_end", message=output)
        send(type="agent_end")
        send(type="agent_settled")


if Path(__file__).name == "fake-provider":
    fake_pi()
    sys.exit(0)

import integration  # noqa: E402

integration.FAKE = Path(__file__)


def observe_processes(hub):
    return [line.split() for line in (hub.root / "pi-lifecycle").read_text().splitlines()]


def context_turns():
    with integration.fixture(CASES[:8], mode="resume") as hub:
        original = hub.handle

        def handle(path, data, key):
            status, body = original(path, data, key)
            if path == "jobs/claim" and body["attempt"]:
                attempt = body["attempt"]
                attempt["pipeline_notes"] = {"pipeline": NOTE}
                attempt["message"]["id"] = "m-" + attempt["id"]
            return status, body

        hub.handle = handle
        integration.run(hub)
        journal = observe_processes(hub)
        assert [row[2] for row in journal] == ["spawn", *CASES[:8]]
        assert len({row[0] for row in journal}) == 1
        assert {row[1] for row in journal} == set(hub.starts.values()) == {"local-a1"}
        # Only the immediately preceding measured turn permits omission.
        assert [int(row[3]) for row in journal[1:]] == [1, 0, 1, 0, 1, 0, 1, 1]
        # The checkpoint is persisted only once the hub accepts completion.
        with closing(sqlite3.connect(hub.root / "runner.sqlite")) as db:
            row = db.execute("SELECT message FROM session_cursors WHERE thread='context:local-a1'").fetchone()
            assert row == ("169",)
        for i in range(1, 9):
            result = hub.completions[f"a{i}"]
            assert result["outcome"] == "completed", i
            assert result["text"] == ("" if i in (4, 6, 7) else "answer"), i
            assert (result["tokens_in"], result["tokens_out"]) == ((160, 9) if i in (1, 3, 5, 8) else (0, 0))
        for aid in ("a6", "a7"):
            rows = list(hub.events[aid].values())
            assert any(r["kind"] == "delta" and r["payload"]["text"] == "unfinished" for r in rows)
            assert [r["payload"]["phase"] for r in rows if r["kind"] == "tool"] == [
                "tool_execution_start", "tool_execution_end"]
            messages = [r["payload"] for r in rows if r["kind"] == "message"]
            assert [m["text"] for m in messages] == (["planning"] if aid == "a6" else [])
            assert not any(m.get("final") for m in messages)


def after_exit():
    with integration.fixture(CASES[8:10], mode="resume") as hub:
        integration.run(hub)
        journal = observe_processes(hub)
        assert [row[2] for row in journal] == ["spawn", "pi-crash", "spawn", "pi-recovered"]
        assert journal[0][0] != journal[2][0]
        assert {row[1] for row in journal} == {"local-a1"}
        assert hub.starts == {"a1": "local-a1", "a2": "local-a1"}
        failed = hub.completions["a1"]
        assert failed["outcome"] == "failed" and failed["text"] == "Process exited (exit code 3)"
        assert hub.completions["a2"]["outcome"] == "completed" and hub.completions["a2"]["text"] == "answer"


def refused_gateway():
    with integration.fixture(CASES[10:], mode="resume") as hub:
        original = hub.handle
        path = hub.root / "runner.json"
        path.write_text(json.dumps(dict(json.loads(path.read_text()), synthetic={"follow": True})))

        def handle(path, data, key):
            if path == f"runners/desired?kind={integration.KIND}":
                return 200, {"version": "0.5.4", "features": {"run_failure": True}}
            status, body = original(path, data, key)
            if path == "jobs/claim" and body["attempt"]:
                body["attempt"]["config"].update(model="tico-medium-1.0", reasoning_effort="high",
                                                 fallback={"off": True})
            return status, body

        hub.handle = handle
        integration.run(hub)
        assert [row[2] for row in observe_processes(hub)] == ["spawn", "pi-credit", "spawn", "pi-cap"]
        for aid, text in (
            ("a1", "Tico models are paused: this company is out of credit. "
                   "Your bots use their other models until credit is added (out_of_credit)"),
            ("a2", "Gateway cap reached: this gateway key has used its monthly spend limit (cap_reached)"),
        ):
            result = hub.completions[aid]
            assert result["outcome"] == "failed" and result["text"] == text
            assert result["failure"] == {"kind": "usage_limit", "code": "api_error_429"}
            assert result["tokens_in"] == result["tokens_out"] == 0
            assert not any(r["kind"] == "tokens" for r in hub.events[aid].values())


context_turns()
after_exit()
refused_gateway()
print("PASS managed Pi context, compaction, tools, crash recovery and synthetic gateway limits")
