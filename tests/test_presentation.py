import copy
import unittest

from sims3coop.presentation import baseline_bindings, encode_frame
from sims3coop.native import parse_capture
from sims3coop.protocol import ProtocolError
from sims3coop.reference_engine import ReferenceEngine
from sims3coop.world import validate_world


class PresentationTests(unittest.TestCase):
    def test_baseline_uses_resources_lots_and_positions_instead_of_local_object_ids(self):
        host = ReferenceEngine().world["objects"]
        local = copy.deepcopy(host)
        for i, obj in enumerate(local):
            obj["id"] = "local:" + str(i)
        bindings = baseline_bindings(host, local)
        self.assertEqual(bindings["obj:coffee"], "local:0")

    def test_ambiguous_or_different_baselines_are_rejected(self):
        host = ReferenceEngine().world["objects"]
        duplicate = copy.deepcopy(host)
        extra = copy.deepcopy(host[0]); extra["id"] = "duplicate"
        duplicate.append(extra)
        with self.assertRaisesRegex(ProtocolError, "ambiguous"):
            baseline_bindings(host, duplicate)
        with self.assertRaises(ProtocolError):
            baseline_bindings(host, [])

    def test_native_frame_preserves_orientation_scalar_and_presentation_tokens(self):
        world = ReferenceEngine().capture()
        world["presentation"] = [{"sequence": 1, "domain": "AnimationProxy", "method": "StopAllAnimation(Sims3.SimIFace.ObjectGuid)", "result": "n:", "arguments": ["g:1001"]}]
        world["presentation_head"] = 1
        world["objects"][0]["state"] = {"IsOn": False, "charred": False, "inventory": False}
        world["objects"][1]["state"] = {"charred": False, "inventory": False}
        world["objects"][0]["forward"] = [1, 0, 0]
        roundtrip = parse_capture(encode_frame(world))
        self.assertFalse(roundtrip["objects"][0]["state"]["IsOn"])
        self.assertEqual(roundtrip["objects"][0]["forward"], [1, 0, 0])
        self.assertEqual(roundtrip["presentation"], world["presentation"])

    def test_presentation_sequence_gaps_are_not_acknowledged_as_a_complete_frame(self):
        world = ReferenceEngine().capture()
        world["presentation"] = [{"sequence": 2, "domain": "AnimationProxy", "method": "StopAllAnimation(Sims3.SimIFace.ObjectGuid)", "result": "n:", "arguments": ["g:1001"]}]
        world["presentation_head"] = 1
        with self.assertRaisesRegex(ProtocolError, "gap"):
            validate_world(world)

    def test_compacted_history_requires_a_complete_baseline_and_exact_window(self):
        world = ReferenceEngine().capture()
        event = {"sequence": 9001, "domain": "AnimationProxy", "method": "StopAllAnimation(Sims3.SimIFace.ObjectGuid)", "result": "n:", "arguments": ["g:1001"]}
        world.update(presentation_base=9000, presentation_head=9001, presentation=[event], presentation_baseline=[])
        parsed = parse_capture(encode_frame(world))
        self.assertEqual(parsed["presentation_head"], 9001)
        self.assertEqual(parsed["presentation_base"], 9000)
        del world["presentation_baseline"]
        with self.assertRaisesRegex(ProtocolError, "baseline"):
            validate_world(world)
