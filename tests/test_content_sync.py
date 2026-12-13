import asyncio
import hashlib
import json
import os
from pathlib import Path
import unittest

from sims3coop.cli import inventory, verify_player
from sims3coop.content_sync import (checked_path, scan, receive_file,
                                    validate_plan, apply_batch)
from sims3coop.kit import SCRIPT
from sims3coop.quick_setup import prepare, VERSION
from sims3coop.quick_room import Room, join
from sims3coop.session import tree_hash
from types import SimpleNamespace
from test_quick import QuickTests as _Fixtures

# Reuse fixture creation without exposing a second test suite to unittest.
setup_profiles = _Fixtures.setUp
del _Fixtures


class Decisions:
    def __init__(self, actions=()):
        self.actions = list(actions)
        self.events = []
        self.requests = []

    def show(self, kind, *data):
        self.events.append((kind, data))

    async def decide(self, kind, *args):
        self.requests.append((kind, args))
        return self.actions.pop(0)


class TransferTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        setup_profiles(self)
        self.left = self.saves.parent / "Mods/Packages"
        self.right = self.other.parent / "Mods/Packages"
        (self.root / "state").mkdir()

    async def room(self, actions, approvals, reverse=False):
        self.hui, self.gui = Decisions(approvals), Decisions(actions)
        self.host = prepare(self.game, self.saves if not reverse else self.other, self.root / "host",
                            self.logs.append, lambda: None, None if reverse else self.save,
                            self.kit, guest_city=reverse, review=self.hui)
        self.guest = prepare(self.game, self.other if not reverse else self.saves, self.root / "guest",
                             self.logs.append, lambda: None, self.save if reverse else None,
                             self.kit, guest_city=reverse, review=self.gui)
        room = Room(self.host, "127.0.0.1", self.logs.append, 0, 0, closed=lambda: None)
        await room.start()
        self.assertIsNone(room.server)
        self.addAsyncCleanup(room.close)
        link = await asyncio.wait_for(join(self.guest, room.ip, room.code, self.logs.append, lambda: None,
                                           room.port, room.game_port), 15)
        self.addAsyncCleanup(link.close)
        await asyncio.wait_for(room.ready.wait(), 3)
        for data, command in ((self.host, "authority-host"), (self.guest, "authority-join")):
            verify_player(SimpleNamespace(command=command, invite=data["invite"], save=data["save"],
                                           inventory=data["inventory"], game_version=VERSION))
            self.assertEqual(tree_hash(data["save"]), self.original)
        self.assertEqual(self.host["content"], self.guest["content"])
        self.assertEqual(self.host["groups"], self.guest["groups"])

    async def test_complete_reconciliation_both_directions_backups_and_rejected_request(self):
        (self.left / "A.package").write_bytes(os.urandom(600000))
        (self.right / "A.package").write_bytes(b"old")
        (self.left / "B.package").write_bytes(b"host only")
        (self.right / "C.package").write_bytes(b"guest only")
        (self.left / "D.package").write_bytes(b"remove host")
        (self.right / "E.package").write_bytes(b"remove guest")
        await self.room([("drop_host", [0]), ("to_guest", [0, 1]), ("to_host", [0]),
                         ("drop_host", [0]), ("drop_guest", [0])], [False, True, True, True, True])
        self.assertEqual(len(self.hui.requests), 5)
        self.assertEqual((self.left / "A.package").stat().st_size, 600000)
        for name in ("A.package", "B.package", "C.package"):
            self.assertEqual((self.left / name).read_bytes(), (self.right / name).read_bytes())
        self.assertFalse((self.left / "D.package").exists())
        self.assertFalse((self.right / "E.package").exists())
        copies = list(self.root.glob("*/file-backups/*/Mods/Packages/*.package"))
        self.assertEqual(sorted(p.read_bytes() for p in copies), [b"old", b"remove guest", b"remove host"])
        self.assertTrue(any(kind == "file" for kind, _ in self.gui.events))
        self.assertTrue(any(kind == "diff" for kind, _ in self.gui.events))
        self.assertEqual(self.gui.events[-1][0], "match")

    async def test_add_missing_root_and_nested_file_when_guest_provides_city(self):
        nested = self.saves.parent / "InstalledWorlds/Города/Остров.world"
        nested.parent.mkdir(parents=True)
        nested.write_bytes(b"world")
        await self.room([("to_host", [0])], [True], reverse=True)
        self.assertEqual((self.other.parent / "InstalledWorlds/Города/Остров.world").read_bytes(), b"world")
        self.assertEqual(self.host["player"], "one")

    async def test_matching_inventory_needs_no_prompts(self):
        await self.room([], [])
        self.assertFalse(self.hui.requests or self.gui.requests)
        expected = inventory([self.game.parent.parent, self.saves.parent / "Mods"])
        self.assertEqual(json.loads(Path(self.host["inventory"]).read_text()), expected)

    async def test_unsafe_targets_are_rejected(self):
        data = {"saves": str(self.saves), "inventory": str(self.root / "state/i.json"), "game": str(self.game)}
        for name in ("../A.package", "/A.package", "C:/A.package", "x:y.world", "A.ini",
                     "foo/../A.package", "NUL.package", "foo\\A.package", "Packages/"+SCRIPT):
            with self.assertRaises(ValueError, msg=name):
                checked_path(data, "Mods", name)
        with self.assertRaises(ValueError):
            checked_path(data, "Saves", "A.package")
        with self.assertRaises(ValueError):
            validate_plan([("Mods", ("A.package", 2, "a"*64), None)], "to_host", [0])
        with self.assertRaises(ValueError):
            validate_plan([], "drop_guest", [-1])

    async def test_bad_or_truncated_transfer_preserves_original(self):
        data = {"saves": str(self.saves), "inventory": str(self.root / "state/i.json"), "game": str(self.game)}
        target = self.left / "test.package"
        target.write_bytes(b"before")
        local = ("Packages/test.package", 6, hashlib.sha256(b"before").hexdigest())
        source = (local[0], 5, hashlib.sha256(b"after").hexdigest())
        class Broken:
            async def read(self):
                return b"error"
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            await receive_file(Broken(), data, self.root / "b", "Mods", local, source, lambda: None)
        class Interrupted:
            chunks = iter((b"af", b""))

            async def read(self):
                return next(self.chunks)
        with self.assertRaises(EOFError):
            await receive_file(Interrupted(), data, self.root / "b", "Mods", local, source, lambda: None)
        self.assertEqual(target.read_bytes(), b"before")
        self.assertFalse(list(self.left.glob("*.tmp")))

    async def test_file_changed_after_review_is_never_deleted(self):
        data = {"saves": str(self.saves), "inventory": str(self.root / "state/i.json"),
                "game": str(self.game), "player": "one"}
        target = self.left / "stale.package"
        target.write_bytes(b"old")
        scan(data, self.logs.append)
        target.write_bytes(b"new")
        row = data["index"]["Mods", "packages/stale.package"]
        with self.assertRaisesRegex(ValueError, "изменился"):
            await apply_batch(None, data, [("Mods", row, None)], "drop_host", [0], self.logs.append, lambda: None)
        self.assertEqual(target.read_bytes(), b"new")
