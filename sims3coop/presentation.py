"""Baseline object binding and native mirror frame encoding.

ObjectGuid values are local to a process. Bind the shared baseline by resource,
lot and position, refuse ambiguous matches, then retain host IDs after movement.
"""
import base64
import math

from .native import MOTIVES, NativeHost, un64
from .protocol import ProtocolError


def b64(value):
    return base64.b64encode(str(value).encode("utf-8")).decode("ascii")


def baseline_bindings(host_objects, local_objects, tolerance=0.01):
    result, used = {}, set()
    for host in host_objects:
        matches = [local for local in local_objects if local["id"] not in used and
                   local["resource"] == host["resource"] and local["lot"] == host["lot"] and
                   math.dist(local["position"], host["position"]) <= tolerance]
        if len(matches) != 1:
            raise ProtocolError("baseline object absent or ambiguous: " + host["id"])
        result[host["id"]] = matches[0]["id"]
        used.add(matches[0]["id"])
    if len(used) != len(local_objects):
        raise ProtocolError("local baseline contains objects not present on host")
    return result


def encode_frame(world):
    rows = [["T", world["epoch"], world["tick"], world["clock"]["ticks"], world["clock"]["speed"]]]
    rows += [["H", h["id"], h["funds"], h.get("home_lot", "0")] for h in world["households"]]
    for sim in world["sims"]:
        rows.append(["S", sim["id"], sim["household"], sim["lot"], *sim["position"], *[sim.get("motives", {}).get(m, 0) for m in MOTIVES], *sim.get("forward", [0, 0, 1])])
    for obj in world["objects"]:
        state = obj.get("state", {})
        rows.append(["O", obj["id"], b64(obj["resource"]), obj["lot"], *obj["position"], int(state.get("charred", False)), int(state.get("inventory", False)), *obj.get("forward", [0, 0, 1])])
        for key in ("Charred", "IsBroken", "IsDirty", "IsOn", "IsOpen", "IsRunning"):
            if key in state:
                value = state[key]
                token = "b:" + str(int(value)) if type(value) is bool else "d:" + str(value)
                rows.append(["P", obj["id"], key, b64(token)])
    for event in world.get("presentation", []):
        rows.append(["V", event["sequence"], event["domain"], b64(event["method"]), b64(event["result"]), *map(b64, event["arguments"])])
    return "\n".join("\t".join(map(str, row)) for row in rows) + "\n"


class NativeGuest:
    def __init__(self, memory):
        self.backend = NativeHost(memory, ".")
        self.rpc = self.backend.rpc
        self.epoch = None
        self.revision = 0

    async def initialize(self, world):
        if "presentation" not in world:
            raise ProtocolError("server omitted the required presentation history")
        info = await self.rpc.call("info")
        if "input_gate=installed" not in info or "animation_mirror=boundary-stream" not in info:
            raise ProtocolError("guest requires the patched engine and generated presentation adapters")
        local = await self.backend.capture()
        bindings = baseline_bindings(world["objects"], local["objects"])
        # Rename collisions are resolved in two phases; host/local IDs may overlap.
        for index, (host_id, local_id) in enumerate(bindings.items()):
            await self.rpc.call("bind", ["o:pending-" + str(index), local_id])
        for index, host_id in enumerate(bindings):
            await self.rpc.call("bind", [host_id, "o:pending-" + str(index)])
        await self.rpc.call("role", ["guest"])
        self.epoch = world["epoch"]
        return info

    async def apply(self, world, revision):
        if self.epoch is None:
            await self.initialize(world)
        if world["epoch"] != self.epoch:
            raise ProtocolError("host world changed; reload its checkpoint before reconnecting")
        frame = encode_frame(world)
        await self.rpc.call("mirror_begin", [world["epoch"], revision])
        for offset in range(0, len(frame), 4000):
            await self.rpc.call("mirror_part", [offset, b64(frame[offset:offset + 4000])])
        applied = int(await self.rpc.call("mirror_commit"))
        if applied != revision:
            raise ProtocolError("native mirror did not commit requested revision")
        self.revision = revision

    async def inputs(self):
        lines = un64(await self.rpc.call("poll_input")).splitlines()
        result = []
        for line in lines:
            p = line.split("\t")
            if len(p) == 6 and p[1] == "go_here":
                action = {"kind": "go_here", "actor": p[2], "position": list(map(float, p[3:6]))}
            elif len(p) == 5 and p[1] == "interact":
                action = {"kind": "interact", "actor": p[2], "target": p[3], "definition": un64(p[4])}
            else:
                raise ProtocolError("unsupported intercepted input")
            result.append((int(p[0]), action))
        return result

    async def ack_input(self, sequence):
        await self.rpc.call("ack_input", [sequence])
