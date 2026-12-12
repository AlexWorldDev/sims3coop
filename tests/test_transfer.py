import unittest

from sims3coop.protocol import ProtocolError
from sims3coop.transfer import FRAGMENT, receive_message, send_message


class Frames:
    def __init__(self, compact):
        self.compact_world = compact
        self.frames = []

    async def send(self, frame):
        self.frames.append(frame)

    async def receive(self):
        return self.frames.pop(0)


class TransferTests(unittest.IsolatedAsyncioTestCase):
    async def test_compressed_and_legacy_world(self):
        body = {"type": "host_world", "world": {"text": "город" * FRAGMENT}}
        for compact in (True, False):
            wire = Frames(compact)
            await send_message(wire, body)
            self.assertEqual("uncompressed" in wire.frames[0], compact)
            self.assertEqual(wire.frames[0]["size"] < FRAGMENT, compact)
            self.assertEqual(await receive_message(wire), body)

    async def test_decompressed_length_is_bounded_and_exact(self):
        for length in (FRAGMENT + 1, 4 * FRAGMENT, -1, 1 << 30):
            wire = Frames(True)
            await send_message(wire, {"type": "authority", "text": "a" * (3 * FRAGMENT)})
            wire.frames[0]["uncompressed"] = length
            with self.assertRaises(ProtocolError):
                await receive_message(wire)
