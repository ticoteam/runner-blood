"""Linux runner, Xvfb, window manager and x11vnc against a private hub.

No connection leaves the machine. Exercise the VNC handshake in BOTH
directions, the turn's private profile and display, and both ways of
closing a session. Requires xvfb, x11vnc and openbox or matchbox.
"""
import base64
import hashlib
import json
import os
from pathlib import Path
import secrets
import shutil
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

import real_os


class ScreenHub(real_os.Hub):
    def do_GET(self):
        prefix = "/api/v2/runners/me/screen/"
        if not (self.path.startswith(prefix) and self.path.endswith("/ws")):
            return super().do_GET()
        bench = self.server.bench
        name = self.path[len(prefix):-3]
        assert name in ("watch", "drive", "turn"), name
        assert self.headers["Authorization"] == "Bearer " + real_os.RUNNER_TOKEN
        assert self.headers["Upgrade"].lower() == "websocket"
        key = self.headers["Sec-WebSocket-Key"]
        assert len(base64.b64decode(key, validate=True)) == 16
        proof = hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()
        self.send_response(101)
        self.send_header("Connection", "Upgrade")
        self.send_header("Upgrade", "websocket")
        self.send_header("Sec-WebSocket-Accept", base64.b64encode(proof).decode())
        self.end_headers()
        self.close_connection = True

        def send(data):
            assert len(data) < 126
            self.wfile.write(bytes([130, len(data)]) + data)

        def frame():
            header = self.rfile.read(2)
            if not header:
                return b""
            assert len(header) == 2 and header[1] & 128 and header[0] in (130, 136), header
            n = header[1] & 127
            if n >= 126:
                n = int.from_bytes(self.rfile.read(2 if n == 126 else 8), "big")
            assert n <= 65536
            mask, raw = self.rfile.read(4), self.rfile.read(n)
            assert len(mask) == 4 and len(raw) == n
            if header[0] == 136:
                return b""
            return bytes(x ^ mask[i % 4] for i, x in enumerate(raw))

        pending = bytearray()

        def take(count):
            while len(pending) < count:
                data = frame()
                assert data, ("early disconnect", name)
                pending.extend(data)
            part = bytes(pending[:count])
            del pending[:count]
            return part

        version = take(12)
        assert version == b"RFB 003.008\n", version
        send(version)
        methods = take(take(1)[0])
        assert 1 in methods, methods
        send(b"\x01")
        assert take(4) == bytes(4)
        send(b"\x01")  # shared
        info = take(24)
        assert struct.unpack(">HH", info[:4]) == (1440, 900)
        take(int.from_bytes(info[-4:], "big"))
        with bench.guard:
            assert name not in bench.opened, name
            bench.opened.add(name)
        try:
            while frame():
                pass
        except ConnectionError:
            pass
        with bench.guard:
            bench.closed.add(name)


class ScreenBench(real_os.Bench):
    def __init__(self, *args):
        super().__init__(*args)
        self.server.RequestHandlerClass = ScreenHub
        self.desired = dict(features=dict(screen_v1=True, screen_displays_v1=True))
        self.opened, self.closed = set(), set()
        self.offers = [dict(session_id="watch"), dict(session_id="drive", control=True)]
        # Record the arguments of each real x11vnc before exec. The PID
        # stays the same, as required for the runner's Unix socket check.
        tool = Path(shutil.which("x11vnc")).resolve()
        wrapper = self.root / "bin/x11vnc"
        wrapper.write_text(f"""#!{os.path.realpath(sys.executable)} -I
import json, os, sys
from pathlib import Path
args = sys.argv[1:]
assert args[args.index('-rfbport') + 1] == '0'
assert args[args.index('-rfbportv6') + 1] == '-1'
assert 'PRIVATE_TEST_VALUE' not in os.environ
log = Path({str(self.root)!r}) / 'journal' / str(os.getpid())
log.write_text(json.dumps(args))
os.execv({str(tool)!r}, [{str(tool)!r}] + args)
""")
        wrapper.chmod(0o700)

    def answer(self, path, body, token):
        if path == "runners/me/screen/sessions":
            assert token == real_os.RUNNER_TOKEN
            rows, self.offers = self.offers, []
            return 200, dict(sessions=rows)
        return super().answer(path, body, token)

    def screen(self):
        if not self.beats:
            return {}
        return self.beats[-1]["readiness"].get("screen") or {}

    def toggle(self, mode):
        answer = subprocess.run([*self.command()[:-1], "screen", mode], cwd=self.root, env=self.environment(),
                                capture_output=True, text=True, timeout=10, check=True)
        assert json.loads(answer.stdout)["screen"] == mode, answer

    def exercise(self):
        main = f":{2000 + secrets.randbelow(10000)}"
        self.toggle("on")
        self.start(TICO_SCREEN_DISPLAY=main, PRIVATE_TEST_VALUE="fixture")
        self.wait(lambda: self.screen().get("available"), 45, "an available screen")
        self.wait(lambda: {"watch", "drive"} <= self.opened, 40, "both VNC sessions")
        rows = [json.loads(p.read_text()) for p in (self.root / "journal").iterdir()]
        for args in rows:
            assert args[args.index("-display") + 1] == main
            socket = Path(args[args.index("-unixsock") + 1])
            assert socket.name == ("view.sock" if "-viewonly" in args else "control.sock")
            assert socket.is_socket() and socket.parent.stat().st_mode & 0o777 == 0o700
        assert {("-viewonly" in args) for args in rows} == {False, True}, rows

        self.script("gui", """set -eu
printf '%s\\n%s\\n' "$DISPLAY" "$CHROMIUM_FLAGS" > @/environment.new
mv @/environment.new @/environment
while [ ! -f @/release ]; do sleep .1; done
""")
        attempt = self.send("gui", leave=True)
        env = self.root / "environment"
        self.wait(env.exists, 60, "the provider's display")
        display, flags = env.read_text().splitlines()
        assert display != main and display.startswith(":") and display[1:].isdigit(), display
        profile = Path(next(word.split("=", 1)[1] for word in flags.split() if word.startswith("--user-data-dir=")))
        assert profile.is_dir() and profile.stat().st_mode & 0o777 == 0o700
        self.wait(lambda: {"display": display, "bot": "demo"} in self.screen().get("displays", []),
                  35, "the provider's display in readiness")
        with self.guard:
            self.offers.append(dict(session_id="turn", display=display))
        self.wait(lambda: "turn" in self.opened, 35, "the provider's VNC session")
        (self.root / "release").touch()
        done = self.ended(attempt)
        assert done["outcome"] == "completed", done
        self.wait(lambda: "turn" in self.closed and not profile.exists(), 20, "turn teardown")
        assert self.closed == {"turn"}, self.closed
        self.toggle("off")
        self.wait(lambda: self.closed == self.opened and not self.screen(), 35, "live screen off")
        self.stop()
        assert not self.errors, self.errors


if __name__ == "__main__":
    assert sys.platform.startswith("linux")
    assert shutil.which("Xvfb") and shutil.which("x11vnc")
    assert shutil.which("openbox") or shutil.which("matchbox-window-manager")
    with TemporaryDirectory() as tmp, patch.object(real_os, "built_stray", return_value="/bin/true"):
        bench = ScreenBench(sys.argv[1], Path(tmp))
        try:
            bench.exercise()
        except BaseException:
            bench.explain()
            print("last screen", bench.screen(), "opened", bench.opened, "closed", bench.closed)
            raise
        finally:
            (bench.root / "release").touch()
            if bench.process and bench.process.poll() is None:
                try:
                    bench.stop(limit=15)
                except (AssertionError, subprocess.TimeoutExpired):
                    pass
            bench.close()
    print("Shared and per-turn Xvfb and RFB over WebSocket passed")
