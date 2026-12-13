import unittest
from unittest.mock import AsyncMock, Mock, patch

from sims3coop.native import NativeRPC
from sims3coop.protocol import ProtocolError


class FrameStartupTests(unittest.IsolatedAsyncioTestCase):
    async def test_rescan_only_after_explicit_confirmation(self):
        state = (2, "STATE|123|1|101|500|Test||0")
        for reply, count in (("frames=paged", 0), ("backend-v5", 0), ("backend-v5\tframes=ready", 1)):
            with self.subTest(reply=reply), patch("sims3coop.native.read_slot", return_value=state):
                memory = Mock(supports_bulk=False)
                rpc = NativeRPC(memory)
                rpc.call = AsyncMock(return_value=reply)
                await rpc.prepare_frames()
                rpc.call.assert_awaited_once_with("info", ["frames"])
                self.assertEqual(memory.locate.call_count, count)
                memory.supports_bulk = True
                await rpc.prepare_frames()
                self.assertEqual(memory.locate.call_count, count)

    async def test_wrong_world_after_negotiation_blocks_join(self):
        initial = (2, "STATE|123|1|101|500|Test||0")
        for current in (None, (4, "STATE|999|2|101|500|Test||0"), (4, "STATE|123|2|202|500|Test||0")):
            with self.subTest(current=current), patch("sims3coop.native.read_slot", side_effect=[initial, None, current]):
                rpc = NativeRPC(Mock(supports_bulk=False))
                rpc.call = AsyncMock(return_value="frames=ready")
                with self.assertRaises(ProtocolError):
                    await rpc.prepare_frames()
