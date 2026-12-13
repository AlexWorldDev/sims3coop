"""Exercise the full v2 control/save path with an explicitly synthetic engine."""
import asyncio
import json
from pathlib import Path
import tempfile

from .authoritative_client import AuthoritativeClient, run_host, run_mirror
from .authoritative_net import AuthoritativeServer
from .checkpoints import restore_archive
from .reference_engine import ReferenceEngine, ReferenceMirror
from .session_v2 import create_session


async def demo():
    print("PROTOCOL V2 DEMO: SYNTHETIC ENGINE, NOT THE SIMS 3", flush=True)
    with tempfile.TemporaryDirectory(prefix="sims3coop-v2-") as temporary:
        root = Path(temporary)
        manifest = {"protocol": 2, "game_version": "1.67.2.024037", "save_sha256": "0" * 64, "content_sha256": "1" * 64}
        config, host_invite, guest_invite = create_session(manifest, root / "keys")
        server = AuthoritativeServer(config, root / "server")
        listener = await asyncio.start_server(server.handle, "127.0.0.1", 0, limit=65536)
        port = listener.sockets[0].getsockname()[1]
        host = guest = None
        tasks = []
        try:
            host = await AuthoritativeClient.open("127.0.0.1", port, host_invite, "101")
            engine = ReferenceEngine(save_root=root / "native")
            tasks.append(asyncio.create_task(run_host(host, engine, root / "archives")))
            guest = await AuthoritativeClient.open("127.0.0.1", port, guest_invite, "202")
            mirror = ReferenceMirror()
            tasks.append(asyncio.create_task(run_mirror(guest, mirror)))
            await guest.wait_world(lambda v: v["status"] == "ready")
            print("1. Two owners, different households, one host simulation", flush=True)
            await host.vote_speed(1)
            await guest.vote_speed(1)
            outcome = await guest.intent({"kind": "interact", "actor": "2001", "target": "obj:coffee", "definition": "Synthetic.DrinkCoffee"}, request="coffee-once")
            if outcome["status"] != "completed":
                raise ValueError("synthetic interaction was not accepted")
            await guest.wait_world(lambda v: v["world"]["objects"][0]["state"]["uses"] == 1)
            print("2. Interaction, object state, motive, funds and clock replicated", flush=True)
            await guest.intent({"kind": "move_object", "target": "obj:coffee", "position": [2505, 0, 501]})
            await guest.wait_world(lambda v: v["world"]["objects"][0]["position"] == [2505, 0, 501])
            checkpoint = await guest.checkpoint("demo-save", timeout=15)
            print("3. Commands drained, both mirrors acknowledged pause, checkpoint committed", flush=True)
            archive = root / "download.zip"
            digest = await guest.download("demo-save", archive)
            restored = root / "restored.sims3"
            restore_archive(archive, restored, digest)
            data = json.loads((restored / "SYNTHETIC_NOT_A_SIMS_SAVE.nhd").read_text())
            if data["households"][1]["funds"] != 16995 or data["objects"][0]["state"]["uses"] != 1:
                raise ValueError("checkpoint state did not survive roundtrip")
            print("4. Checkpoint downloaded, hash verified, restored into a new directory", flush=True)
            print("PASS: protocol v2 interaction/object/time/save pipeline; native gameplay still pending", flush=True)
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            listener.close()
            try:
                await asyncio.gather(*(client.close() for client in (host, guest) if client),
                                     return_exceptions=True)
            finally:
                await server.close()
                await listener.wait_closed()
