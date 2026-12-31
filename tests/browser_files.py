"""Downloads, uploads and pictures on synthetic in-memory pages. Usage: browser_files.py <runner>

No browser runs. The fixture page supplies every download and the command supplies every upload."""
import base64
from collections import defaultdict
import json
import time
from urllib.parse import quote_plus, urlsplit

from browser import CANARY, FORM, POLL, command, run_peer
from integration import API, fixture
from wire_parts.schema import require

RESULT = "https://result.invalid"
BLOB = bytes(range(256)) * 40 + b"\r\n\0\xff"
UPLOADED = CANARY.encode() + b"\0\xfe\r\n" + BLOB
REPORT_NAME = "Q3 é & a+b?.csv"
PICTURE = base64.b64encode(b"\xff\xd8synthetic picture\xff\xd9").decode()
SLOW_MS = 1500


def pack(data):
    return base64.b64encode(data).decode()


def saves(label, name, data=b"x", **more):
    return {"role": "link", "label": label, "download": {"name": name, "base64": pack(data), **more}}


PAGES = {
    "form": {"title": "Files", "pictures": [5_000_001, PICTURE], "nodes": [
        {"role": "file", "label": "Attachment"},
        saves("Old", "old.csv", b"old"),
        saves("New", REPORT_NAME, BLOB),
        saves("Slow", "slow.csv", b"slow", ms=SLOW_MS),
        saves("Stuck", "stuck.csv", ms=600_000),
        saves("Huge", "huge.bin", size=50_000_001),
        {"role": "button", "label": "Return my upload", "download": {"uploaded": True}},
        {"role": "file", "label": "Off", "disabled": True},
        saves("Hidden", ".hidden", b"hidden"),
    ]},
    "result": {"title": "Done", "pictures": [6_000_000] * 5, "nodes": []},
}
OLD, NEW, SLOW, STUCK, HUGE, ECHO, HIDDEN = "e2", "e3", "e4", "e5", "e6", "e7", "e9"

# Replies for a download's bytes by command. None is a 200 whose body is not JSON.
REPLIES = {"send-busy": [503, 429, 200], "send-down": [503, 503, 503], "send-refused": [413], "send-timeout": [408], "send-garbled": [None, None, None]}


class Saved:
    """A successful download with this name and content."""

    def __init__(self, name, data):
        self.name, self.data = name, data


class Script:
    def __init__(self):
        self.batch, self.wanted = [], {}

    def step(self, profile, name, verb, expected=None, file=None, **args):
        key = f"{profile}-{name}"
        require(key not in self.wanted, "repeated step " + key)
        row = command(key, verb, profile, **args)
        row["args"].update(file or {})
        self.batch.append(row)
        self.wanted[key] = expected

    def start(self, profile):
        self.step(profile, "open", "open", FORM, url=FORM)
        self.step(profile, "read", "read")


def downloads(s):
    p = "down"
    s.start(p)
    s.step(p, "none", "download", "no_download")
    s.step(p, "hide", "click", ref=HIDDEN)
    s.step(p, "hidden", "download", "no_download")
    s.step(p, "old", "click", ref=OLD)
    s.step(p, "first", "download", Saved("old.csv", b"old"))
    s.step(p, "new", "click", ref=NEW)
    s.step(p, "second", "download", Saved(REPORT_NAME, BLOB))
    s.step(p, "leave", "open", RESULT, url=RESULT)
    s.step(p, "repeat", "download", Saved(REPORT_NAME, BLOB))
    s.step(p, "back", "open", FORM, url=FORM)
    s.step(p, "reread", "read")
    s.step(p, "huge", "click", ref=HUGE)
    s.step(p, "large", "download", "too_large")
    s.step(p, "close", "close")
    s.step(p, "closed", "download", "session_lost")
    s.step(p, "reopen", "open", FORM, url=FORM)
    s.step(p, "forgotten", "download", "no_download")


def partial(s):
    p = "partial"
    s.start(p)
    s.step(p, "old", "click", ref=OLD)
    s.step(p, "slow", "click", ref=SLOW)
    s.step(p, "waited", "download", Saved("slow.csv", b"slow"))
    s.step(p, "after", "read")
    p = "stuck"
    s.start(p)
    s.step(p, "old", "click", ref=OLD)
    s.step(p, "click", "click", ref=STUCK)
    s.step(p, "expired", "download", "browser_timeout", expires=2)
    s.step(p, "lost", "read", "session_lost")


def uploads(s):
    p = "up"
    good = dict(name="../../C:\\files\\.Invoice é\n 3.pdf", data=pack(UPLOADED))
    s.step(p, "unopened", "upload", "session_lost", ref="e1", file=good)
    s.step(p, "open", "open", FORM, url=FORM)
    s.step(p, "unread", "upload", "stale_ref", ref="e1", file=good)
    s.step(p, "read", "read")
    s.step(p, "garbage", "upload", "bad_request", ref="e1", file=dict(name="a", data=CANARY + "!"))
    s.step(p, "unpadded", "upload", "bad_request", ref="e1", file=dict(name="a", data="AP8"))
    s.step(p, "link", "upload", "no_field", ref=OLD, file=good)
    s.step(p, "disabled", "upload", "no_field", ref="e8", file=good)
    s.step(p, "missing", "upload", "stale_ref", file=good)
    s.step(p, "beyond", "upload", "stale_ref", ref="e10", file=good)
    s.step(p, "typed", "type", "no_field", ref="e1", text=CANARY)
    s.step(p, "empty", "click", ref=ECHO)
    s.step(p, "nothing", "download", "no_download")
    s.step(p, "sent", "upload", FORM, ref="e1", file=good)
    s.step(p, "shown", "read", ['[e1] file "Attachment" = "Invoice é 3.pdf"', '[e8] file "Off" (disabled)'])
    s.step(p, "echo", "click", ref=ECHO)
    s.step(p, "same", "download", Saved("Invoice é 3.pdf", UPLOADED))
    s.step(p, "blank", "upload", FORM, ref="e1", file=dict(name="..", data=""))
    s.step(p, "long", "upload", "upload_failed", ref="e1", file=dict(name="漢" * 130, data=pack(b"x")))
    s.step(p, "kept", "read", ['[e1] file "Attachment" = "upload"'])
    s.step(p, "echo2", "click", ref=ECHO)
    s.step(p, "zero", "download", Saved("upload", b""))
    s.step(p, "leave", "open", FORM, url=FORM)
    s.step(p, "cleared", "read", ['[e1] file "Attachment"'])


def upload_boundary(s, length):
    p = "edge"
    s.start(p)
    content = (bytes(range(256)) * (length // 256 + 1))[:length]
    fits = length == 25_000_000
    s.step(p, "file", "upload", FORM if fits else "too_large", ref="e1",
           file=dict(name="edge.bin", data=pack(content)))
    s.step(p, "click", "click", ref=ECHO)
    s.step(p, "echo", "download", Saved("edge.bin", content) if fits else "no_download")


def sending(s):
    p = "send"
    s.start(p)
    s.step(p, "click", "click", ref=NEW)
    s.step(p, "busy", "download", Saved(REPORT_NAME, BLOB))
    s.step(p, "down", "download", "upload_failed")
    s.step(p, "refused", "download", "too_large")
    s.step(p, "timeout", "download", "upload_failed")
    s.step(p, "garbled", "download", "upload_failed")
    s.step(p, "reported", "download", Saved(REPORT_NAME, BLOB))


def pictures(s):
    p = "shot"
    s.step(p, "unopened", "screenshot", "session_lost")
    s.step(p, "open", "open", FORM, url=FORM)
    s.step(p, "second", "screenshot", {"image": PICTURE})
    s.step(p, "leave", "open", RESULT, url=RESULT)
    s.step(p, "large", "screenshot", "too_large")


def serve(batch):
    """The reports, file posts and arrival order of one batch."""
    reports, files, order = defaultdict(list), defaultdict(list), []

    class Files(API):
        def do_POST(self):
            route = urlsplit(self.path)
            if not route.path.endswith("/file"):
                return super().do_POST()
            data = self.rfile.read(int(self.headers["Content-Length"]))
            name = route.path.split("/")[-2]
            require(route.path == f"/api/v2/runner-browser-commands/{name}/file", "file address")
            require(self.headers["Authorization"] == "Bearer synthetic", "file authorization")
            require(self.headers["Idempotency-Key"] == "browser-file-" + name, "file key")
            require(self.headers["Content-Type"] == "application/octet-stream", "file content type")
            files[name].append((route.query, data, time.monotonic()))
            order.append(("file", name, time.monotonic()))
            wanted = REPLIES.get(name, [200])
            require(len(files[name]) <= len(wanted), "extra file attempt")
            status = wanted[len(files[name]) - 1]
            body = b"not json" if status is None else b"{}"
            self.send_response(status or 200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    with fixture() as hub:
        original = hub.handle
        polls = []

        def handle(path, data, key):
            sent = json.dumps([path, data, key])
            require(CANARY not in sent and pack(UPLOADED)[:40] not in sent, "browser canary reached request")
            if path == "config":
                return 200, {"readiness_browser": True}
            if path == POLL:
                polls.append(path)
                return 200, {"commands": batch if len(polls) == 1 else []}
            if path.startswith("runner-browser-commands/"):
                _, name, action = path.split("/")
                require(action == "report" and key == "browser-report-" + name, "report address or key")
                reports[name].append(data)
                order.append(("report", name, time.monotonic()))
                if name == "send-reported" and len(reports[name]) == 1:
                    return 503, {"code": "busy"}
                return 200, {}
            return original(path, data, key)

        hub.handle = handle
        hub.RequestHandlerClass = Files
        run_peer(hub, True, 4000, pages=PAGES)
        for path in hub.root.rglob("*"):
            require(path.name not in ("downloads", "uploads"), "file folder on disk")
            if path.is_file() and not path.is_symlink():
                require(CANARY.encode() not in path.read_bytes(), "upload content on disk")
    return reports, files, order


def outcomes(wanted, reports, files):
    require(set(reports) == set(wanted), "missing report")
    for name, expected in wanted.items():
        result = reports[name][-1]
        attempts = 2 if name == "send-reported" else 1
        require(len(reports[name]) == attempts and all(r == result for r in reports[name]), "report attempts " + name)
        if isinstance(expected, str) and not expected.startswith("https://"):
            require(not result["ok"] and result["error"] == expected, "refusal " + name)
            require(set(result) == {"ok", "error", "text", "signed_in"}, "refusal fields " + name)
            require((name in files) == (name in REPLIES), "file sent for refusal " + name)
            continue
        require(result["ok"], "outcome " + name)
        if isinstance(expected, Saved):
            require(result["text"] == expected.name and "image" not in result, "download name " + name)
            for query, data, _ in files[name]:
                require(query == "name=" + quote_plus(expected.name) and data == expected.data, "download " + name)
            require(len(files[name]) == len(REPLIES.get(name, [200])), "file attempts " + name)
            continue
        require(name not in files, "unexpected file " + name)
        if isinstance(expected, str):
            require(result["url"] == expected, "page after " + name)
        elif isinstance(expected, dict):
            require(all(result.get(k) == v for k, v in expected.items()), "fields " + name)
        elif expected:
            lines = result["text"].split("\n")
            require(all(line in lines for line in expected), "outline " + name)


def ordering(batch, files, order):
    """Each profile stays in line and bytes come before their report."""
    seen = [(kind, name) for kind, name, _ in order]
    for name in files:
        last = max(i for i, row in enumerate(seen) if row == ("file", name))
        require(last < seen.index(("report", name)), "report before its file " + name)
    for profile in {row["profile"] for row in batch}:
        names = [row["id"] for row in batch if row["profile"] == profile]
        first = list(dict.fromkeys(name for kind, name in seen if kind == "report" and name in names))
        require(first == names, "profile order " + profile)


def waits(files, order):
    """A running download holds up nobody else, and a retry repeats the same bytes after one then two seconds."""
    seen = [(kind, name) for kind, name, _ in order]
    begun, ended = seen.index(("report", "partial-slow")), seen.index(("file", "partial-waited"))
    require(order[ended][2] - order[begun][2] >= SLOW_MS / 1000 - 0.5, "partial file sent early")
    require(any(not name.startswith("partial-") for _, name in seen[begun:ended]), "a wait blocked other profiles")
    for name in ("send-busy", "send-down", "send-garbled"):
        times = [at for _, _, at in files[name]]
        require(len(times) == 3 and files[name][0][:2] == files[name][1][:2] == files[name][2][:2], "retry changed")
        require(times[1] - times[0] >= 0.95 and times[2] - times[1] >= 1.95, "retry spacing " + name)


def scenarios(*builders):
    script = Script()
    for build in builders:
        build(script)
    require(len(script.batch) <= 64, "scenario batch")
    reports, files, order = serve(script.batch)
    outcomes(script.wanted, reports, files)
    ordering(script.batch, files, order)
    return files, order


if __name__ == "__main__":
    waits(*scenarios(downloads, partial, sending))
    scenarios(uploads, pictures)
    for length in (25_000_000, 25_000_001):
        scenarios(lambda s: upload_boundary(s, length))
        print("PASS managed upload boundary bytes", length, flush=True)
    print("Synthetic downloads, partial files, uploads, pictures, retries and refusals passed.")
