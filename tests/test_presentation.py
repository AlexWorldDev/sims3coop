import copy
import unittest
from unittest.mock import AsyncMock, Mock

from sims3coop.presentation import NativeGuest, baseline_bindings, baseline_world_bindings, encode_frame
from sims3coop.native import NativeHost, parse_capture
from sims3coop.protocol import ProtocolError
from sims3coop.reference_engine import ReferenceEngine
from sims3coop.world import validate_world


class StartupClockTests(unittest.IsolatedAsyncioTestCase):
    async def test_clock_ahead_rejected_before_object_binding_or_guest_role(self):
        guest = NativeGuest.__new__(NativeGuest)
        guest.rpc = Mock()
        guest.rpc.call = AsyncMock(side_effect=["input_gate=installed\tanimation_mirror=boundary-stream\tcontainers=inventory-slot", "\t0"])
        world = ReferenceEngine().capture()
        world["presentation"] = []
        local = copy.deepcopy(world)
        local["clock"]["ticks"] += 76
        guest.backend = Mock(capture=AsyncMock(return_value=local))
        with self.assertRaisesRegex(ProtocolError, "76"):
            await guest.initialize(world)
        self.assertEqual([c.args[0] for c in guest.rpc.call.await_args_list], ["info", "mirror_status"])
        guest.rpc.memory.write_bulk.assert_not_called()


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

    def test_native_twins_require_a_matching_catalog_when_tokens_regenerate(self):
        host = ReferenceEngine().capture()
        for i, obj in enumerate(host["objects"]):
            obj.update(id=f"o:{i}", resource="same", lot="11", position=[0, 0, 0],
                       identity=f"{i:032x}", **{"class": "Game.Object"})
        local = copy.deepcopy(host)
        local["objects"].reverse()
        for i, obj in enumerate(local["objects"]):
            obj["identity"] = f"{i+5:032x}"
        self.assertEqual(baseline_world_bindings(host, local), {"o:0": "o:0", "o:1": "o:1"})
        local["objects"][0]["state"]["changed"] = True
        with self.assertRaisesRegex(ProtocolError, "ambiguous"):
            baseline_world_bindings(host, local)

    def test_off_world_props_are_tracked_after_first_use_and_never_dropped(self):
        catalog = NativeHost.__new__(NativeHost)
        catalog._dormant = None
        world = ReferenceEngine().capture()
        for index, obj in enumerate(world["objects"]):
            obj.update(lot=str(2**64 - 1), position=[-20000] * 3, identity=f"{index:032x}",
                       **{"class": "Sims3.Gameplay.Objects.Toys.Football"})
        world["attachments"] = [{"child": "obj:coffee", "parent": "1001", "bone": True,
                                 "slot": 7, "occupy": False}]
        self.assertEqual([o["id"] for o in catalog.decode_catalog(encode_frame(world))["objects"]], ["obj:coffee"])
        world["objects"][1]["position"] = [5, 0, 1]
        self.assertEqual(len(catalog.decode_catalog(encode_frame(world))["objects"]), 2)
        world["objects"][1]["position"] = [-20000] * 3
        world["attachments"] = []
        self.assertEqual(len(catalog.decode_catalog(encode_frame(world))["objects"]), 2)

    def test_native_twins_survive_unrelated_city_drift_and_owner_remap(self):
        host = ReferenceEngine().capture()
        books = ["o:686800000947489232", "o:686800000947489248"]
        for i, obj in enumerate(host["objects"]):
            obj.update(id=books[i], resource="book", lot="0", position=[0, 0, 0],
                       state={"inventory": True}, identity=f"{i:032x}", **{"class": "Book"})
        host["objects"].append({"id": "o:100", "resource": "shelf", "class": "Shelf",
                                "state": {"IsOn": True}, "lot": "11", "position": [2, 0, 2]})
        host["containers"] = [{"owner": "o:100", "items": books}]
        local = copy.deepcopy(host)
        local["objects"][2]["id"] = local["containers"][0]["owner"] = "o:101"
        local["objects"][2]["state"]["IsOn"] = False
        local["containers"][0]["items"].reverse()
        for i in range(2):
            local["objects"][i]["identity"] = f"{i+5:032x}"
        local["objects"].reverse()
        self.assertEqual(baseline_world_bindings(host, local),
                         {books[0]: books[0], books[1]: books[1], "o:100": "o:101"})
        local["objects"][1]["id"] = local["containers"][0]["items"][0] = "o:404"
        with self.assertRaisesRegex(ProtocolError, "ambiguous.*matches=2"):
            baseline_world_bindings(host, local)

    def test_reserve_later_shared_identity_before_fallback(self):
        host = ReferenceEngine().capture()
        for obj in host["objects"]:
            obj.update(resource="same", lot="11", position=[0, 0, 0])
        host["objects"][1]["identity"] = "a" * 32
        local = copy.deepcopy(host)
        local["objects"].reverse()
        self.assertEqual(baseline_world_bindings(host, local),
                         {"obj:coffee": "obj:coffee", "obj:chair": "obj:chair"})

    def test_saved_identities_bind_identical_colocated_items_after_movement(self):
        host = ReferenceEngine().capture()
        for index, obj in enumerate(host["objects"], 1):
            obj.update(resource="same", lot="11", position=[0, 0, 0], identity=f"{index:032x}", **{"class": "Game.Object"})
        local = copy.deepcopy(host)
        for index, obj in enumerate(local["objects"]):
            obj.update(id="local:" + str(index), position=[50, 0, 0])
        local["objects"].reverse()
        self.assertEqual(baseline_world_bindings(host, local), {"obj:coffee": "local:0", "obj:chair": "local:1"})
        parsed = parse_capture(encode_frame(host))["objects"]
        self.assertEqual([(o["identity"], o["class"]) for o in parsed], [(o["identity"], o["class"]) for o in host["objects"]])

    def test_saved_identity_conflicts_and_duplicates_are_rejected(self):
        host = ReferenceEngine().capture()
        for index, obj in enumerate(host["objects"], 1):
            obj["identity"] = f"{index:032x}"
        local = copy.deepcopy(host)
        local["objects"][0]["resource"] = "different"
        with self.assertRaisesRegex(ProtocolError, "conflicts"):
            baseline_world_bindings(host, local)
        host["objects"][1]["identity"] = host["objects"][0]["identity"]
        with self.assertRaisesRegex(ProtocolError, "duplicate persistent"):
            validate_world(host)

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
