import copy
import struct
import unittest
from unittest.mock import Mock

from sims3coop.mailbox import initial_region
from sims3coop.presentation import baseline_world_bindings
from sims3coop.protocol import ProtocolError
from sims3coop.windows import GameMemory


class JoinTests(unittest.TestCase):
    def setUp(self):
        ids = [f"o:{16719896149391744176+i}" for i in range(15)]
        owner = "o:62323388819648044"
        objects = [{"id": owner, "resource": "fridge", "position": [1, 2, 3], "lot": "12"}]
        for i, oid in enumerate(ids):
            objects.append({"id": oid, "class": "Sims3.Gameplay.Objects.FoodObjects.Ingredient",
                            "lot": str(2**64-1), "position": [0]*3, "resource": "904,832458525,0",
                            "identity": f"{i:032x}", "state": {"inventory": True}})
        self.host = {"sims": [], "objects": objects, "containers": [{"owner": owner, "items": ids}]}
        self.local = copy.deepcopy(self.host)
        self.items = self.local["containers"][0]["items"]
        for i, obj in enumerate(self.local["objects"][1:]):
            obj.update(identity=f"{i+50:032x}", position=[-20000]*3)

    def test_native_ids_survive_inventory_reordering(self):
        self.items.reverse()
        self.local["objects"].reverse()
        result = baseline_world_bindings(self.host, self.local)
        self.assertEqual(result, {o["id"]: o["id"] for o in self.host["objects"]})

    def test_regenerated_ids_use_owner_inventory_order_not_catalog_order(self):
        for i, obj in enumerate(self.local["objects"][1:]):
            obj["id"] = self.items[i] = f"o:{500+i}"
        self.local["objects"].reverse()
        result = baseline_world_bindings(self.host, self.local)
        self.assertEqual([result[k] for k in self.host["containers"][0]["items"]], self.items)

    def test_changed_state_count_and_conflicting_anchors_refused(self):
        self.local["objects"][1]["state"]["changed"] = True
        with self.assertRaises(ProtocolError):
            baseline_world_bindings(self.host, self.local)
        del self.local["objects"][1]["state"]["changed"]
        self.items.pop()
        with self.assertRaises(ProtocolError):
            baseline_world_bindings(self.host, self.local)
        self.items.append(self.local["objects"][-1]["id"])
        for i in (0, 1):
            self.items[i] = self.local["objects"][i+1]["id"] = f"o:{800+i}"
        self.items.reverse()
        with self.assertRaises(ProtocolError):
            baseline_world_bindings(self.host, self.local)

    def test_missing_mailbox_rescans_once_and_rate_limits(self):
        memory = GameMemory.__new__(GameMemory)
        memory.base, memory.epoch, memory.last_recovery = 100, 7, float("-inf")
        memory._read_at = Mock(side_effect=OSError("gone"))
        memory.locate = Mock(side_effect=lambda: setattr(memory, "base", 200))
        memory._guard()
        self.assertEqual(memory.base, 200)
        with self.assertRaises(OSError):
            memory._guard()
        memory.locate.assert_called_once()

    def test_world_change_cannot_write_with_previous_epoch(self):
        memory = GameMemory.__new__(GameMemory)
        memory.base, memory.epoch, memory.last_recovery = 100, 7, float("-inf")
        header = initial_region()
        struct.pack_into("<q", header, 48, 8)
        memory._read_at = Mock(return_value=header)
        memory.locate = Mock(side_effect=OSError("old world gone"))
        memory._write_at = Mock()
        with self.assertRaises(OSError):
            memory.write(16448, b"test")
        memory._write_at.assert_not_called()
