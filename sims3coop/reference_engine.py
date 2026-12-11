"""Deterministic TEST ENGINE, not a reimplementation of The Sims 3.

Exercises protocol v2 with observable interaction, object, clock and save effects
without pretending those effects establish native game compatibility.
"""
import copy
import json
from pathlib import Path

from .protocol import ProtocolError
from .world import validate_world


class ReferenceEngine:
    capabilities = ["go_here", "interact", "cancel", "menu", "move_object", "delete_object", "save"]

    def __init__(self, epoch="synthetic-world-1", save_root=None):
        self.save_root = Path(save_root) if save_root is not None else None
        self.world = {"epoch": epoch, "tick": 0, "clock": {"ticks": 1000, "speed": 0},
            "households": [{"id": "101", "funds": 16000, "home_lot": "11"},
                           {"id": "202", "funds": 17000, "home_lot": "999"}],
            "sims": [{"id": "1001", "household": "101", "lot": "11", "position": [10, 0, 20], "motives": {"Energy": 10}, "queue": []},
                     {"id": "2001", "household": "202", "lot": "999", "position": [2500, 0, 500], "motives": {"Energy": 10}, "queue": []}],
            "objects": [{"id": "obj:coffee", "resource": "SYNTHETIC/coffee", "lot": "999", "position": [2501, 0, 500],
                         "state": {"uses": 0, "dirty": False}},
                        {"id": "obj:chair", "resource": "SYNTHETIC/chair", "lot": "11", "position": [11, 0, 20], "state": {}}]}
        self.outcomes, self.scheduled = {}, []
        self.executions = 0

    def capture(self):
        return validate_world(self.world)

    def speed(self, speed):
        self.world["clock"]["speed"] = speed

    def step(self):
        self.world["tick"] += 1
        speed = self.world["clock"]["speed"]
        if not speed:
            return
        self.world["clock"]["ticks"] += 10 * speed
        due, self.scheduled = self.scheduled, []
        for action in due:
            sim = next(s for s in self.world["sims"] if s["id"] == action["actor"])
            interaction = next((q for q in sim["queue"] if q["id"] == action["interaction"]), None)
            if not interaction:
                continue
            if action["kind"] == "go_here":
                sim["position"] = action["position"]
            else:
                obj = next((o for o in self.world["objects"] if o["id"] == action["target"]), None)
                if obj is None:
                    interaction["stage"] = "failed"
                    continue
                obj["state"]["uses"] += 1
                obj["state"]["dirty"] = True
                sim["motives"]["Energy"] += 25
                next(h for h in self.world["households"] if h["id"] == sim["household"])["funds"] -= 5
            interaction["stage"] = "completed"

    def execute(self, command):
        key = (command["epoch"], command["serial"])
        if key in self.outcomes:
            return copy.deepcopy(self.outcomes[key])
        if command["epoch"] != self.world["epoch"]:
            raise ProtocolError("stale engine command")
        self.executions += 1
        action = command["action"]
        kind = action["kind"]
        result = {"status": "completed", "result": {}}
        sim = next((s for s in self.world["sims"] if s["id"] == action.get("actor")), None)
        if kind in ("go_here", "interact"):
            if kind == "interact" and action["definition"] != "Synthetic.DrinkCoffee":
                result = {"status": "failed", "result": {"reason": "native menu definition not available"}}
            else:
                iid = "interaction:" + str(command["serial"])
                sim["queue"].append({"id": iid, "definition": action.get("definition", "Synthetic.GoHere"),
                                     "target": action.get("target"), "stage": "running"})
                self.scheduled.append({**action, "interaction": iid})
                # Command completion means queued successfully; interaction outcome lives in world.queue.
                result["result"] = {"interaction": iid, "queued": True}
        elif kind == "menu":
            result["result"] = {"definitions": ["Synthetic.DrinkCoffee"] if action["target"] == "obj:coffee" else []}
        elif kind == "cancel":
            sim["queue"] = [q for q in sim["queue"] if q["id"] != action["interaction"]]
        elif kind == "move_object":
            next(o for o in self.world["objects"] if o["id"] == action["target"])["position"] = action["position"]
        elif kind == "delete_object":
            self.world["objects"] = [o for o in self.world["objects"] if o["id"] != action["target"]]
        else:
            result = {"status": "failed", "result": {"reason": "unsupported adapter action"}}
        self.outcomes[key] = copy.deepcopy(result)
        return result

    def save(self, request):
        if self.world["clock"]["speed"] != 0:
            raise ValueError("synthetic save requires a paused engine")
        if self.save_root is None:
            raise ValueError("synthetic save root not configured")
        folder = self.save_root / ("Coop_" + request + ".sims3")
        folder.mkdir(parents=True, exist_ok=False)
        (folder / "SYNTHETIC_NOT_A_SIMS_SAVE.nhd").write_text(json.dumps(self.world), encoding="utf-8")
        return folder


class ReferenceMirror:
    def __init__(self):
        self.world, self.revision = None, 0

    def apply(self, world, revision):
        clean = validate_world(world)
        if self.world and clean["epoch"] == self.world["epoch"] and revision < self.revision:
            raise ProtocolError("mirror revision moved backwards")
        self.world, self.revision = clean, revision
