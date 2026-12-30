"""The model behind a real Codex: OpenAI's public API as tests/vendor_loopback.py speaks it, playing script.py.

Usage: model.py FOLDER, inside the namespace of link.py, which has no way out. The published command keeps the address
it ships with: every name is answered with this computer, and an authority made for this run signs for all of them.

A request holds the whole conversation, so nothing is remembered between two: the last `bench-do NAME WORK` in it says
which turn this is, and the results after it say how far the turn is. Each part is written at a moment counted from
when its request was read. FOLDER/NAME.json gets the moments, on the clock everyone here uses."""
import json
import os
from pathlib import Path
import sys
import threading
import time

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent.parent / "tests")]
import script  # noqa: E402
import vendor_loopback as vendor  # noqa: E402

FOLDER = Path(sys.argv[1])
now = time.monotonic_ns


class Names(vendor.socketserver.ThreadingUDPServer):
    """The same name server where a hosted machine's resolv.conf looks for one."""
    allow_reuse_address = True


def shell(call, command):
    """The words with which this version of Codex lets its model run a command."""
    tool = call.tool("exec_command", "shell_command", "shell", "exec")
    assert tool, [each["name"] for each in call.tools]
    given = dict(cmd=command, yield_time_ms=30000)
    if tool.get("kind") == "custom":
        return tool, f"const r = await tools.exec_command({json.dumps(given)}); text(JSON.stringify(r));"
    if tool["name"] == "shell":
        return tool, dict(command=["bash", "-lc", command])
    return tool, given if tool["name"] == "exec_command" else dict(command=command)


def split(work, name):
    """[(what is said and called in one answer, when its request begins on the turn's own clock)]"""
    answers, begin = [[]], [0]
    for at, what, detail in script.parts(work, name):
        answers[-1].append((at, what, detail))
        if what == "tool":
            answers.append([])
            begin.append(at)
    return list(zip(answers, begin, strict=True))


class Model(vendor.Vendor):
    disable_nagle_algorithm = True

    def model(self, row, call, speak):
        begun, row["raw"], found = now(), "", None
        results = 0
        for kind, value in call.items:
            if kind == "user" and (asked := script.ASK.findall(value)):
                found, results = asked[-1], 0
            elif kind == "result":
                results += 1
        if not found or not call.tools:
            row["case"] = ""
            return vendor.Vendor.model(self, row, vendor.Call("openai", call.body, [], []), speak)
        (name, work), row["answer"] = found, 200
        plan = split(work, name)
        last = [value for kind, value in call.items if kind == "result"][-1] if results else ""
        with self.server.guard:
            turn = self.server.turns.setdefault(name, dict(asked=begun, stamps=[], steps=[], late_ms=0, wrong=[]))
            turn["steps"].append(results)
            if results >= len(plan):
                turn["wrong"].append(f"{results} results for {len(plan) - 1} commands")
            elif results and plan[results - 1][0][-1][2][1][1] not in last:
                turn["wrong"].append(f"command {results - 1} gave {last[-300:]!r}")
        parts, begin = plan[min(results, len(plan) - 1)]
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        self.play(call, turn, parts, begun / 1e9 - begin / 1000)
        if not any(what == "tool" for _, what, _ in parts):
            turn["ended"] = now()
            path = FOLDER / f"{name}.json"
            path.with_suffix(".part").write_text(json.dumps(turn))
            path.with_suffix(".part").rename(path)
        return None

    def play(self, call, turn, parts, clock):
        serial, index = self.server.next(), 0
        say = lambda kind, **fields: self.event(dict(type=kind, **fields), kind)
        shown = dict(id=f"resp_{serial}", object="response", model=call.body["model"], output=[])
        say("response.created", response=dict(shown, status="in_progress"))
        open_item = None
        phase = next((detail[2] for _, what, detail in parts if what == "said"), "final_answer")
        for at, what, detail in parts:
            due = clock + at / 1000
            time.sleep(max(0, due - time.monotonic()))
            turn["late_ms"] = max(turn["late_ms"], (time.monotonic() - due) * 1000)
            if what == "piece":
                if open_item is None:
                    open_item = dict(type="message", id=f"msg_{serial}_{index}", role="assistant", phase=phase, content=[])
                    say("response.output_item.added", output_index=index, item=dict(open_item, status="in_progress"))
                turn["stamps"].append((detail[1][:4], now()))
                say("response.output_text.delta", item_id=open_item["id"], output_index=index, content_index=0, delta=detail[1])
            elif what == "said":
                say("response.output_item.done", output_index=index, item=dict(open_item, status="completed", content=[
                    dict(type="output_text", text=detail[1], annotations=[])]))
                index += 1
            else:
                tool, given = shell(call, detail[1][0])
                item = dict(id=f"fc_{serial}", call_id=f"call_{serial}", status="completed", name=tool["name"])
                if tool.get("kind") == "custom":
                    item.update(type="custom_tool_call", input=given)
                else:
                    item.update(type="function_call", arguments=json.dumps(given))
                    if tool.get("namespace"):
                        item["namespace"] = tool["namespace"]
                say("response.output_item.added", output_index=index, item=item)
                say("response.output_item.done", output_index=index, item=item)
        say("response.completed", response=dict(shown, status="completed", usage=dict(
            input_tokens=9000, output_tokens=120, total_tokens=9120, input_tokens_details=dict(cached_tokens=8000),
            output_tokens_details=dict(reasoning_tokens=0))))

    do_GET = do_POST = do_PUT = do_HEAD = do_DELETE = do_PATCH = lambda self: self.any()

    def any(self):
        if self.command == "GET" and self.path.split("?")[0] in ("/v1/models", "/backend-api/codex/models"):
            return self.reply(200, dict(models=[], data=[], object="list"))
        if self.path.endswith("/codex/analytics-events/events"):
            self.content()
            return self.reply(200, {})
        return self.handle_any()


class Server(vendor.Vendors):
    request_queue_size = 256  # twenty agents call in the same second

    def __init__(self, root):
        self.turns = {}
        super().__init__(root, None)
        self.RequestHandlerClass = Model


def main():
    folder = FOLDER / "authority"
    folder.mkdir(parents=True)
    server = Server(folder)
    # The hosted machine asks its names here. The answers are the same as those of the first name server.
    second = Names(("127.0.0.53", 53), vendor.Question)
    second.seen = server.asked
    threading.Thread(target=second.serve_forever, daemon=True).start()
    print("ready", flush=True)
    sys.stdin.read()
    unknown = {}
    for row in server.requests:
        if row["answer"] not in (200, 426):
            key = f"{row['answer']} {row['method']} {row['host']}{row['path']}"
            unknown[key] = unknown.get(key, 0) + 1
    # All of it is synthetic. It says what a new version of Codex asks for that nobody answers yet.
    print(json.dumps(dict(errors=server.errors[:5], refused=server.refused[:5], unknown=unknown)), file=sys.stderr, flush=True)
    os._exit(0)


main()
