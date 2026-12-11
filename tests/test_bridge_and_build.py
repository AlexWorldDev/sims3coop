import json
from pathlib import Path
import struct
import tempfile
import unittest

from sims3coop.cli import content_hash, inventory, check_inventory
from sims3coop.mailbox import MAGIC, TOTAL, INBOUND, OUTBOUND, initial_region, read_slot, write_slot, parse_state, format_apply
from sims3coop.session import create_invitation, load_invitation, make_manifest, tree_hash
from third_party.sims3_mcp.dbpf import PackageWriter, Package, TYPE_S3SA, TYPE_XML, fnv64, s3sa_decode, s3sa_encode


class BytesMemory:
    def __init__(self):
        self.data = initial_region()

    def read(self, offset, length):
        return bytes(self.data[offset:offset + length])

    def write(self, offset, data):
        self.data[offset:offset + len(data)] = data


class BridgeTests(unittest.TestCase):
    def test_header_matches_mod_source(self):
        self.assertEqual(len(MAGIC), 32)
        self.assertEqual(len(initial_region()), TOTAL)
        self.assertEqual(struct.unpack_from("<II", initial_region(), 32), (1, TOTAL))
        source = (Path(__file__).resolve().parents[1] / "mod/CoopMod.cs").read_text()
        self.assertIn(MAGIC.decode(), source)

    def test_unicode_and_large_id_round_trip(self):
        memory = BytesMemory()
        text = "STATE|6001|7|101|16000|Семья|18446744073709551615,11,1.5,2,-1000|0"
        write_slot(memory, OUTBOUND, 2, text)
        seq, result = read_slot(memory, OUTBOUND)
        self.assertEqual(seq, 2)
        self.assertEqual(parse_state(result)["name"], "Семья")
        self.assertEqual(parse_state(result)["sims"][0]["id"], "18446744073709551615")

    def test_partial_write_is_not_consumed(self):
        memory = BytesMemory()
        write_slot(memory, INBOUND, 2, "valid")
        memory.write(INBOUND, struct.pack("<I", 3))
        self.assertIsNone(read_slot(memory, INBOUND))

    def test_torn_read_is_not_consumed(self):
        memory = BytesMemory()
        write_slot(memory, INBOUND, 2, "valid")
        original = memory.read
        def mutate(offset, length):
            data = original(offset, length)
            if offset == INBOUND + 8:
                write_slot(memory, INBOUND, 4, "other")
            return data
        memory.read = mutate
        self.assertIsNone(read_slot(memory, INBOUND))

    def test_oversized_and_empty_frames(self):
        memory = BytesMemory()
        self.assertIsNone(read_slot(memory, INBOUND))
        with self.assertRaises(ValueError):
            write_slot(memory, INBOUND, 2, "a" * 20000)

    def test_disconnect_command_has_no_remote_household(self):
        self.assertEqual(format_apply("900", "101", {"households": []}), "APPLY|900|101|0|0|")


class PackagingAndFingerprintTests(unittest.TestCase):
    def test_dbpf_resource_ids_and_s3sa_payload(self):
        # A synthetic assembly body is a format fixture, not a game-load test.
        payload = b"MZ" + bytes(range(256)) * 7
        writer = PackageWriter()
        instance = fnv64("Sims3Coop")
        self.assertGreater(instance, 2**32)
        writer.add(TYPE_S3SA, 0, instance, s3sa_encode(payload))
        writer.add(TYPE_XML, 0, fnv64("Sims3Coop.Bootstrap"), b"<base />")
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "test.package"
            writer.save(str(path))
            package = Package(str(path))
            entry = package.find(TYPE_S3SA)[0]
            self.assertEqual(entry.instance, instance)
            self.assertEqual(s3sa_decode(package.read(entry))[:len(payload)], payload)
            self.assertEqual(package.read(package.find(TYPE_XML)[0]), b"<base />")

    def test_save_hash_is_independent_of_absolute_path(self):
        with tempfile.TemporaryDirectory() as folder:
            a, b = Path(folder) / "a", Path(folder) / "b"
            a.mkdir(); b.mkdir()
            (a / "Sunset Valley.nhd").write_bytes(b"baseline")
            (b / "Sunset Valley.nhd").write_bytes(b"baseline")
            self.assertEqual(tree_hash(a), tree_hash(b))
            (b / "Sunset Valley.nhd").write_bytes(b"different")
            self.assertNotEqual(tree_hash(a), tree_hash(b))

    def test_content_changes_detected_and_invitation_never_overwritten(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            game = root / "game"
            game.mkdir()
            (game / "content.package").write_bytes(b"store")
            data = inventory([game])
            path = root / "inventory.json"
            path.write_text(json.dumps(data))
            self.assertEqual(check_inventory(path), content_hash(data))
            save = root / "save.sims3"
            save.mkdir()
            (save / "world.nhd").write_bytes(b"baseline")
            manifest = make_manifest(save, "1.67.2.024037", content_hash(data))
            target = root / "invite.json"
            invite = create_invitation(manifest, target)
            self.assertEqual(load_invitation(target), invite)
            with self.assertRaises(FileExistsError):
                create_invitation(manifest, target)
            (game / "content.package").write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "changed"):
                check_inventory(path)
