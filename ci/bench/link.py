"""The road between a runner and the hub: a network namespace, a delay, and a relay that writes down what passed.

The runner lives in a namespace of its own. One virtual cable leads out of it, to an address where this
relay listens and hands every byte on to the hub on loopback. The delay is the kernel's (`tc netem`) and
sits on that cable alone, so connecting, sending and waiting for an answer all pay it as they would on a
real road. The person's side of the hub never touches the cable.

  link.py relay HUB_PORT     run the relay; `take` on stdin answers with everything since the last one
  link.py measure BYTES      run inside the namespace: the round trip and the speed, over real connections
  link.py enter SPEC         run as root: become the user inside the namespace, then the program in SPEC"""
import asyncio
import json
import os
from pathlib import Path
import pickle
import socket
import subprocess
import sys
import tempfile
import time

SPACE, OUTSIDE, INSIDE = "bench", "bench-hub", "bench-run"
HERE, THERE, NAME = "10.203.0.1", "10.203.0.2", "hub"  # a runner takes plain HTTP only from loopback or a one-word name
PORT, ECHO = 8400, 8401
PERSON = "127.0.0.9"  # where a person sits who is as far from the hub as the runner
# Milliseconds each way, megabits a second up and down, milliseconds of jitter, and the percentage of packets lost.
# `far` is an office line to a hub in the same part of the world: 40 ms there and back. `home` is a home line that
# others in the house use too.
ROADS = {"near": None, "far": (20, 20, 100, 0, 0), "home": (40, 5, 25, 8, .5)}
CPUS = None  # the processors of everything started inside; None is all of them


def root(*command, check=True):
    return subprocess.run(["sudo", "-n", *map(str, command)], check=check, capture_output=True, text=True)


def build():
    # A part before this one on the same machine leaves its road. The kernel takes the cable of a deleted namespace
    # away a little later, so it goes first.
    root("ip", "link", "del", OUTSIDE, check=False)
    root("ip", "netns", "del", SPACE, check=False)
    root("ip", "netns", "add", SPACE)
    root("ip", "link", "add", OUTSIDE, "type", "veth", "peer", "name", INSIDE, "netns", SPACE)
    root("ip", "addr", "add", HERE + "/24", "dev", OUTSIDE)
    root("ip", "link", "set", OUTSIDE, "up")
    root("ip", "-n", SPACE, "addr", "add", THERE + "/24", "dev", INSIDE)
    root("ip", "-n", SPACE, "link", "set", "lo", "up")
    root("ip", "-n", SPACE, "link", "set", INSIDE, "up")
    if f"{HERE} {NAME}\n" not in Path("/etc/hosts").read_text():
        root("sh", "-c", f"echo '{HERE} {NAME}' >> /etc/hosts")


def shape(road, way, lost=None):
    """The kernel's words for one direction of a road. With a speed set, netem never lets a packet overtake another."""
    delay, *speeds, jitter, loss = ROADS[road]
    return (f"root netem delay {delay}ms {f'{jitter}ms' if jitter else ''} rate {speeds[way == 'down']}mbit limit 20000 "
            f"loss {loss if lost is None else lost}%")


def choose(road):
    root("tc", "qdisc", "del", "dev", OUTSIDE, "root", check=False)
    root("tc", "-n", SPACE, "qdisc", "del", "dev", INSIDE, "root", check=False)
    # The kernel hands this cable up to 64 kB as one packet. Where packets get lost, each must be a real one.
    single = 1 if ROADS[road] and ROADS[road][4] else 65535
    root("ip", "link", "set", "dev", OUTSIDE, "gso_max_segs", single)
    root("ip", "-n", SPACE, "link", "set", "dev", INSIDE, "gso_max_segs", single)
    if ROADS[road]:
        root("tc", "-n", SPACE, "qdisc", "add", "dev", INSIDE, *shape(road, "up").split())
        root("tc", "qdisc", "add", "dev", OUTSIDE, *shape(road, "down").split())


def person(there):
    """Put whoever reads the hub from the address PERSON on a line of its own, as long as `far`, or take that line away.
    It lies on the loopback cable, and nothing but that address is on it. How long it is, is measured by who uses it."""
    root("tc", "qdisc", "del", "dev", "lo", "root", check=False)
    if there:
        root("tc", "qdisc", "add", "dev", "lo", "root", "handle", "1:", "prio", "bands", 4)
        root("tc", "qdisc", "add", "dev", "lo", "parent", "1:4", "netem", "delay", f"{ROADS['far'][0]}ms", "limit", 20000)
        for way in ("src", "dst"):
            root("tc", "filter", "add", "dev", "lo", "parent", "1:", "protocol", "ip", "u32", "match", "ip", way, PERSON + "/32", "flowid", "1:4")


def packets():
    """(sent, lost) on the cable since the road was chosen, both ways together."""
    sent = lost = 0
    for where in (("tc", "-s", "-j", "qdisc", "show", "dev", OUTSIDE), ("tc", "-n", SPACE, "-s", "-j", "qdisc", "show", "dev", INSIDE)):
        for row in json.loads(root(*where).stdout):
            sent, lost = sent + row.get("packets", 0), lost + row.get("drops", 0)
    return sent, lost


def cut(road, off):
    """Lose every packet both ways, or none again. Nobody is told, as when a laptop leaves its network: each side
    finds out by its own time limits and the kernel's repeats."""
    lost = 100 if off else None
    root("sh", "-c", f"tc -n {SPACE} qdisc change dev {INSIDE} {shape(road, 'up', lost)} && "
                     f"tc qdisc change dev {OUTSIDE} {shape(road, 'down', lost)}")


def inside(command, env, cwd, pid=None, cpus=None, **options):
    """Start a program in the namespace as this user. `pid` is where its own process number is written, and `cpus` are
    processors for this one alone."""
    spec = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False)
    with spec:
        json.dump(dict(command=[str(word) for word in command], env=env, cwd=str(cwd), uid=os.getuid(), gid=os.getgid(),
                       groups=os.getgroups(), pid=pid and str(pid), cpus=cpus or CPUS), spec)
    return subprocess.Popen(["sudo", "-n", sys.executable, "-B", str(Path(__file__).resolve()), "enter", spec.name], **options)


def check(road):
    """Measure the road from inside. A road that is not what it claims to be ends the benchmark."""
    asked = inside([sys.executable, "-B", Path(__file__).resolve(), "measure", 500_000 if ROADS[road] and ROADS[road][4] else 3_000_000], dict(PATH="/usr/bin:/bin"), "/",
                   stdout=subprocess.PIPE, text=True)
    said = asked.communicate(timeout=60)[0]
    assert asked.returncode == 0, "the road could not be measured"
    found = json.loads(said)
    want = ROADS[road]
    trip, up, jitter, loss = (2 * want[0], want[1], want[3], want[4]) if want else (0, None, 0, 0)
    # Jitter moves a round trip by twice its size at most, but for one in twenty. Lost packets keep a connection far
    # below the speed of its road: that is what they do to a runner too.
    assert trip - 2 * jitter <= found["round_trip_ms"] <= trip + 2 + 3 * jitter, (road, found)
    assert trip - 2 * jitter <= found["connect_ms"] <= trip + 2 + 3 * jitter, (road, found)
    assert up is None or (.1 if loss else .8) * up <= found["up_mbit"] <= 1.1 * up, (road, found)
    return found


def measure():
    connects = []
    for _ in range(3):
        begin = time.monotonic()
        with socket.create_connection((NAME, ECHO), 10):
            connects.append((time.monotonic() - begin) * 1000)
    with socket.create_connection((NAME, ECHO), 10) as line:
        line.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        trips = []
        for _ in range(11):
            begin = time.monotonic()
            line.sendall(b"\1")
            assert line.recv(1) == b"\1"
            trips.append((time.monotonic() - begin) * 1000)
        size = int(sys.argv[2])
        begin = time.monotonic()
        line.sendall(b"\2" + size.to_bytes(8, "big") + bytes(size))
        assert line.recv(1) == b"\2"
        seconds = time.monotonic() - begin
    print(json.dumps(dict(connect_ms=sorted(connects)[1], round_trip_ms=sorted(trips)[5], up_mbit=size * 8 / seconds / 1e6)))


def enter(path):
    spec = json.loads(Path(path).read_text())
    os.unlink(path)
    space = os.open(f"/run/netns/{SPACE}", os.O_RDONLY)
    os.setns(space, os.CLONE_NEWNET)
    os.close(space)
    if spec["cpus"]:
        os.sched_setaffinity(0, spec["cpus"])
    os.setgroups(spec["groups"])
    os.setgid(spec["gid"])
    os.setuid(spec["uid"])
    os.chdir(spec["cwd"])
    if spec["pid"]:
        part = Path(spec["pid"] + ".part")
        part.write_text(str(os.getpid()))
        part.rename(spec["pid"])
    os.execve(spec["command"][0], spec["command"], spec["env"])


async def relay(hub):
    seen, count = [], 0

    async def pump(reader, writer, number, way):
        try:
            while data := await reader.read(1 << 18):
                seen.append((time.monotonic_ns(), number, way, data))
                writer.write(data)
                await writer.drain()
        except ConnectionError:
            pass
        finally:
            seen.append((time.monotonic_ns(), number, way + " end", b""))
            try:
                writer.write_eof()
            except (OSError, RuntimeError):
                pass

    async def caller(reader, writer):
        nonlocal count
        count += 1
        number = count
        seen.append((time.monotonic_ns(), number, "open", b""))
        try:
            there, back = await asyncio.open_connection("127.0.0.1", hub)
        except OSError:
            writer.close()
            return
        await asyncio.gather(pump(reader, back, number, "up"), pump(there, writer, number, "down"))
        for end in (writer, back):
            end.close()

    async def echo(reader, writer):
        try:
            while word := await reader.read(1):
                if word == b"\2":
                    await reader.readexactly(int.from_bytes(await reader.readexactly(8), "big"))
                writer.write(word)
                await writer.drain()
        except (ConnectionError, asyncio.IncompleteReadError):
            pass
        writer.close()

    servers = [await asyncio.start_server(caller, HERE, PORT), await asyncio.start_server(echo, HERE, ECHO)]
    lines = asyncio.StreamReader()
    await asyncio.get_running_loop().connect_read_pipe(lambda: asyncio.StreamReaderProtocol(lines), sys.stdin)
    print("ready", flush=True)
    while (await lines.readline()).strip() == b"take":
        rows, seen[:] = list(seen), []
        with tempfile.NamedTemporaryFile(suffix=".seen", delete=False) as file:
            pickle.dump(rows, file)
        print(file.name, flush=True)
    for server in servers:
        server.close()


class Half:
    """One direction of one connection, read as HTTP/1.1 however its bytes were cut."""

    def __init__(self, answer):
        self.answer, self.rest, self.message, self.left, self.raw = answer, b"", None, None, False
        self.first = 0
        self.stream = []  # (when, bytes) of an event stream, which may stay open for hours

    def feed(self, at, data, asked):
        """Every message that ended with these bytes. `asked` has the methods still waiting for an answer."""
        done = []
        if self.raw:
            return done
        if not self.rest and self.message is None:
            self.first = at
        self.rest += data
        while True:
            if self.message is None:
                head, found, rest = self.rest.partition(b"\r\n\r\n")
                if not found:
                    return done
                self.rest = rest
                line, *fields = head.decode("latin-1").split("\r\n")
                names = {name.strip().lower(): value.strip() for name, _, value in (field.partition(":") for field in fields)}
                self.message = dict(line=line, headers=names, body=bytearray(), began=self.first, head=len(head) + 4)
                chunked = "chunked" in names.get("transfer-encoding", "").lower()
                self.left = "chunk" if chunked else int(names.get("content-length") or 0)
                if self.answer:
                    status = int(line.split()[1])
                    if status == 101:
                        self.raw = True
                        done.append(self.message | dict(ended=at, status=status))
                        return done
                    if 100 <= status < 200:
                        self.message = None
                        continue
                    if status in (204, 304) or (asked and asked[0] == "HEAD"):
                        self.left = 0
                    elif not chunked and "content-length" not in names:
                        self.left = "close"
            if self.left == "close":
                self.message["body"] += self.rest
                self.rest = b""
                return done
            if isinstance(self.left, int):
                self.message["body"] += self.rest[:self.left]
                taken = min(self.left, len(self.rest))
                self.rest, self.left = self.rest[taken:], self.left - taken
                if self.left:
                    return done
            else:
                size, found, rest = self.rest.partition(b"\r\n")
                if not found:
                    return done
                length = int(size.split(b";")[0], 16)
                if len(rest) < length + 2:
                    return done
                if self.answer and self.message["headers"].get("content-type", "").startswith("text/event-stream"):
                    self.stream.append((at, rest[:length]))
                else:
                    self.message["body"] += rest[:length]
                self.rest = rest[length + 2:]
                if length:
                    continue
            message = self.message | dict(ended=at)
            if self.answer:
                message["status"] = int(message["line"].split()[1])
                if asked:
                    asked.pop(0)
            done.append(message)
            self.message, self.first = None, at


class Reader:
    """Turns what the relay saw into requests, each with the answer it got. What the hub said on event streams is in
    `told`, as (when, event, data), until somebody takes it from there."""

    def __init__(self):
        self.lines, self.told = {}, []

    def listen(self, line):
        for at, data in line["down"].stream:
            *frames, line["said"] = (line["said"] + data).split(b"\n\n")
            for frame in frames:
                fields = dict(part.split(b": ", 1) for part in frame.split(b"\n") if b": " in part and part[:1] != b":")
                if b"event" in fields:
                    self.told.append((at, fields[b"event"].decode(), json.loads(fields[b"data"])))
        line["down"].stream.clear()

    def read(self, rows):
        """(finished requests, connections opened, bytes up, bytes down) of these rows. A request counts once its
        answer has ended, so the runner's own open stream is not among them; its bytes are."""
        finished, opened, up, down = [], 0, 0, 0
        for at, number, what, data in rows:
            if what == "open":
                opened += 1
                self.lines[number] = dict(up=Half(False), down=Half(True), asked=[], waiting=[], said=b"")
                continue
            line = self.lines[number]
            if what == "up":
                up += len(data)
                for message in line["up"].feed(at, data, None):
                    method, path, _ = message["line"].split(" ", 2)
                    line["asked"].append(method)
                    line["waiting"].append(dict(method=method, path=path, began=message["began"], arrived=message["ended"],
                                                head=message["head"], body=bytes(message["body"]), connection=number))
            elif what == "down":
                down += len(data)
                for message in line["down"].feed(at, data, line["asked"]):
                    one = line["waiting"].pop(0) | dict(answered=message["ended"], status=message["status"])
                    if one["path"].endswith("/jobs/claim"):
                        one["answer"] = bytes(message["body"])  # it names the turn that was given out
                    finished.append(one)
                self.listen(line)
        return finished, opened, up, down


if __name__ == "__main__":
    if sys.argv[1] == "relay":
        asyncio.run(relay(int(sys.argv[2])))
    elif sys.argv[1] == "measure":
        measure()
    else:
        enter(sys.argv[2])
