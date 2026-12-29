"""A link with a delay in front of the stand-in hub. Usage: link.py HUB_PORT DELAY_MS.

Every byte arrives DELAY_MS later in each direction, and the first bytes of a
connection wait one round trip more, as they would for its handshake."""
import asyncio
import sys


async def carry(reader, writer, delay, extra=0):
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
        line.put_nowait((loop.time() + delay + extra, data or None))
        extra = 0
    await task


async def main():
    port, delay = int(sys.argv[1]), float(sys.argv[2]) / 1000

    async def serve(reader, writer):
        up = await asyncio.open_connection("127.0.0.1", port)
        await asyncio.gather(carry(reader, up[1], delay, 2 * delay), carry(up[0], writer, delay), return_exceptions=True)

    server = await asyncio.start_server(serve, "127.0.0.1", 0)
    print(server.sockets[0].getsockname()[1], flush=True)
    await server.serve_forever()


asyncio.run(main())
