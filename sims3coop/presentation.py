"""Baseline object binding and native mirror frame encoding.

ObjectGuid values are local to a process. Prefer saved identities and only
fall back to unambiguous resource, placement and position matches.
"""
import base64
import math
from collections import defaultdict

from .native import MOTIVES, NativeHost, un64
from .protocol import ProtocolError
from .containment import containment_graph
from .world import validate_world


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


def baseline_world_bindings(host, local, tolerance=0.01):
    hp, order = containment_graph(host["sims"], host["objects"], host.get("containers", []), host.get("attachments", []))
    lp, _ = containment_graph(local["sims"], local["objects"], local.get("containers", []), local.get("attachments", []))
    # Bind world objects first, then descend through already bound owners.
    depth_order = [o["id"] for o in host["objects"] if o["id"] not in hp] + order
    host_objects = {o["id"]: o for o in host["objects"]}
    # 1.67 may regenerate persistent tokens on load. A changed lamp elsewhere
    # must not invalidate an otherwise identical set of books in one inventory.
    local_objects = {o["id"]: o for o in local["objects"]}
    mapping = {s["id"]: s["id"] for s in host["sims"]}
    used = set()
    identities, by_resource, by_placement = {}, defaultdict(list), defaultdict(list)
    for obj in local["objects"]:
        token = obj.get("identity")
        if token:
            if token in identities:
                raise ProtocolError("duplicate local persistent object identity")
            identities[token] = obj
        if obj["id"] in lp:
            by_placement[(obj["resource"], tuple(sorted(lp[obj["id"]].items())))].append(obj)
        else:
            by_resource[(obj["resource"], obj["lot"])].append(obj)
    # Reserve all shared tokens first. A fallback encountered earlier in the
    # traversal must never consume the sole valid partner of a later item.
    host_tokens = set()
    for hid, obj in host_objects.items():
        token = obj.get("identity")
        if token:
            if token in host_tokens:
                raise ProtocolError("duplicate host persistent object identity")
            host_tokens.add(token)
        if token in identities:
            candidate = identities[token]
            if candidate["id"] in used or candidate["resource"] != obj["resource"] or (obj.get("class") and candidate.get("class") and obj["class"] != candidate["class"]):
                raise ProtocolError("persistent object identity conflicts with its resource/class")
            mapping[hid] = candidate["id"]; used.add(candidate["id"])

    def group_key(item, placement):
        location = tuple(sorted(placement.items())) if placement else tuple(item["position"])
        return item["resource"], item.get("class"), item["lot"], location

    def groups(objects, placements):
        result = defaultdict(set)
        for oid, item in objects.items():
            result[group_key(item, placements.get(oid))].add(oid)
        return result

    host_groups, local_groups = groups(host_objects, hp), groups(local_objects, lp)
    host_bags = {c["owner"]: c["items"] for c in host.get("containers", [])}
    local_bags = {c["owner"]: c["items"] for c in local.get("containers", [])}

    def bind_ingredients(group, peers, owner, local_owner):
        # Inventory transforms are transient. Prefer persistent bindings and
        # surviving native IDs. Only use inventory order for regenerated IDs
        # when both complete inventories have aligned slots and known anchors.
        if not peers or len(group) != len(peers):
            return False
        left, right = host_bags[owner], local_bags.get(local_owner, [])
        pairs = {}
        for oid in group:
            if oid in mapping:
                pairs[oid] = mapping[oid]
            elif oid in peers and oid not in used:
                pairs[oid] = oid
        if len(pairs) == len(group) - 1 and len(peers - set(pairs.values())) == 1:
            pairs[next(iter(group - pairs.keys()))] = next(iter(peers - set(pairs.values())))
        if len(pairs) != len(group):
            if len(left) != len(right):
                return False
            for a, b in zip(left, right):
                known = pairs.get(a, mapping.get(a, a if a in local_objects else None))
                if (known is not None and known != b) or (a in group) != (b in peers):
                    return False
                if a in group:
                    pairs[a] = b
                elif known is None:
                    return False
        if set(pairs.values()) != peers:
            return False
        for a, b in pairs.items():
            if (b in used and mapping.get(a) != b or
                    host_objects[a].get("state") != local_objects[b].get("state")):
                return False
        mapping.update(pairs)
        used.update(peers)
        return True

    for hid in depth_order:
        if hid not in host_objects or hid in mapping:
            continue
        obj = host_objects[hid]
        placement = hp.get(hid)
        expected = None
        if placement:
            expected = dict(placement)
            key = "owner" if placement["kind"] == "inventory" else "parent"
            if placement[key] not in mapping:
                raise ProtocolError("baseline parent not bound")
            expected[key] = mapping[placement[key]]
        if obj.get("class") and hid.startswith("o:") and hid[2:].isdigit():
            group = host_groups[group_key(obj, placement)]
            peers = local_groups.get(group_key(obj, expected))
            if (placement and placement["kind"] == "inventory" and
                    obj["class"] == "Sims3.Gameplay.Objects.FoodObjects.Ingredient"):
                if bind_ingredients(group, peers, placement["owner"], expected["owner"]):
                    continue
                raise ProtocolError(f"ingredient inventory differs: owner={expected['owner']}, "
                                    f"host={len(group)}, guest={len(peers or ())}, item={hid}")
            if group == peers and all(
                    oid.startswith("o:") and oid[2:].isdigit() and
                    (mapping.get(oid) == oid if oid in mapping else oid not in used) and
                    all(host_objects[oid].get(k) == local_objects[oid].get(k)
                        for k in ("position", "forward", "state")) for oid in group):
                for oid in group:
                    mapping[oid] = oid
                    used.add(oid)
                continue
        pool = by_placement[(obj["resource"], tuple(sorted(expected.items())))] if placement else by_resource[(obj["resource"], obj["lot"])]
        candidates = [o for o in pool if o["id"] not in used and
                      (placement or math.dist(o["position"], obj["position"]) <= tolerance) and
                      (not obj.get("class") or not o.get("class") or obj["class"] == o["class"])]
        if len(candidates) != 1:
            raise ProtocolError(f"baseline item absent or ambiguous: {hid}, class={obj.get('class', '?')}, "
                                f"resource={obj['resource']}, lot={obj['lot']}, placement={expected}, "
                                f"matches={len(candidates)}, host={len(host_objects)}, guest={len(local_objects)}")
        mapping[hid] = candidates[0]["id"]; used.add(candidates[0]["id"])
    if len(used) != len(local["objects"]):
        extra = next(o for o in local["objects"] if o["id"] not in used)
        raise ProtocolError(f"baseline has unbound local objects: {extra['id']}, class={extra.get('class', '?')}, "
                            f"resource={extra['resource']}, lot={extra['lot']}, placement={lp.get(extra['id'])}, "
                            f"host={len(host_objects)}, guest={len(local_objects)}")
    return {oid: mapping[oid] for oid in host_objects}


def encode_frame(world, *, changed_objects=None):
    rows = [["T", world["epoch"], world["tick"], world["clock"]["ticks"], world["clock"]["speed"]]]
    rows += [["H", h["id"], h["funds"], h.get("home_lot", "0")] for h in world["households"]]
    for sim in world["sims"]:
        rows.append(["S", sim["id"], sim["household"], sim["lot"], *sim["position"], *[sim.get("motives", {}).get(m, 0) for m in MOTIVES], *sim.get("forward", [0, 0, 1])])
        for item in sim.get("queue", []):
            rows.append(["Q", sim["id"], item["id"], b64(item["definition"]), item["stage"], b64(item.get("caption", item["definition"])), item.get("target", "0"), item.get("group", item["id"]), int(item.get("hidden", False)), item.get("progress", -1), int(item.get("nested", False)), int(item.get("cancellable", True))])
            if item.get("autonomous"):
                rows[-1].append(1)
    for obj in world["objects"]:
        if changed_objects is not None and obj["id"] not in changed_objects:
            continue
        state = obj.get("state", {})
        row = ["O", obj["id"], b64(obj["resource"]), obj["lot"], *obj["position"], int(state.get("charred", False)), int(state.get("inventory", False)), *obj.get("forward", [0, 0, 1])]
        if "identity" in obj:
            row.append(obj["identity"])
            if "class" in obj:
                row.append(b64(obj["class"]))
        rows.append(row)
        for key in ("Charred", "IsBroken", "IsDirty", "IsOn", "IsOpen", "IsRunning"):
            if key in state:
                value = state[key]
                token = "b:" + str(int(value)) if type(value) is bool else "d:" + str(value)
                rows.append(["P", obj["id"], key, b64(token)])
    floor = world.get("presentation_base", 0)
    rows.append(["W", floor, world.get("presentation_head", floor + len(world.get("presentation", [])))])
    for kind, events in (("V", world.get("presentation", [])), ("B", world.get("presentation_baseline", world.get("presentation", [])))):
        for event in events:
            rows.append([kind, event["sequence"], event["domain"], b64(event["method"]), b64(event["result"]), *map(b64, event["arguments"])])
    for container in world.get("containers", []):
        rows.append(["I", container["owner"], ",".join(container["items"])])
    _, order = containment_graph(world["sims"], world["objects"], world.get("containers", []), world.get("attachments", []))
    attachments = {a["child"]: a for a in world.get("attachments", [])}
    for child in order:
        if child in attachments:
            attachment = attachments[child]
            row = ["A", child, attachment["parent"], attachment["slot"], int(attachment["bone"])]
            if not attachment.get("occupy", True):
                row.append(0)
            rows.append(row)
    return "\n".join("\t".join(map(str, row)) for row in rows) + "\n"


class NativeGuest:
    def __init__(self, memory):
        self.backend = NativeHost(memory, ".")
        self.rpc = self.backend.rpc
        self.epoch = None
        self.revision = 0
        self.native_revision = 0
        self.combined_controls = False
        self._object_delta = False
        self._previous = None
        self._delta_count = 0

    async def initialize(self, world):
        if "presentation" not in world:
            raise ProtocolError("server omitted the required presentation history")
        info = await self.rpc.call("info")
        self.combined_controls = "controls=combined-v1" in info.split("\t")
        pages = "binding=pages-v1" in info.split("\t")
        self._object_delta = ("object_delta=v1" in info and getattr(self.rpc.memory, "supports_bulk", False)
                              or pages and "object_delta=pages-v1" in info.split("\t"))
        if "input_gate=installed" not in info or "animation_mirror=boundary-stream" not in info or "containers=inventory-slot" not in info:
            raise ProtocolError("guest requires the patched engine and generated presentation adapters")
        status = (await self.rpc.call("mirror_status")).split("\t")
        previous_epoch = un64(status[0])
        if previous_epoch and previous_epoch != world["epoch"]:
            raise ProtocolError("guest contains a different host world; reload its checkpoint")
        self.native_revision = int(status[1])
        if not previous_epoch:
            # The mod allows incremental enumeration before switching to guest.
            self.backend.sliced_catalog = ("catalog=sliced-v1" in info.split("\t") and
                                           (pages or getattr(self.rpc.memory, "supports_bulk", False)))
            try:
                local = await self.backend.capture()
            finally:
                self.backend.sliced_catalog = False
            ahead = local["clock"]["ticks"] - world["clock"]["ticks"]
            if ahead > 75:
                raise ProtocolError(f"Гость опережает хоста на {ahead} игровых тиков. "
                                    "Перезагрузите общую копию на обоих ПК без сохранения и оставьте игру на паузе.")
            bindings = baseline_world_bindings(world, local)
            if pages or (getattr(self.rpc.memory, "supports_bulk", False) and "binding=bulk-v1" in info):
                table = "".join(f"{host_id}\t{local_id}\n" for host_id, local_id in bindings.items())
                if pages:
                    await self.rpc.call("mirror_bind_begin")
                    for offset in range(0, len(table), 8000):
                        await self.rpc.call("mirror_bind_part", [offset, b64(table[offset:offset+8000])])
                    sequence = "pages"
                else:
                    sequence = self.rpc.memory.write_bulk(self.rpc.epoch, table)
                count = await self.rpc.call("mirror_bind_bulk", [sequence, len(bindings)])
                if int(count) != len(bindings):
                    raise ProtocolError("incomplete guest object bindings")
            else:
                # Legacy paged transport needs temporary IDs for permutations.
                for index, (host_id, local_id) in enumerate(bindings.items()):
                    await self.rpc.call("bind", ["o:pending-" + str(index), local_id])
                for index, host_id in enumerate(bindings):
                    await self.rpc.call("bind", [host_id, "o:pending-" + str(index)])
        await self.rpc.call("role", ["guest"])
        self.epoch = world["epoch"]
        return info

    async def apply(self, world, revision):
        world = validate_world(world)
        if self.epoch is None:
            await self.initialize(world)
        if world["epoch"] != self.epoch:
            raise ProtocolError("host world changed; reload its checkpoint before reconnecting")
        # A delta never creates/deletes items. A different catalog, ownership
        # change, reconnect or periodic refresh requires a complete frame.
        changed = None
        current = {o["id"]: o for o in world["objects"]}
        if self._object_delta and self._previous is not None and self._delta_count < 30:
            objects, containers, attachments = self._previous
            if (current.keys() == objects.keys() and containers == world["containers"]
                    and attachments == world["attachments"]):
                changed = {oid for oid in current if current[oid] != objects[oid]}
        frame = encode_frame(world, changed_objects=changed)
        # A restarted server may restart its network revision counter. Native
        # transaction IDs remain monotonic within the loaded guest world.
        transaction = max(revision, self.native_revision + 1)
        if getattr(self.rpc.memory, "supports_bulk", False):
            sequence = self.rpc.memory.write_bulk(self.rpc.epoch, frame)
            parts = [world["epoch"], transaction, sequence]
            if changed is not None:
                parts.extend([self.native_revision, len(current)])
            applied = int(await self.rpc.call("mirror_delta" if changed is not None else "mirror_bulk", parts))
        else:
            parts = [world["epoch"], transaction]
            if changed is not None:
                parts.extend([self.native_revision, len(current)])
            await self.rpc.call("mirror_begin", parts)
            for offset in range(0, len(frame), 8000):
                await self.rpc.call("mirror_part", [offset, b64(frame[offset:offset + 8000])])
            applied = int(await self.rpc.call("mirror_commit"))
        if applied != transaction:
            raise ProtocolError("native mirror did not commit requested revision")
        self.native_revision = transaction
        self.revision = revision
        self._previous = current, world["containers"], world["attachments"]
        self._delta_count = self._delta_count + 1 if changed is not None else 0

    async def controls(self):
        vote, payload = (await self.rpc.call("poll_controls")).split("\t", 1)
        return int(vote), self.decode_inputs(payload)

    async def inputs(self):
        return self.decode_inputs(await self.rpc.call("poll_input"))

    @staticmethod
    def decode_inputs(payload):
        lines = un64(payload).splitlines()
        result = []
        for line in lines:
            p = line.split("\t")
            if len(p) == 2 and p[0] == "E":
                import logging
                logging.getLogger("sims3coop").warning("Guest input rejected locally: %s", un64(p[1]))
                continue
            if len(p) == 6 and p[1] == "go_here":
                action = {"kind": "go_here", "actor": p[2], "position": list(map(float, p[3:6]))}
            elif len(p) in (5, 9) and p[1] == "interact":
                action = {"kind": "interact", "actor": p[2], "target": p[3], "definition": un64(p[4])}
                if len(p) == 9:
                    action["choice"] = {"caption": un64(p[5]), "path": un64(p[6]).splitlines(), "variant": un64(p[7]), "selected": un64(p[8]).splitlines()}
            elif len(p) == 4 and p[1] == "cancel":
                action = {"kind": "cancel", "actor": p[2], "interaction": p[3]}
            else:
                raise ProtocolError("unsupported intercepted input")
            result.append((int(p[0]), action))
        return result

    async def ack_input(self, sequence):
        await self.rpc.call("ack_input", [sequence])
