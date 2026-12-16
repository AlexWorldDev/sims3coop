import base64
import unittest
from unittest.mock import Mock, patch

from sims3coop.mailbox import INBOUND
from sims3coop.native import NativeRPC


class RPCProgressTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.now = 0
        self.finish = 12
        self.memory = Mock()
        self.memory.refresh_stalled.return_value = True
        self.memory.read.return_value = bytes(8)
        self.active = False
        self.enterContext(patch("sims3coop.native.time", monotonic=lambda: self.now))
        self.enterContext(patch("sims3coop.native.asyncio.sleep", self.advance))
        self.enterContext(patch("sims3coop.native.read_slot", self.read))
        self.write = self.enterContext(patch("sims3coop.native.write_slot"))
        self.rpc = NativeRPC(self.memory)

    async def advance(self, delay):
        self.now += 1

    def read(self, memory, offset):
        if offset == INBOUND:
            return None
        reply = base64.b64encode(b"request\tok\tready").decode() if self.now >= self.finish else ""
        return (2 + (self.now * 2 if self.active else 0), "STATE|123|1|101|500|Test||0|" + reply)

    async def test_slow_initial_frame_does_not_time_out_or_rescan_live_game(self):
        self.active = True
        self.assertEqual(await self.rpc.call("mirror_bulk", request="request"), "ready")
        self.memory.refresh_stalled.assert_not_called()
        self.write.assert_called_once()

    async def test_stalled_query_reuses_same_sequence_and_id_once(self):
        self.finish = 6
        self.assertEqual(await self.rpc.call("info", request="request"), "ready")
        self.memory.refresh_stalled.assert_called_once()
        self.assertEqual(self.write.call_count, 2)
        self.assertEqual(*self.write.call_args_list)

    async def test_live_pump_skipped_handshake_uses_new_sequence_once(self):
        self.active, self.finish = True, 9
        self.memory.acknowledged.return_value = False
        def slot(memory, offset):
            if offset == INBOUND:
                return self.write.call_args.args[2:]
            return self.read(memory, offset)
        with patch("sims3coop.native.read_slot", slot):
            await self.rpc.call("info", request="request")
        first, second = self.write.call_args_list
        self.assertEqual(first.args[3], second.args[3])
        self.assertEqual(first.args[2]+2, second.args[2])

    async def test_acknowledged_handshake_never_replayed(self):
        self.active, self.finish = True, 9
        self.memory.acknowledged.return_value = True
        await self.rpc.call("info", request="request")
        self.write.assert_called_once()

    async def test_no_blind_replay_on_timeout(self):
        with self.assertRaisesRegex(TimeoutError, "role.*10.0.*request"):
            await self.rpc.call("role", request="request")
        for cleanup in ("guest_pause", "speed", "role"):
            with self.assertRaisesRegex(TimeoutError, "role.*10.0.*request"):
                await self.rpc.call(cleanup)
        self.write.assert_called_once()

    async def test_save_timeout_keeps_explicit_limit_and_never_rescans(self):
        with self.assertRaisesRegex(TimeoutError, "save.*11.0"):
            await self.rpc.call("save", request="request", timeout=11)
        self.memory.refresh_stalled.assert_not_called()
        self.write.assert_called_once()
