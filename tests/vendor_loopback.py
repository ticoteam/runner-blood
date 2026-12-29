"""The model vendors' public APIs, spoken by one process on this computer.

The real provider commands keep the addresses they ship with. A small name server
here answers every name with 127.0.0.1, and one TLS server signed by a throwaway
authority answers for all of them, so a command believes it reached its vendor.
Every request is kept with the name it was meant for. The answers follow a script
that a case names in its message, as in [[case:work]]."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import re
import socket
import socketserver
import ssl
import subprocess
import sys
import threading
import time
from urllib.parse import urlsplit

# A certificate has to name what it answers for. A name that is missing here is
# still seen: the name server and the TLS greeting both record it.
NAMES = ["api.anthropic.com", "*.anthropic.com", "*.claude.ai", "claude.ai", "*.claude.com", "claude.com", "statsig.com",
         "*.statsig.com", "*.sentry.io", "*.datadoghq.com", "api.openai.com", "*.openai.com", "chatgpt.com",
         "*.chatgpt.com", "openrouter.ai", "*.openrouter.ai", "*.googleapis.com", "*.google.com", "*.run.app",
         "github.com", "*.github.com", "*.githubusercontent.com", "registry.npmjs.org", "pi.dev", "*.pi.dev"]
MARK = re.compile(r"\[\[case:([a-z-]+)\]\]")


def openssl(root, *args):
    subprocess.run(["openssl", *args], cwd=root, env={"HOME": str(root), "PATH": "/usr/bin:/bin"}, check=True,
                   capture_output=True, timeout=20)


def authority(root):
    """An authority of our own, and one certificate it signed for every name."""
    curve = ["-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes"]
    openssl(root, "req", "-x509", *curve, "-days", "2", "-subj", "/CN=Synthetic vendors", "-keyout", "ca.key",
            "-out", "ca.pem", "-addext", "basicConstraints=critical,CA:TRUE", "-addext",
            "keyUsage=critical,keyCertSign,cRLSign")
    openssl(root, "req", *curve, "-subj", "/CN=synthetic.invalid", "-keyout", "leaf.key", "-out", "leaf.csr")
    (root / "leaf.cnf").write_text(
        "basicConstraints=CA:FALSE\nextendedKeyUsage=serverAuth\nsubjectAltName=" +
        ",".join("DNS:" + name for name in NAMES) + "\n")
    openssl(root, "x509", "-req", "-in", "leaf.csr", "-CA", "ca.pem", "-CAkey", "ca.key", "-CAcreateserial", "-days",
            "2", "-extfile", "leaf.cnf", "-out", "leaf.pem")
    return root / "ca.pem", root / "leaf.pem", root / "leaf.key"


class Names(socketserver.ThreadingUDPServer):
    """Every name is this computer. A question for another record gets none."""
    allow_reuse_address = True

    def __init__(self, seen):
        self.seen = seen
        super().__init__(("127.0.0.1", 53), Question)


class Question(socketserver.BaseRequestHandler):
    def handle(self):
        packet, link = self.request
        at, labels = 12, []
        while packet[at]:
            labels.append(packet[at + 1:at + 1 + packet[at]].decode())
            at += 1 + packet[at]
        end = at + 5
        kind = int.from_bytes(packet[at + 1:at + 3], "big")
        self.server.seen.add(".".join(labels).lower())
        found = kind == 1
        answer = packet[:2] + b"\x81\x80\x00\x01" + (b"\x00\x01" if found else b"\x00\x00") + b"\0\0\0\0" + packet[12:end]
        if found:
            answer += b"\xc0\x0c\x00\x01\x00\x01\x00\x00\x00\x05\x00\x04\x7f\x00\x00\x01"
        link.sendto(answer, self.client_address)


class Cut(Exception):
    """The connection ends here, in the middle of an answer."""


class Call:
    """One model request, whichever vendor's words it uses."""

    def __init__(self, vendor, body, tools, items):
        self.vendor, self.body, self.tools, self.items = vendor, body, tools, items
        self.case, self.results, self.earlier = "", [], []
        for kind, value in items:
            marks = MARK.findall(value) if kind == "user" else []
            if marks:
                if self.case:
                    self.earlier.append(self.case)
                self.case, self.results = marks[-1], []
            elif kind == "result":
                self.results.append(value)

    def tool(self, *names):
        """The offered tool whose name ends in one of these, with its namespace."""
        for name in names:
            for tool in self.tools:
                if tool["name"] == name or tool["name"].endswith("__" + name):
                    return tool
        return None


def flat(content):
    """The words inside a message's content, whatever its shape."""
    if isinstance(content, str):
        return content
    if isinstance(content, dict):
        content = [content]
    return "\n".join(part if isinstance(part, str) else flat(part.get("text") or part.get("content") or "") or
                     json.dumps(part) for part in content or [])


def anthropic_call(body):
    items = []
    for message in body.get("messages", []):
        content = message["content"]
        for part in [dict(type="text", text=content)] if isinstance(content, str) else content:
            if part["type"] == "text":
                items.append((message["role"], part["text"]))
            elif part["type"] == "tool_result":
                items.append(("result", flat(part.get("content"))))
    tools = [dict(name=tool["name"], deferred=bool(tool.get("defer_loading")), schema=tool.get("input_schema"))
             for tool in body.get("tools", [])]
    return Call("anthropic", body, tools, items)


def openai_call(body):
    items, tools, offered = [], [], list(body.get("tools", []))
    for item in body.get("input", []):
        # Newer models are told of their tools inside the conversation.
        offered += item.get("tools") or []
        kind = item.get("type", "message")
        if kind == "message":
            items.append((item["role"], flat(item["content"])))
        elif kind.endswith("_output"):
            items.append(("result", flat(item.get("output") or item.get("tools"))))
    for tool in offered:
        inside = tool.get("tools") if tool.get("type") == "namespace" else None
        for each in inside or [tool]:
            tools.append(dict(name=each.get("name") or each["type"], kind=each["type"], schema=each.get("parameters"),
                              namespace=tool["name"] if inside else None))
    return Call("openai", body, tools, items)


def chat_call(body):
    items = [("result" if message["role"] == "tool" else message["role"], flat(message.get("content") or ""))
             for message in body.get("messages", [])]
    tools = [dict(name=tool["function"]["name"], schema=tool["function"].get("parameters"))
             for tool in body.get("tools") or []]
    return Call("chat", body, tools, items)


class Vendor(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def content(self):
        if "chunked" in self.headers.get("Transfer-Encoding", ""):
            parts = []
            while size := int(self.rfile.readline().split(b";")[0], 16):
                parts.append(self.rfile.read(size))
                self.rfile.readline()
            self.rfile.readline()
            data = b"".join(parts)
        else:
            data = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        packing = self.headers.get("Content-Encoding", "")
        if packing in ("zstd", "gzip"):
            data = subprocess.run([packing, "-dc"], input=data, capture_output=True, check=True, timeout=20).stdout
        return data

    def reply(self, status, body, **headers):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(status)
        for name, value in {"Content-Type": "application/json", "Content-Length": str(len(data)), **headers}.items():
            self.send_header(name.replace("_", "-"), value)
        self.end_headers()
        self.wfile.write(data)

    def handle_any(self):
        raw = self.content()
        host = (self.headers.get("Host") or "").split(":")[0].lower()
        path = urlsplit(self.path).path
        route = (self.command, host, path)
        row = dict(at=time.time(), method=self.command, host=host, path=path, sni=getattr(self.connection, "asked", ""),
                   authorization=self.headers.get("Authorization") or self.headers.get("x-api-key") or "",
                   agent=self.headers.get("User-Agent", ""), raw=raw.decode("utf-8", "replace"), case="", answer=404)
        with self.server.guard:
            self.server.requests.append(row)
        try:
            if route == ("POST", "api.anthropic.com", "/v1/messages"):
                return self.model(row, anthropic_call(json.loads(raw)), self.anthropic)
            if host in ("chatgpt.com", "api.openai.com") and path.endswith("/responses"):
                if self.command == "GET":
                    # The command prefers a socket. This status sends it to plain HTTP.
                    row["answer"] = 426
                    return self.reply(426, dict(detail="Upgrade Required"))
                return self.model(row, openai_call(json.loads(raw)), self.openai)
            if route == ("POST", "openrouter.ai", "/api/v1/chat/completions"):
                return self.model(row, chat_call(json.loads(raw)), self.chat)
            if path.endswith("/count_tokens"):
                row["answer"] = 200
                return self.reply(200, dict(input_tokens=12))
            if path == "/backend-api/codex/models":
                row["answer"] = 200
                return self.reply(200, dict(models=[]))
            if path == "/backend-api/wham/accounts/check":
                # Codex asks which address serves its workspace before each model call.
                row["answer"] = 200
                account = dict(id=self.headers.get("ChatGPT-Account-Id", ""), account_routing_override="NO_CONSTRAINT",
                               workspace_backend_origin="https://chatgpt.com")
                return self.reply(200, dict(accounts=[account]))
            self.reply(404, dict(error=dict(type="not_found_error", message="Not found")))
        except Cut:
            # A reset, not a clean end: what a dropped network looks like.
            self.connection.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, b"\1\0\0\0\0\0\0\0")
            self.close_connection = True

    do_GET = do_POST = do_PUT = do_HEAD = do_DELETE = do_PATCH = handle_any

    def model(self, row, call, speak):
        row["case"], row["call"] = call.case, call
        if not call.tools or not call.case:
            # A title or a summary the command wants for itself.
            step = dict(text=["A synthetic title"])
        else:
            step = self.server.script(call)
        row["step"], row["answer"] = step, step.get("status", 200)
        if step.get("status"):
            return self.reply(step["status"], step["body"], **step.get("headers", {}))
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        speak(call, step)
        return None

    def event(self, data, name=None):
        text = data if isinstance(data, str) else json.dumps(data)
        self.wfile.write(((f"event: {name}\n" if name else "") + f"data: {text}\n\n").encode())
        self.wfile.flush()

    def pieces(self, step):
        for piece in step.get("text", []):
            yield piece
            time.sleep(.05)
        if step.get("cut"):
            raise Cut

    def anthropic(self, call, step):
        usage = dict(input_tokens=11, output_tokens=5, cache_creation_input_tokens=0, cache_read_input_tokens=0)
        serial = self.server.next()

        def say(kind, **fields):
            self.event(dict(type=kind, **fields), kind)

        say("message_start", message=dict(id=f"msg_{serial}", type="message", role="assistant", model=call.body["model"],
                                          content=[], stop_reason=None, stop_sequence=None, usage=usage))
        index = 0
        if step.get("text"):
            say("content_block_start", index=0, content_block=dict(type="text", text=""))
            for piece in self.pieces(step):
                say("content_block_delta", index=0, delta=dict(type="text_delta", text=piece))
            say("content_block_stop", index=0)
            index = 1
        if step.get("call"):
            tool, given = step["call"]
            say("content_block_start", index=index, content_block=dict(
                type="tool_use", id=f"toolu_{serial}", name=tool["name"], input={}))
            text = json.dumps(given)
            for part in (text[:9], text[9:]):
                say("content_block_delta", index=index, delta=dict(type="input_json_delta", partial_json=part))
            say("content_block_stop", index=index)
        say("message_delta", delta=dict(stop_reason="tool_use" if step.get("call") else "end_turn", stop_sequence=None),
            usage=usage)
        say("message_stop")

    def openai(self, call, step):
        serial = self.server.next()

        def say(kind, **fields):
            self.event(dict(type=kind, **fields), kind)

        shown = dict(id=f"resp_{serial}", object="response", model=call.body["model"], output=[])
        say("response.created", response=dict(shown, status="in_progress"))
        if step.get("text"):
            item = dict(type="message", id=f"msg_{serial}", role="assistant", content=[])
            say("response.output_item.added", output_index=0, item=dict(item, status="in_progress"))
            for piece in self.pieces(step):
                say("response.output_text.delta", item_id=item["id"], output_index=0, content_index=0, delta=piece)
            done = dict(item, status="completed", content=[
                dict(type="output_text", text="".join(step["text"]), annotations=[])])
            say("response.output_item.done", output_index=0, item=done)
        if step.get("call"):
            tool, given = step["call"]
            item = dict(id=f"fc_{serial}", call_id=f"call_{serial}", status="completed")
            if tool["name"] == "tool_search":
                item.update(type="tool_search_call", execution="client", arguments=given)
            elif tool.get("kind") == "custom":
                item.update(type="custom_tool_call", name=tool["name"], input=given)
            else:
                item.update(type="function_call", name=tool["name"], arguments=json.dumps(given))
                if tool.get("namespace"):
                    item["namespace"] = tool["namespace"]
            say("response.output_item.added", output_index=1, item=item)
            say("response.output_item.done", output_index=1, item=item)
        say("response.completed", response=dict(shown, status="completed", usage=dict(
            input_tokens=11, output_tokens=5, total_tokens=16, input_tokens_details=dict(cached_tokens=0),
            output_tokens_details=dict(reasoning_tokens=0))))

    def chat(self, call, step):
        serial = self.server.next()

        def say(delta, reason=None, **fields):
            self.event(dict(id=f"gen-{serial}", object="chat.completion.chunk", created=int(time.time()),
                            model=call.body["model"], **fields,
                            choices=[dict(index=0, delta=delta, finish_reason=reason)]))

        for piece in self.pieces(step):
            say(dict(role="assistant", content=piece))
        if step.get("call"):
            tool, given = step["call"]
            say(dict(role="assistant", tool_calls=[dict(index=0, id=f"call_{serial}", type="function", function=dict(
                name=tool["name"], arguments=json.dumps(given)))]))
        say({}, "tool_calls" if step.get("call") else "stop",
            usage=dict(prompt_tokens=11, completion_tokens=5, total_tokens=16))
        self.event("[DONE]")


class Vendors(ThreadingHTTPServer):
    """All vendors at once, on the port their addresses name."""
    daemon_threads = True

    def __init__(self, root, script):
        self.ca, cert, key = authority(root)
        self.script = script
        self.guard = threading.Lock()
        self.requests, self.asked, self.greeted, self.errors, self.refused = [], set(), set(), [], []
        self.count = 0
        self.tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.tls.load_cert_chain(cert, key)
        self.tls.set_alpn_protocols(["http/1.1"])
        self.tls.sni_callback = self.greet
        self.names = Names(self.asked)
        super().__init__(("127.0.0.1", 443), Vendor)
        for server in (self, self.names):
            threading.Thread(target=server.serve_forever, kwargs={"poll_interval": .05}, daemon=True).start()

    def greet(self, link, name, context):
        link.asked = name or ""
        self.greeted.add(link.asked)

    def next(self):
        with self.guard:
            self.count += 1
            return self.count

    def finish_request(self, request, client_address):
        request.settimeout(120)
        link = self.tls.wrap_socket(request, server_side=True)
        try:
            self.RequestHandlerClass(link, client_address, self)
        finally:
            link.close()

    def handle_error(self, request, client_address):
        error = sys.exc_info()[1]
        if isinstance(error, ssl.SSLError):
            self.refused.append(str(error))
        elif not isinstance(error, OSError):
            self.errors.append(repr(error))

    def models(self, case=None):
        """The model requests a turn made for its own work, oldest first."""
        with self.guard:
            return [row for row in self.requests if row["case"] and (case is None or row["case"] == case)]

    def close(self):
        for server in (self, self.names):
            server.shutdown()
            server.server_close()
