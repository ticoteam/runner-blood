"""A link with a delay in front of a server. Usage: link.py PORT DELAY_MS [LOG].

Every byte arrives DELAY_MS later in each direction, and the first bytes of a
connection wait one round trip more, as they would for its handshake. LOG gets
one line for each connection, request, reply and end, on the monotonic clock."""
import asyncio
import json
import re
import sys
import time

LOG = open(sys.argv[3], "w", buffering=1) if len(sys.argv) > 3 else None
ASK = re.compile(rb"(GET|POST|PUT|PATCH|DELETE) (\S+) HTTP")
KEY = re.compile(rb"(?i)\r\nidempotency-key: ([^\r]+)")


def note(link, what, path="", key=""):
    if LOG:
        LOG.write(json.dumps([time.monotonic_ns(), link, what, path, key]) + "\n")


def heard(link, data, up):
    if up and (ask := ASK.match(data)):
        key = KEY.search(data)
        note(link, "ask", ask[2].decode(), key[1].decode() if key else "")
    elif not up and data.startswith(b"HTTP/1.1"):
        note(link, "reply")


async def carry(reader, writer, delay, link, up, extra=0):
    loop, line = asyncio.get_running_loop(), asyncio.Queue()

    async def deliver():
        while True:
            due, data = await line.get()
            await asyncio.sleep(max(0, due - loop.time()))
            if data is None:
                writer.close()
                return
            writer.write(data)

    task = asyncio.create_task(deliver())
    data = b"start"
    while data:
        try:
            data = await reader.read(262144)
        except OSError:
            data = b""
        if data:
            heard(link, data, up)
        else:
            note(link, "runner ends" if up else "hub ends")
        line.put_nowait((loop.time() + delay + extra, data or None))
        extra = 0
    await task


async def watch():
    """Say when this process itself was late, so that nobody blames the runner for it."""
    while True:
        due = time.monotonic_ns() + 5000000
        await asyncio.sleep(.005)
        if (late := time.monotonic_ns() - due) > 8000000:
            note(0, "late", str(late / 1e6))


async def main():
    port, delay = int(sys.argv[1]), float(sys.argv[2]) / 1000

    count = 0
    watching = asyncio.create_task(watch())

    async def serve(reader, writer):
        nonlocal count
        count += 1
        link = count
        note(link, "open")
        up = await asyncio.open_connection("127.0.0.1", port)
        await asyncio.gather(carry(reader, up[1], delay, link, True, 2 * delay), carry(up[0], writer, delay, link, False),
                             return_exceptions=True)

    server = await asyncio.start_server(serve, "127.0.0.1", 0)
    print(server.sockets[0].getsockname()[1], flush=True)
    await server.serve_forever()
    watching.cancel()


asyncio.run(main())
