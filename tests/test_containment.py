import copy
import unittest

from sims3coop.containment import containment_graph
from sims3coop.native import parse_capture
from sims3coop.presentation import baseline_world_bindings, encode_frame
from sims3coop.protocol import ProtocolError
from sims3coop.reference_engine import ReferenceEngine
from sims3coop.world import validate_world


class ContainmentTests(unittest.TestCase):
    def setUp(self):
        self.world = ReferenceEngine().capture()

    def graph(self):
        return containment_graph(self.world["sims"], self.world["objects"], self.world["containers"], self.world["attachments"])

    def test_inventory_and_slot_order_survives_native_frame_roundtrip(self):
        self.world["objects"][0]["state"]["inventory"] = True
        self.world["containers"] = [{"owner": "2001", "items": ["obj:coffee"]}]
        self.world["attachments"] = [{"child": "obj:chair", "parent": "1001", "slot": 7, "bone": False}]
        parsed = parse_capture(encode_frame(self.world))
        self.assertEqual(parsed["containers"], self.world["containers"])
        self.assertEqual(parsed["attachments"], self.world["attachments"])

    def test_item_cannot_belong_to_two_inventories(self):
        self.world["containers"] = [{"owner": "1001", "items": ["obj:coffee"]}, {"owner": "2001", "items": ["obj:coffee"]}]
        with self.assertRaisesRegex(ProtocolError, "duplicated"):
            self.graph()

    def test_cycle_crossing_an_inventory_and_slot_is_rejected(self):
        self.world["containers"] = [{"owner": "obj:chair", "items": ["obj:coffee"]}]
        self.world["attachments"] = [{"child": "obj:chair", "parent": "obj:coffee", "slot": 7, "bone": False}]
        with self.assertRaisesRegex(ProtocolError, "cycle"):
            self.graph()

    def test_two_items_cannot_occupy_the_same_hand(self):
        self.world["attachments"] = [{"child": obj["id"], "parent": "1001", "slot": 7, "bone": False} for obj in self.world["objects"]]
        with self.assertRaisesRegex(ProtocolError, "two occupants"):
            self.graph()

    def test_nonoccupying_attachments_share_a_slot_and_roundtrip(self):
        self.world["attachments"] = [{"child": s["id"], "parent": "obj:chair", "slot": 9, "bone": False, "occupy": False} for s in self.world["sims"]]
        parsed = parse_capture(encode_frame(self.world))
        self.assertEqual(parsed["attachments"], self.world["attachments"])
        self.world["attachments"][0].pop("occupy")
        validate_world(self.world)  # One occupying child and nonoccupying siblings.
        self.world["attachments"][1]["occupy"] = True
        with self.assertRaisesRegex(ProtocolError, "two occupants"):
            validate_world(self.world)

    def test_occupancy_must_be_boolean(self):
        self.world["attachments"] = [{"child": "1001", "parent": "obj:chair", "slot": 9, "bone": False, "occupy": 0}]
        with self.assertRaisesRegex(ProtocolError, "invalid attachment slot"):
            self.graph()

    def test_inventory_flag_without_owner_never_masquerades_as_a_world_item(self):
        self.world["objects"][0]["state"]["inventory"] = True
        with self.assertRaisesRegex(ProtocolError, "disagrees"):
            validate_world(self.world)

    def test_identical_resources_in_different_sims_inventories_bind_by_owner(self):
        for obj in self.world["objects"]:
            obj["resource"] = "identical-resource"; obj["position"] = [0, 0, 0]; obj["lot"] = "0"; obj["state"]["inventory"] = True
        self.world["containers"] = [{"owner": "1001", "items": ["obj:coffee"]}, {"owner": "2001", "items": ["obj:chair"]}]
        local = copy.deepcopy(self.world)
        local["objects"][0]["id"] = "local:a"; local["objects"][1]["id"] = "local:b"
        local["containers"][0]["items"] = ["local:a"]; local["containers"][1]["items"] = ["local:b"]
        self.assertEqual(baseline_world_bindings(self.world, local), {"obj:coffee": "local:a", "obj:chair": "local:b"})

    def test_nested_inventory_parents_are_ordered_before_children(self):
        self.world["containers"] = [{"owner": "1001", "items": ["obj:chair"]}, {"owner": "obj:chair", "items": ["obj:coffee"]}]
        for obj in self.world["objects"]: obj["state"]["inventory"] = True
        placements, order = self.graph()
        self.assertLess(order.index("obj:chair"), order.index("obj:coffee"))
