"""Validated host-owned world state and player intents for protocol v2.

Only the host can publish facts. Clients submit intents; they never publish their
own funds, object states, queue outcomes or clock into the shared world.
"""
import copy
import math
import re

from .protocol import ProtocolError, canonical
from .server import identifier
from .containment import containment_graph

MAX_WORLD_BYTES = 16 * 1024 * 1024
REQUEST = re.compile(r"[a-zA-Z0-9_-]{1,80}\Z")


def integer(value, low, high, label):
    if type(value) is not int or not low <= value <= high:
        raise ProtocolError("invalid " + label)
    return value


def text(value, limit, label):
    if not isinstance(value, str) or not value or len(value) > limit or any(ord(c) < 32 for c in value):
        raise ProtocolError("invalid " + label)
    return value


def vector(value):
    if not isinstance(value, list) or len(value) != 3 or any(
        type(v) not in (int, float) or not math.isfinite(v) or abs(v) > 1000000 for v in value
    ):
        raise ProtocolError("invalid position")
    return list(value)


def object_id(value):
    # Network IDs are host-assigned, never process-local ObjectGuids on the guest.
    return text(value, 96, "object ID")


def validate_world(source):
    if not isinstance(source, dict):
        raise ProtocolError("world object expected")
    try:
        encoded = canonical(source)
    except (ValueError, TypeError, RecursionError) as exc:
        raise ProtocolError("world is not finite JSON data") from exc
    if len(encoded) > MAX_WORLD_BYTES:
        raise ProtocolError("world too large")
    epoch = text(source.get("epoch"), 80, "world epoch")
    tick = integer(source.get("tick"), 0, 2**53 - 1, "world tick")
    clock = source.get("clock")
    if not isinstance(clock, dict):
        raise ProtocolError("world clock required")
    clock = {"ticks": integer(clock.get("ticks"), 0, 2**63 - 1, "clock ticks"),
             "speed": integer(clock.get("speed"), 0, 3, "clock speed")}
    houses, sims, objects = source.get("households"), source.get("sims"), source.get("objects")
    if not isinstance(houses, list) or not 1 <= len(houses) <= 1024:
        raise ProtocolError("invalid household catalog")
    if not isinstance(sims, list) or len(sims) > 4096 or not isinstance(objects, list) or len(objects) > 32768:
        raise ProtocolError("invalid entity catalog")
    household_ids, sim_ids, object_ids, object_tokens = set(), set(), set(), set()
    for house in houses:
        if not isinstance(house, dict):
            raise ProtocolError("invalid household record")
        identifier(house.get("id"))
        if house["id"] in household_ids:
            raise ProtocolError("duplicate household")
        household_ids.add(house["id"])
        integer(house.get("funds"), -100000000, 100000000, "funds")
        if house.get("home_lot", "0") != "0":
            identifier(house["home_lot"])
    for sim in sims:
        if not isinstance(sim, dict):
            raise ProtocolError("invalid sim record")
        identifier(sim.get("id"))
        if sim["id"] in sim_ids or sim.get("household") not in household_ids:
            raise ProtocolError("duplicate sim or unknown household")
        sim_ids.add(sim["id"])
        vector(sim.get("position"))
        if "forward" in sim:
            vector(sim["forward"])
        if sim.get("lot") != "0":
            identifier(sim.get("lot"))
        motives = sim.get("motives", {})
        if not isinstance(motives, dict) or len(motives) > 32:
            raise ProtocolError("invalid motives")
        for key, value in motives.items():
            text(key, 64, "motive")
            if type(value) not in (int, float) or not math.isfinite(value) or abs(value) > 10000:
                raise ProtocolError("invalid motive value")
        queue = sim.get("queue", [])
        if not isinstance(queue, list) or len(queue) > 64:
            raise ProtocolError("invalid interaction queue")
        for interaction in queue:
            if not isinstance(interaction, dict):
                raise ProtocolError("invalid interaction record")
            text(interaction.get("id"), 96, "interaction ID")
            text(interaction.get("definition"), 512, "interaction definition")
            if interaction.get("stage") not in ("queued", "running", "completed", "failed", "cancelled"):
                raise ProtocolError("invalid interaction stage")
            for flag in ("hidden", "nested", "cancellable", "autonomous"):
                if flag in interaction and type(interaction[flag]) is not bool:
                    raise ProtocolError("invalid HUD flag")
            progress = interaction.get("progress", -1)
            if type(progress) not in (int, float) or not math.isfinite(progress) or not -1 <= progress <= 1:
                raise ProtocolError("invalid HUD progress")
            if "caption" in interaction and (not isinstance(interaction["caption"], str) or len(interaction["caption"]) > 512):
                raise ProtocolError("invalid HUD caption")
        if len({item["id"] for item in queue}) != len(queue):
            raise ProtocolError("duplicate queue interaction")
    for obj in objects:
        if not isinstance(obj, dict):
            raise ProtocolError("invalid object record")
        oid = object_id(obj.get("id"))
        if oid in object_ids or oid in sim_ids:
            raise ProtocolError("duplicate object identity")
        object_ids.add(oid)
        if "identity" in obj:
            token = obj["identity"]
            if not isinstance(token, str) or re.fullmatch(r"[0-9a-f]{32}", token) is None or token in object_tokens:
                raise ProtocolError("invalid or duplicate persistent object identity")
            object_tokens.add(token)
        if "class" in obj:
            text(obj["class"], 512, "object class")
        text(obj.get("resource"), 256, "object resource")
        if obj.get("lot") != "0":
            identifier(obj.get("lot"))
        vector(obj.get("position"))
        if "forward" in obj:
            vector(obj["forward"])
        state = obj.get("state", {})
        if not isinstance(state, dict) or len(state) > 64:
            raise ProtocolError("invalid object state")
        for key, value in state.items():
            text(key, 80, "object state key")
            if type(value) not in (str, bool, int, float, type(None)):
                raise ProtocolError("object state must be scalar")
            if isinstance(value, str) and len(value) > 1024:
                raise ProtocolError("object state too long")
            if type(value) is float and not math.isfinite(value):
                raise ProtocolError("invalid object state number")
    # A detached copy prevents callers mutating already validated authoritative state.
    presentation = source.get("presentation", [])
    if not isinstance(presentation, list) or len(presentation) > 8192:
        raise ProtocolError("invalid presentation history")
    floor = integer(source.get("presentation_base", 0), 0, 2**53 - 1, "presentation floor")
    head = integer(source.get("presentation_head", floor + len(presentation)), floor, 2**53 - 1, "presentation head")
    if head != floor + len(presentation):
        raise ProtocolError("presentation range disagrees with event count")
    baseline = source.get("presentation_baseline", presentation if floor == 0 else None)
    if not isinstance(baseline, list) or len(baseline) > 8192:
        raise ProtocolError("presentation baseline missing or too large")
    for history, start in ((presentation, floor), (baseline, 0)):
        _validate_presentation(history, start)
    containers, attachments = source.get("containers", []), source.get("attachments", [])
    containment_graph(sims, objects, containers, attachments)
    return copy.deepcopy({"epoch": epoch, "tick": tick, "clock": clock,
                          "households": houses, "sims": sims, "objects": objects,
                          "presentation": presentation, "presentation_baseline": baseline,
                          "presentation_base": floor, "presentation_head": head,
                          "containers": containers, "attachments": attachments})


def _validate_presentation(history, start):
    last = start
    for event in history:
        if not isinstance(event, dict) or event.get("domain") not in ("SacsProxy", "AnimationProxy"):
            raise ProtocolError("invalid presentation domain")
        sequence = integer(event.get("sequence"), 1, 2**53 - 1, "presentation sequence")
        if sequence != last + 1:
            raise ProtocolError("presentation history has a gap")
        last = sequence
        text(event.get("method"), 2048, "presentation method")
        text(event.get("result"), 4096, "presentation result")
        arguments = event.get("arguments")
        if not isinstance(arguments, list) or len(arguments) > 32:
            raise ProtocolError("invalid presentation arguments")
        for token in arguments:
            text(token, 4096, "presentation argument")


def validate_intent(action, household, world, capabilities):
    if not isinstance(action, dict):
        raise ProtocolError("intent object expected")
    kind = action.get("kind")
    if kind not in capabilities:
        raise ProtocolError("host adapter does not support: " + str(kind))
    sims = {s["id"]: s for s in world["sims"]}
    objects = {o["id"]: o for o in world["objects"]}
    if kind in ("go_here", "interact", "cancel", "menu"):
        actor = action.get("actor")
        if actor not in sims or sims[actor]["household"] != household:
            raise ProtocolError("actor is not owned by this player")
        result = {"kind": kind, "actor": actor}
        if kind == "go_here":
            result["position"] = vector(action.get("position"))
        elif kind in ("interact", "menu"):
            target = action.get("target")
            if target not in objects and target not in sims:
                raise ProtocolError("interaction target does not exist")
            result["target"] = target
            if kind == "interact":
                result["definition"] = text(action.get("definition"), 512, "interaction definition")
                if "choice" in action:
                    choice = action["choice"]
                    if not isinstance(choice, dict) or set(choice) != {"caption", "path", "variant", "selected"}:
                        raise ProtocolError("invalid menu choice")
                    if any(not isinstance(choice[k], str) or len(choice[k]) > limit for k, limit in (("caption", 512), ("variant", 2048))):
                        raise ProtocolError("invalid menu variant")
                    if not isinstance(choice["path"], list) or len(choice["path"]) > 12 or any(not isinstance(p, str) or len(p) > 256 or '\n' in p for p in choice["path"]):
                        raise ProtocolError("invalid menu path")
                    if not isinstance(choice["selected"], list) or len(choice["selected"]) > 32:
                        raise ProtocolError("invalid picker selection")
                    for selected in choice["selected"]:
                        if not isinstance(selected, str) or len(selected) < 3:
                            raise ProtocolError("invalid picker value")
                        if selected.startswith("o:") and selected[2:] in objects.keys() | sims.keys():
                            continue
                        if selected.startswith("d:"):
                            identifier(selected[2:]); continue
                        raise ProtocolError("selected object absent or unsupported")
                    if len(canonical(choice)) > 4000:
                        raise ProtocolError("menu selection too large")
                    result["choice"] = copy.deepcopy(choice)
        elif kind == "cancel":
            result["interaction"] = text(action.get("interaction"), 96, "interaction ID")
        return result
    if kind in ("move_object", "delete_object"):
        target = action.get("target")
        obj = objects.get(target)
        home = next((h.get("home_lot") for h in world["households"] if h["id"] == household), None)
        if not obj or obj["lot"] != home:
            raise ProtocolError("object is not on the player's home lot")
        result = {"kind": kind, "target": target}
        if kind == "move_object":
            result["position"] = vector(action.get("position"))
        return result
    raise ProtocolError("unsupported intent")
