import hashlib
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

from sims3coop.checkpoints import make_archive
from sims3coop.quick_setup import publish, prepare
from sims3coop.save_check import blocked, check_dbpf, inspect_city, set_blocked, validate_city
from sims3coop.session import tree_hash
from third_party.sims3_mcp.dbpf import PackageWriter


def dbpf(payload=b"contents"):
    writer = PackageWriter()
    writer.add(1, 0, 1, payload)
    return writer.build()


class SaveCheckTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.enterContext(patch("sims3coop.save_check.WORKSPACE", self.root))
        self.city = self.root / "old/Saves/Город.sims3"
        self.city.mkdir(parents=True)
        self.saves = self.root / "new/Saves"
        self.saves.mkdir(parents=True)
        self.world = self.city / "Sunset Valley.nhd"
        self.world.write_bytes(dbpf())
        (self.city / "Meta.data").write_bytes(dbpf(b"meta"))
        (self.city / "TravelDB.package").write_bytes(dbpf(b"travel"))
        (self.city / "1a5tf1l3.dat").write_bytes(b"Sunset Valley")

    def archive(self):
        archive = self.root / "test.zip"
        info = make_archive(self.city, archive, {})
        return (archive, self.saves, info["sha256"], "Coop_0123456789.sims3", tree_hash(self.city))

    def test_read_only_offline_report_and_reversible_block_survives_rename(self):
        before = tree_hash(self.city)
        fingerprint, text = inspect_city(self.city)
        self.assertIn("DBPF · 3", text)
        self.assertEqual(fingerprint, before)
        self.assertNotIn(str(self.root), text)
        set_blocked(fingerprint, True)
        self.city = self.city.rename(self.city.with_name("Other.sims3.backup"))
        self.assertEqual(inspect_city(self.city)[0], fingerprint)
        args = self.archive()
        with self.assertRaisesRegex(ValueError, "заблокирован"):
            publish(*args)
        self.assertFalse(list(self.saves.iterdir()))
        self.assertEqual(tree_hash(self.city), before)
        set_blocked(fingerprint, False)
        self.assertFalse(blocked(fingerprint))
        self.assertEqual(tree_hash(publish(*args)), before)

    def test_block_applies_only_to_exact_content_and_precedes_mod_install(self):
        fingerprint = tree_hash(self.city)
        set_blocked(fingerprint, True)
        game = self.root / "Game/Bin"
        game.mkdir(parents=True)
        (game / "skuversion.txt").write_text("1.67.2.024037")
        kit = self.root / "kit"
        kit.mkdir()
        (kit / "hashes.json").write_text("{}")
        with patch("sims3coop.quick_setup.install_kit") as install:
            with self.assertRaisesRegex(ValueError, "заблокирован"):
                prepare(game, self.saves, self.root / "room", lambda _: None, lambda: None, self.city, kit)
            install.assert_not_called()
        self.world.write_bytes(dbpf(b"different"))
        self.assertFalse(blocked(inspect_city(self.city)[0]))
        self.assertTrue(blocked(fingerprint))
        with self.assertRaises(ValueError):
            set_blocked("../escape", True)

    def test_valid_zip_hash_cannot_publish_truncated_world(self):
        self.world.write_bytes(dbpf()[:-1])
        args = self.archive()
        self.assertEqual(hashlib.sha256(args[0].read_bytes()).hexdigest(), args[2])
        self.assertIn("не пройдена", inspect_city(self.city)[1])
        with self.assertRaisesRegex(ValueError, "DBPF"):
            publish(*args)
        self.assertFalse(list(self.saves.iterdir()))

    def test_resource_outside_file_overlapping_index_or_excess_count(self):
        good = dbpf()
        index = struct.unpack_from("<I", good, 64)[0]
        for offset, value in ((index + 20, 0), (index + 20, index),
                              (index + 24, 0x7fffffff), (36, 0xffffffff), (64, 0xffffffff)):
            with self.subTest(offset=offset, value=value):
                bad = bytearray(good)
                struct.pack_into("<I", bad, offset, value)
                self.world.write_bytes(bad)
                with self.assertRaisesRegex(ValueError, "DBPF"):
                    validate_city(self.city)

    def test_index_with_three_shared_fields_and_empty_optional_package(self):
        good = bytearray(dbpf())
        struct.pack_into("<I", good, struct.unpack_from("<I", good, 64)[0], 7)
        self.world.write_bytes(good)
        self.assertEqual(check_dbpf(self.world), 1)
        (self.city / "TravelDB.package").write_bytes(b"")
        self.assertEqual(validate_city(self.city), 2)
        (self.city / "Meta.data").write_bytes(b"bad")
        with self.assertRaisesRegex(ValueError, "Meta.data"):
            validate_city(self.city)

    def test_nested_or_non_save_folder_never_inspected(self):
        with self.assertRaisesRegex(ValueError, "папку города"):
            inspect_city(self.saves)
        (self.city / "nested").mkdir()
        with self.assertRaisesRegex(ValueError, "вложенная"):
            inspect_city(self.city)
