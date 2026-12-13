"""Frozen build smoke test. Never touches the player's profile or launches TS3."""
import asyncio
from pathlib import Path
import tempfile

from third_party.sims3_mcp.dbpf import PackageWriter
from .checkpoints import make_archive
from .kit import ENGINE, SCRIPT
from .pairing import discover
from .quick_room import Room, follow, join
from .quick_setup import prepare
from .recovery import disable_coop, script_only
from .session import tree_hash


def native_file(payload):
    writer = PackageWriter()
    writer.add(1, 0, 1, payload)
    return writer.build()


class DemoReview:
    """Only approve the single known test file in these temporary profiles."""
    def show(self, kind, *args):
        pass

    async def decide(self, kind, rows, *plan):
        if (len(rows) != 1 or rows[0][0] != "DCCache" or not rows[0][1]
                or rows[0][1][0] != "Demo.dbc" or rows[0][2] is not None):
            raise ValueError("Unexpected files in demo")
        if kind == "choose":
            return "to_guest", [0]
        if kind != "approve" or plan != ("to_guest", [0]):
            raise ValueError("Unexpected proposal in demo")
        return True


async def demo(game):
    with tempfile.TemporaryDirectory() as work:
        root = Path(work).resolve()
        source = root / "Хост/Saves/Сансет.sims3"
        source.mkdir(parents=True)
        (source / "Meta.data").write_bytes(native_file(b"fixture"))
        (source / "Town.nhd").write_bytes(native_file(b"initial"))
        saves = root / "Гость/Saves"
        saves.parent.mkdir()
        # A real profile retains Options.ini even after all mods are removed.
        (saves.parent / "Options.ini").write_bytes(b"fullscreen = 0\r\n")
        sample = source.parent.parent / "DCCache/Demo.dbc"
        sample.parent.mkdir()
        sample.write_bytes(b"demo-content")
        host = prepare(game, source.parent, root / "one", print, lambda: None, source, review=DemoReview())
        guest = prepare(game, saves, root / "two", print, lambda: None, review=DemoReview())
        room = Room(host, "127.0.0.1", print, 0, 0, closed=lambda: None)
        await room.start()
        link = task = None
        try:
            ip = await discover(room.discovery_port, ["127.0.0.1"])
            link = await join(guest, ip, room.code, print, lambda: None, room.port, room.game_port)
            if (saves.parent / "DCCache/Demo.dbc").read_bytes() != sample.read_bytes() or host["content"] != guest["content"]:
                raise ValueError("Content transfer mismatch")
            print("MATCH:ok")
            if tree_hash(source) != tree_hash(guest["save"]) or tree_hash(source) != tree_hash(host["save"]):
                raise ValueError("City mismatch in quick setup")
            initial = tree_hash(saves)
            task = asyncio.create_task(follow(link, saves, print))
            cid = "abcd12340000eeee"
            city = source.parent / f"Coop_{cid}.sims3"
            city.mkdir()
            (city / "Town.nhd").write_bytes(native_file(b"updated"))
            (city / "Meta.data").write_bytes(native_file(b"fixture"))
            archive = root / "save.zip"
            metadata = {"id": cid, "epoch": "quick-demo", "revision": 5}
            info = make_archive(city, archive, metadata)
            store = room.server.store
            store.begin(cid, info["size"], info["sha256"], metadata)
            store.chunk(cid, 0, archive.read_bytes())
            store.commit(cid)
            async with asyncio.timeout(15):
                while not (Path(guest["backups"]) / city.name).exists():
                    if task.done():
                        task.result()
                    await asyncio.sleep(.1)
            if tree_hash(Path(guest["backups"]) / city.name) != tree_hash(city) or tree_hash(saves) != initial:
                raise ValueError("Checkpoint mismatch in quick setup")
            print("GUARD:ok")
        finally:
            if task:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
            if link:
                await link.close()
            await room.close()
        # Reverse the source on the same pair of profiles. The guest should
        # never install desktop checkpoints into its own live Saves folder.
        original = saves / "Свой.sims3"
        original.mkdir()
        (original / "Meta.data").write_bytes(native_file(b"guest metadata"))
        (original / "Town.nhd").write_bytes(native_file(b"guest city"))
        desktop = prepare(game, source.parent, root / "desktop", print, lambda: None, guest_city=True)
        laptop = prepare(game, saves, root / "laptop", print, lambda: None, original, guest_city=True)
        before = tree_hash(saves)
        reverse = Room(desktop, "127.0.0.1", print, 0, 0, closed=lambda: None)
        await reverse.start()
        link = task = None
        try:
            link = await join(laptop, reverse.ip, reverse.code, print, lambda: None, reverse.port, reverse.game_port)
            await asyncio.wait_for(reverse.ready.wait(), 10)
            if tree_hash(desktop["save"]) != tree_hash(original):
                raise ValueError("Guest city mismatch")
            task = asyncio.create_task(follow(link, saves, print))
            store = reverse.server.store
            store.begin(cid, info["size"], info["sha256"], metadata)
            store.chunk(cid, 0, archive.read_bytes())
            store.commit(cid)
            backup = Path(laptop["backups"]) / city.name
            async with asyncio.timeout(15):
                while not backup.exists():
                    if task.done():
                        task.result()
                    await asyncio.sleep(.1)
            if tree_hash(backup) != tree_hash(city) or tree_hash(saves) != before:
                raise ValueError("Guest backup affected live saves")
        finally:
            if task:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
            if link:
                await link.close()
            await reverse.close()
        print("GUEST-CITY:ok")
        packages = saves.parent / "Mods/Packages"
        disable_coop(saves)
        script_only(saves)
        if (packages / ENGINE).exists() or not (packages / SCRIPT).is_file() or tree_hash(saves) != before:
            raise ValueError("Script isolation affected saves or left engine overrides")
        print("SCRIPT-ONLY:ok")
    print("QUICK:ok")
