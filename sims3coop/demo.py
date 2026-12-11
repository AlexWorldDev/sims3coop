"""Network demonstration with synthetic data. This never launches or validates TS3."""
import asyncio
import secrets

from .client import connect
from .server import Server


async def demo(seconds=3):
    if not 0.5 <= seconds <= 60:
        raise ValueError("Demo duration must be between 0.5 and 60 seconds")
    manifest = {"protocol": 1, "game_version": "1.67.2.024037",
                "save_sha256": "0" * 64, "content_sha256": "1" * 64}
    invite = {"session": secrets.token_hex(16), "secret": secrets.token_hex(32), "manifest": manifest}
    server = Server(invite)
    listener = await asyncio.start_server(server.handle, "127.0.0.1", 0, limit=65536)
    port = listener.sockets[0].getsockname()[1]
    channels = []
    print("NETWORK DEMO — synthetic households, no game integration", flush=True)
    try:
        for player, household in (("one", "101"), ("two", "202")):
            channels.append(await connect("127.0.0.1", port, invite, player, household, manifest))
        received = [0, 0]

        async def watch(index):
            while True:
                body = await channels[index].receive()
                if body.get("type") == "error":
                    raise ValueError(body["message"])
                for snapshot in body.get("households", []):
                    assert snapshot["household"] != ("101" if index == 0 else "202")
                    received[index] += 1

        watchers = [asyncio.create_task(watch(i)) for i in range(2)]
        try:
            for tick in range(int(seconds * 4)):
                for i, channel in enumerate(channels):
                    if watchers[i].done():
                        watchers[i].result()
                    await channel.send({"type": "snapshot", "household": "101" if i == 0 else "202",
                                        "tick": tick, "funds": 16000 + i * 1000,
                                        "sims": [{"id": str(1001 + i), "lot": str(11 + i * 100),
                                                  "position": [i * 2000 + tick, 0, i * 1500]}]})
                await asyncio.sleep(0.25)
            if min(received) == 0:
                raise ValueError("No remote state received")
            print(f"PASS: two players, different households/lots, remote updates {received}")
            print("This result verifies the TCP relay only; full Sims gameplay is not implemented.")
        finally:
            for task in watchers:
                task.cancel()
            await asyncio.gather(*watchers, return_exceptions=True)
    finally:
        for channel in channels:
            channel.writer.close()
            await channel.writer.wait_closed()
        listener.close()
        await listener.wait_closed()
        await server.close()
