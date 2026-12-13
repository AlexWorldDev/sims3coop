import asyncio
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from third_party.sims3_mcp.dbpf import PackageWriter
from sims3coop.checkpoints import make_archive
from sims3coop.kit import SCRIPT, ENGINE, digest
from sims3coop.pairing import address, discover, pin
from sims3coop.quick_setup import prepare, publish, find_game, cities, VERSION
from sims3coop.quick_room import Room, join, follow
from sims3coop.quick_ui import session
from sims3coop.save_check import set_blocked
from sims3coop.session import tree_hash


def native_file(payload):
    writer = PackageWriter()
    writer.add(1, 0, 1, payload)
    return writer.build()


class QuickTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name).resolve()
        self.game = self.root / "TS3/Game/Bin"
        self.game.mkdir(parents=True)
        (self.game / "TS3W.exe").write_bytes(b"fixture")
        (self.game / "skuversion.txt").write_text("GameVersion = " + VERSION)
        self.kit = self.root / "kit"
        self.kit.mkdir()
        for name in (SCRIPT, ENGINE):
            (self.kit / name).write_bytes(name.encode())
        self.hashes = {n: digest(self.kit / n) for n in (SCRIPT, ENGINE)}
        (self.kit / "hashes.json").write_text(json.dumps(self.hashes))
        self.logs = []
        self.saves = self.root / "Игрок/Saves"
        self.other = self.root / "Ноутбук/Saves"
        self.other.mkdir(parents=True)
        self.save = self.saves / "Город.sims3"
        self.save.mkdir(parents=True)
        (self.save / "Meta.data").write_bytes(native_file(b"meta"))
        (self.save / "TravelDB.package").write_bytes(native_file(b"world data"))
        import os
        (self.save / "Town.nhd").write_bytes(native_file(os.urandom(600000)))
        self.original = tree_hash(self.save)
        for saves in (self.saves, self.other):
            mods = saves.parent / "Mods"
            (mods / "Packages").mkdir(parents=True)
            (mods / "Resource.cfg").write_text("Priority 500\nPackedFile Packages/*.package\n")
            for n in (SCRIPT, ENGINE):
                (mods / "Packages" / n).write_bytes(n.encode())

    def setup_pair(self):
        with patch("sims3coop.quick_setup.install_kit") as install:
            self.host = prepare(self.game, self.saves, self.root / "h", self.logs.append, lambda: None, self.save, self.kit)
            self.guest = prepare(self.game, self.other, self.root / "g", self.logs.append, lambda: None, kit=self.kit)
            install.assert_not_called()

    async def open_room(self):
        self.setup_pair()
        room = Room(self.host, "127.0.0.1", self.logs.append, 0, 0)
        await room.start()
        self.addAsyncCleanup(room.close)
        return room

    def test_find_game_guard_and_city_selection(self):
        self.assertEqual(find_game(self.game), str(self.game))
        self.assertEqual(cities(self.saves), [self.save])
        with self.assertRaisesRegex(ValueError, "running"):
            prepare(self.game, self.saves, self.root / "h", self.logs.append,
                    lambda: self.block(), self.save, self.kit)
        self.assertFalse((self.root / "h").exists())
        self.assertEqual(pin("0000 1234"), "00001234")
        for value in ("1234567", "12e45678", "123456789"):
            with self.assertRaises(ValueError):
                pin(value)
        for value in ("8.8.8.8", "255.255.255.255", "0.0.0.0", "evil.example"):
            with self.assertRaises(ValueError):
                address(value)

    @staticmethod
    def block():
        raise ValueError("running")

    async def test_real_tcp_discovery_pair_and_auto_checkpoint(self):
        room = await self.open_room()
        self.assertEqual(await discover(room.discovery_port, ["127.0.0.1"]), "127.0.0.1")
        link = await join(self.guest, room.ip, room.code, self.logs.append, lambda: None, room.port, room.game_port)
        self.addAsyncCleanup(link.close)
        self.assertEqual(tree_hash(self.guest["save"]), self.original)
        self.assertEqual(Path(self.guest["save"]).name, Path(self.host["save"]).name)
        self.assertNotEqual(self.save, Path(self.host["save"]))
        invite = json.loads(Path(self.guest["invite"]).read_text())
        self.assertEqual(invite, self.host["guest"])
        self.assertNotIn(self.host["server"]["keys"]["one"], json.dumps(invite))
        self.assertNotIn(room.code, str(self.logs))
        task = asyncio.create_task(follow(link, self.other, self.logs.append))
        try:
            cid = "deadbeefab123456"
            new = self.saves / f"Coop_{cid}.sims3"
            new.mkdir()
            (new / "Town.nhd").write_bytes(native_file(b"fresh"))
            (new / "Meta.data").write_bytes(native_file(b"metadata"))
            path = self.root / "checkpoint.zip"
            metadata = {"id": cid, "epoch": "session", "revision": 8}
            info = make_archive(new, path, metadata)
            store = room.server.store
            store.begin(cid, info["size"], info["sha256"], metadata)
            store.chunk(cid, 0, path.read_bytes())
            store.commit(cid)
            async with asyncio.timeout(10):
                while not (Path(self.guest["backups"]) / new.name).exists():
                    if task.done():
                        task.result()
                    await asyncio.sleep(.05)
            self.assertTrue(room.claimed)
            self.assertEqual(tree_hash(Path(self.guest["backups"]) / new.name), tree_hash(new))
            self.assertFalse((self.other / new.name).exists())
            self.assertEqual(tree_hash(self.save), self.original)
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def test_laptop_provides_city_and_receives_future_saves_outside_profile(self):
        host = prepare(self.game, self.other, self.root / "h", self.logs.append, lambda: None,
                       kit=self.kit, guest_city=True)
        guest = prepare(self.game, self.saves, self.root / "g", self.logs.append, lambda: None,
                        self.save, self.kit, guest_city=True)
        self.assertEqual((host["player"], guest["player"]), ("one", "two"))
        self.assertNotIn("server", guest)
        self.assertNotIn("invite", host)
        before = tree_hash(self.saves)
        room = Room(host, "127.0.0.1", self.logs.append, 0, 0, closed=lambda: None)
        await room.start()
        self.addAsyncCleanup(room.close)
        self.assertFalse(room.ready.is_set())
        link = await join(guest, room.ip, room.code, self.logs.append, lambda: None, room.port, room.game_port)
        self.addAsyncCleanup(link.close)
        await asyncio.wait_for(room.ready.wait(), 3)
        self.assertEqual(tree_hash(host["save"]), self.original)
        self.assertEqual(tree_hash(guest["save"]), self.original)
        self.assertEqual(json.loads(Path(guest["invite"]).read_text()), host["guest"])
        self.assertEqual(host["server"]["manifest"]["save_sha256"], self.original)
        self.assertFalse((self.root / "g/room/server.json").exists())
        task = asyncio.create_task(follow(link, self.saves, self.logs.append))
        try:
            cid = "abcd12340000eeee"
            new = self.other / f"Coop_{cid}.sims3"
            new.mkdir()
            (new / "Town.nhd").write_bytes(native_file(b"new desktop world"))
            (new / "Meta.data").write_bytes(native_file(b"new desktop metadata"))
            path = self.root / "checkpoint.zip"
            metadata = {"id": cid, "epoch": "session", "revision": 8}
            info = make_archive(new, path, metadata)
            store = room.server.store
            store.begin(cid, info["size"], info["sha256"], metadata)
            store.chunk(cid, 0, path.read_bytes())
            store.commit(cid)
            backup = Path(guest["backups"]) / new.name
            async with asyncio.timeout(10):
                while not backup.exists():
                    if task.done():
                        task.result()
                    await asyncio.sleep(.05)
            self.assertEqual(tree_hash(backup), tree_hash(new))
            self.assertFalse((self.saves / new.name).exists())
            self.assertEqual(tree_hash(self.saves), before)
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def test_different_directions_fail_before_download(self):
        room = await self.open_room()
        self.guest["guest_city"] = True
        with self.assertRaisesRegex(ValueError, "Город гостя"):
            await join(self.guest, room.ip, room.code, self.logs.append, lambda: None, room.port, room.game_port)
        self.assertFalse(room.claimed)
        self.assertEqual(cities(self.other), [])
        self.assertFalse((self.root / "g/guest.json").exists())

    async def test_guest_can_reject_a_known_bad_city_before_install(self):
        room = await self.open_room()
        with patch("sims3coop.save_check.WORKSPACE", self.root):
            set_blocked(self.original, True)
            with self.assertRaisesRegex(ValueError, "заблокирован"):
                await join(self.guest, room.ip, room.code, self.logs.append, lambda: None,
                           room.port, room.game_port)
        self.assertFalse(list(self.other.iterdir()))
        self.assertFalse((self.root / "g/guest.json").exists())
        self.assertEqual(tree_hash(self.save), self.original)

    async def test_wrong_code_and_content_cannot_fetch_invite_or_city(self):
        room = await self.open_room()
        wrong = f"{(int(room.code) + 1) % 100000000:08d}"
        with self.assertRaisesRegex(ValueError, "код"):
            await join(self.guest, room.ip, wrong, self.logs.append, lambda: None, room.port, room.game_port)
        await asyncio.sleep(.1)
        self.guest["content"] = "0"*64
        self.guest["groups"]["Mods"] = "0"*64
        with self.assertRaisesRegex(ValueError, "Mods"):
            await join(self.guest, room.ip, room.code, self.logs.append, lambda: None, room.port, room.game_port)
        self.assertFalse((self.root / "g/guest.json").exists())
        self.assertEqual(cities(self.other), [])
        self.assertFalse(room.claimed)

    async def test_discovery_retries_udp_reset_and_offers_manual_ip(self):
        room = await self.open_room()
        loop = asyncio.get_running_loop()
        receive = loop.sock_recvfrom
        calls = 0
        async def reset_once(*args):
            nonlocal calls
            calls += 1
            if calls == 1:
                raise ConnectionResetError(10054, "UDP reset")
            return await receive(*args)
        with patch.object(loop, "sock_recvfrom", reset_once):
            self.assertEqual(await discover(room.discovery_port, ["127.0.0.1"]), "127.0.0.1")
        with patch.object(loop, "sock_recvfrom", side_effect=ConnectionResetError(10054, "reset")):
            with self.assertRaisesRegex(ValueError, "IP"):
                await discover(room.discovery_port, ["127.0.0.1"])
        link = await join(self.guest, room.ip, room.code, self.logs.append, lambda: None, room.port, room.game_port)
        await link.close()
        self.assertEqual(tree_hash(self.guest["save"]), self.original)

    async def test_guest_started_game_before_install_cannot_overwrite_or_reuse_code(self):
        room = await self.open_room()
        with self.assertRaisesRegex(ValueError, "running"):
            await join(self.guest, room.ip, room.code, self.logs.append, self.block, room.port, room.game_port)
        self.assertTrue(room.claimed)
        self.assertFalse(room.transfer.is_serving())
        self.assertEqual(cities(self.other), [])
        self.assertFalse((self.root / "g/guest.json").exists())

    async def test_stop_interrupts_pending_setup(self):
        stop, started = threading.Event(), asyncio.Event()
        async def stalled(*args):
            started.set()
            await asyncio.sleep(30)
        with patch("sims3coop.quick_ui.join", stalled):
            worker = asyncio.create_task(session({"player": "two"}, "", "12345678", self.logs.append, stop, self.block))
            await asyncio.wait_for(started.wait(), 2)
            stop.set()
            await asyncio.wait_for(worker, 2)
        self.assertFalse(any(isinstance(m, tuple) for m in self.logs))

    def test_conflict_reuse_and_corruption(self):
        self.setup_pair()
        name = Path(self.host["save"]).name
        old = self.other / name
        old.mkdir()
        (old / "Meta.data").write_bytes(b"local")
        args = (self.host["archive"], self.other, self.host["sha"], name)
        with self.assertRaises(ValueError):
            publish(*args, expected="0"*64)
        self.assertEqual(cities(self.other), [old])
        new = publish(*args, expected=self.original)
        self.assertNotEqual(new, old)
        self.assertEqual(publish(*args, expected=self.original), new)
        self.assertEqual((old / "Meta.data").read_bytes(), b"local")
        with self.assertRaises(ValueError):
            publish(*args[:-1], "../Coop_0000000000.sims3")

    def test_unrelated_files_are_not_exported(self):
        (self.save / "private.txt").write_text("test")
        with self.assertRaisesRegex(ValueError, "посторонние"):
            self.setup_pair()
