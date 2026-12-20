import struct
import unittest

from sims3coop import bulk
from sims3coop.windows import _BulkRegion


class BytesFrame:
    def __init__(self):
        self.data = bytearray(bulk.TOTAL)
        self.data[:32] = bulk.IMPORT_MAGIC
        struct.pack_into("<II", self.data, 32, 1, bulk.CAPACITY)
        struct.pack_into("<q", self.data, 48, 12345)

    def read(self, offset, length):
        return bytes(self.data[offset:offset+length])

    def write(self, offset, data):
        self.data[offset:offset+len(data)] = data


class BulkTests(unittest.TestCase):
    def test_fragmented_regions_roundtrip_and_refuse_changed_parts(self):
        class Regions:
            def __init__(self):
                self.bulk_bases = {"import": tuple(i * 131072 for i in range(bulk.COUNT))}
                self.parts = []
                for i in range(bulk.COUNT):
                    part = bytearray(bulk.HEADER + bulk.BLOCK)
                    part[:32] = bulk.IMPORT_MAGIC
                    struct.pack_into("<II", part, 32, 2, bulk.CAPACITY)
                    struct.pack_into("<q", part, 48, 42)
                    struct.pack_into("<I", part, 60, i)
                    self.parts.append(part)

            def _guard(self):
                pass

            def _recover(self):
                raise OSError("moved")

            def _read_at(self, address, length):
                i, start = divmod(address, 131072)
                return bytes(self.parts[i][start:start+length])

            def _write_at(self, address, data):
                i, start = divmod(address, 131072)
                self.parts[i][start:start+len(data)] = data

        owner = Regions()
        memory = _BulkRegion(owner, "import", 42)
        for size in (1, bulk.BLOCK-1, bulk.BLOCK, bulk.BLOCK+1, bulk.CAPACITY):
            payload = "t" * size
            seq = bulk.write_frame(memory, 42, payload)
            self.assertEqual(bulk.read_frame(memory, bulk.IMPORT_MAGIC, 42, seq), payload)
        struct.pack_into("<I", owner.parts[2], 60, 3)
        with self.assertRaises(OSError):
            bulk.write_frame(memory, 42, "A" * (3 * bulk.BLOCK))
        self.assertEqual(struct.unpack_from("<I", owner.parts[0], 40)[0] % 2, 1)
        self.assertEqual(owner.parts[2][64], ord("t"))

    def test_large_unicode_frame_is_read_in_one_payload_copy(self):
        memory = BytesFrame()
        text = "Семья🌍" * 100000
        sequence = bulk.write_frame(memory, "12345", text)
        self.assertEqual(len(bulk.IMPORT_MAGIC), 32)
        self.assertEqual(len(bulk.EXPORT_MAGIC), 32)
        self.assertEqual(bulk.read_frame(memory, bulk.IMPORT_MAGIC, "12345", sequence), text)

    def test_odd_stale_oversized_and_wrong_world_frames_are_rejected(self):
        memory = BytesFrame()
        sequence = bulk.write_frame(memory, "12345", "frame")
        with self.assertRaises(ValueError):
            bulk.read_frame(memory, bulk.IMPORT_MAGIC, "12345", sequence + 2)
        with self.assertRaises(OSError):
            bulk.read_frame(memory, bulk.IMPORT_MAGIC, "12346", sequence)
        struct.pack_into("<I", memory.data, 40, sequence + 1)
        with self.assertRaises(ValueError):
            bulk.read_frame(memory, bulk.IMPORT_MAGIC, "12345", sequence + 1)
        struct.pack_into("<II", memory.data, 40, sequence, bulk.CAPACITY + 1)
        with self.assertRaises(ValueError):
            bulk.read_frame(memory, bulk.IMPORT_MAGIC, "12345", sequence)
        with self.assertRaises(ValueError):
            bulk.write_frame(memory, "12345", "x" * (bulk.CAPACITY + 1))

    def test_torn_payload_is_rejected_but_heartbeat_can_advance(self):
        memory = BytesFrame()
        sequence = bulk.write_frame(memory, "12345", "before")
        original = memory.read
        def mutate(offset, length):
            value = original(offset, length)
            if offset == bulk.HEADER:
                struct.pack_into("<I", memory.data, 56, 100)
            return value
        memory.read = mutate
        self.assertEqual(bulk.read_frame(memory, bulk.IMPORT_MAGIC, "12345", sequence), "before")
        def replace(offset, length):
            value = original(offset, length)
            if offset == bulk.HEADER:
                struct.pack_into("<I", memory.data, 40, sequence + 2)
            return value
        memory.read = replace
        with self.assertRaisesRegex(ValueError, "changed"):
            bulk.read_frame(memory, bulk.IMPORT_MAGIC, "12345", sequence)

    def test_interrupted_writer_and_sequence_wrap_can_publish_a_new_frame(self):
        memory = BytesFrame()
        struct.pack_into("<I", memory.data, 40, 0xFFFFFFFF)
        sequence = bulk.write_frame(memory, "12345", "recovered")
        self.assertEqual(sequence, 2)
        self.assertEqual(bulk.read_frame(memory, bulk.IMPORT_MAGIC, "12345", sequence), "recovered")

    def test_process_adapter_rejects_output_header_and_out_of_bounds_writes(self):
        # These must fail before any process access, on every OS.
        for kind, offset, data in (("export", 64, b"x"), ("import", 0, b"x"), ("import", 48, b"x"),
                                  ("import", 56, b"x"), ("import", bulk.TOTAL, b"x")):
            with self.subTest(kind=kind, offset=offset), self.assertRaises(ValueError):
                _BulkRegion(None, kind, "12345").write(offset, data)
