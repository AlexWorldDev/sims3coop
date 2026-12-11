import io
import json
from pathlib import Path
import tempfile
import unittest
import zipfile

from sims3coop.checkpoints import CheckpointStore, MANIFEST, digest_file, make_archive, restore_archive, verify_archive
from sims3coop.journal import Journal
from sims3coop.protocol import ProtocolError


class CheckpointTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.save = self.root / "native.sims3"
        self.save.mkdir()
        (self.save / "Sunset Valley.nhd").write_bytes(b"synthetic format fixture; not a playable save" * 100)
        (self.save / "Meta.data").write_bytes(b"meta")
        self.metadata = {"id": "save-1", "epoch": "world-1", "revision": 17}
        self.archive = self.root / "checkpoint.zip"

    def build(self):
        return make_archive(self.save, self.archive, self.metadata)

    def test_roundtrip_preserves_every_native_file(self):
        result = self.build()
        restored = self.root / "restored.sims3"
        manifest = restore_archive(self.archive, restored, result["sha256"])
        self.assertEqual(manifest["metadata"], self.metadata)
        self.assertEqual((restored / "Sunset Valley.nhd").read_bytes(), (self.save / "Sunset Valley.nhd").read_bytes())
        self.assertEqual((restored / "Meta.data").read_bytes(), b"meta")

    def test_never_overwrites_an_existing_save_or_checkpoint(self):
        result = self.build()
        with self.assertRaises(FileExistsError):
            self.build()
        with self.assertRaisesRegex(ValueError, "overwrite"):
            restore_archive(self.archive, self.save, result["sha256"])
        self.assertEqual((self.save / "Meta.data").read_bytes(), b"meta")

    def test_wrong_archive_hash_is_rejected_before_extraction(self):
        self.build()
        target = self.root / "restored.sims3"
        with self.assertRaisesRegex(ProtocolError, "hash"):
            restore_archive(self.archive, target, "0" * 64)
        self.assertFalse(target.exists())

    def malicious(self, name):
        path = self.root / "malicious.zip"
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr(name, b"bad")
            archive.writestr(MANIFEST, json.dumps({"format": 2, "metadata": {}, "files": []}))
        return path

    def test_traversal_absolute_paths_and_windows_devices_are_rejected(self):
        for name in ("../outside.nhd", "/outside.nhd", "C:/outside.nhd", "test\\outside.nhd", "NUL.nhd", "folder./test.nhd"):
            with self.subTest(name=name), self.assertRaises(ProtocolError):
                verify_archive(self.malicious(name))

    def test_unlisted_files_and_case_collisions_are_rejected(self):
        self.build()
        with zipfile.ZipFile(self.archive, "a") as archive:
            archive.writestr("Unlisted.nhd", b"extra")
        with self.assertRaisesRegex(ProtocolError, "inventory"):
            verify_archive(self.archive)

    def test_upload_must_be_contiguous_complete_and_verified(self):
        result = self.build()
        journal = Journal(":memory:")
        self.addCleanup(journal.close)
        store = CheckpointStore(self.root / "server", journal)
        self.addCleanup(store.abort)
        data = self.archive.read_bytes()
        store.begin("save-1", len(data), result["sha256"], self.metadata)
        with self.assertRaises(ProtocolError):
            store.chunk("save-1", 1, data[:5])
        store.chunk("save-1", 0, data[:5])
        with self.assertRaisesRegex(ProtocolError, "incomplete"):
            store.commit("save-1")
        store.chunk("save-1", 5, data[5:])
        self.assertEqual(store.commit("save-1"), result["sha256"])
        self.assertEqual(journal.db.execute("SELECT COUNT(*) FROM checkpoints").fetchone()[0], 1)

    def test_incomplete_upload_is_never_exposed_as_checkpoint(self):
        self.build()
        journal = Journal(":memory:")
        self.addCleanup(journal.close)
        store = CheckpointStore(self.root / "server", journal)
        store.begin("save-1", 100, "0" * 64, self.metadata)
        store.chunk("save-1", 0, b"partial")
        store.abort()
        self.assertFalse((store.folder / "save-1.zip").exists())
        self.assertEqual(journal.db.execute("SELECT COUNT(*) FROM checkpoints").fetchone()[0], 0)
