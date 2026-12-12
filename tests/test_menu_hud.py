import copy
import unittest
from sims3coop.native import parse_capture
from sims3coop.presentation import encode_frame
from sims3coop.protocol import ProtocolError
from sims3coop.reference_engine import ReferenceEngine
from sims3coop.world import validate_intent, validate_world


class MenuHudTests(unittest.TestCase):
    def setUp(self):
        self.world = ReferenceEngine().capture()
        self.action = {"kind": "interact", "actor": "2001", "target": "obj:coffee", "definition": "Example.Definition",
                       "choice": {"caption": "Читать", "path": ["Книги"], "variant": "variant:2", "selected": ["o:1001"]}}

    def test_choice_keeps_variant_path_and_selected_object(self):
        clean = validate_intent(self.action, "202", self.world, ["interact"])
        self.assertEqual(clean, self.action)
        self.action["choice"]["selected"].clear()
        self.assertEqual(clean["choice"]["selected"], ["o:1001"])

    def test_picker_cannot_send_unknown_objects_or_unbounded_data(self):
        for value in (["o:missing"], ["bad"], ["o:1001"] * 33):
            action = copy.deepcopy(self.action)
            action["choice"]["selected"] = value
            with self.subTest(value=value), self.assertRaises(ProtocolError):
                validate_intent(action, "202", self.world, ["interact"])

    def test_choice_does_not_bypass_household_ownership(self):
        with self.assertRaisesRegex(ProtocolError, "not owned"):
            validate_intent(self.action, "101", self.world, ["interact"])

    def test_hud_metadata_survives_native_frame(self):
        entry = {"id": "55", "definition": "Example.Definition", "stage": "running", "caption": "Читать",
                 "target": "obj:coffee", "group": "54", "hidden": False, "nested": True, "cancellable": True, "progress": 0.35}
        self.world["sims"][0]["queue"] = [entry]
        parsed = parse_capture(encode_frame(validate_world(self.world)))
        self.assertEqual(parsed["sims"][0]["queue"], [entry])

    def test_duplicate_and_invalid_hud_entries_are_rejected(self):
        entry = {"id": "55", "definition": "Example.Definition", "stage": "running", "progress": 2}
        self.world["sims"][0]["queue"] = [entry]
        with self.assertRaisesRegex(ProtocolError, "progress"):
            validate_world(self.world)
        entry["progress"] = 0.5
        self.world["sims"][0]["queue"].append(copy.deepcopy(entry))
        with self.assertRaisesRegex(ProtocolError, "duplicate"):
            validate_world(self.world)
