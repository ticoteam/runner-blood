"""Drive the live browser and relay services over their line protocol."""
import json
import os
import select
import subprocess
import time


class Live:
    def __init__(self, binary, mode, home, command=(), **extra):
        """Always a synthetic fixture, unless a caller replaces that variable."""
        env = {"HOME": str(home), "PATH": "/usr/bin:/bin", "TICO_SYNTHETIC": "1"}
        env.update(extra)
        self.errors = open(home / (mode + ".stderr"), "wb+")
        self.process = subprocess.Popen([os.path.abspath(binary), *command, mode], cwd=home, env=env, stdin=subprocess.PIPE,
                                        stdout=subprocess.PIPE, stderr=self.errors, bufsize=0)
        self.buffer, self.count, self.seen = b"", 0, b""

    def raw(self, line, limit=30):
        self.process.stdin.write(line + b"\n")
        return self.next(limit)

    def next(self, limit=30):
        """The next answer, whichever command it belongs to."""
        end = time.monotonic() + limit
        while b"\n" not in self.buffer:
            ready = select.select([self.process.stdout], [], [], max(0, end - time.monotonic()))[0]
            assert ready, "no answer in time"
            part = os.read(self.process.stdout.fileno(), 65536)
            assert part, "the program ended"
            self.buffer += part
            self.seen += part
        line, self.buffer = self.buffer.split(b"\n", 1)
        return json.loads(line)

    def __call__(self, op, limit=30, **fields):
        self.count += 1
        answer = self.raw(json.dumps({"id": self.count, "op": op, **fields}).encode(), limit)
        assert answer["id"] == self.count, answer
        return answer

    def good(self, op, **fields):
        answer = self(op, **fields)
        assert answer["ok"] is True, (op, answer)
        return answer

    def bad(self, code, op, **fields):
        answer = self(op, **fields)
        assert answer["ok"] is False and answer["code"] == code, (op, code, answer)
        return answer

    def finish(self):
        """End stdin, the ordinary way to stop, and return all output."""
        if not self.process.stdin.closed:
            self.process.stdin.close()
        try:
            code = self.process.wait(timeout=20)
        finally:
            if self.process.poll() is None:
                self.process.kill()
                self.process.wait()
        self.seen += self.process.stdout.read()
        self.process.stdout.close()
        self.errors.seek(0)
        output = self.seen + self.errors.read()
        self.errors.close()
        assert code == 0, (code, output[-2000:])
        return output

    def kill(self):
        if self.process.poll() is None:
            self.process.kill()
            self.process.wait()


def eventually(check, limit=8):
    end = time.monotonic() + limit
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(0.05)
    return False


def gone(pid):
    try:
        os.kill(pid, 0)
        return False
    except ProcessLookupError:
        return True
