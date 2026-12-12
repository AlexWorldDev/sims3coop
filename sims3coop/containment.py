"""Validate complete inventory/slot ownership and derive stable application order."""
from .protocol import ProtocolError


def containment_graph(sims, objects, containers, attachments):
    entities = {s["id"] for s in sims} | {o["id"] for o in objects}
    item_ids = {o["id"] for o in objects}
    if not isinstance(containers, list) or not isinstance(attachments, list) or len(containers) + len(attachments) > 32768:
        raise ProtocolError("invalid containment catalog")
    owners, positions, seen_owners, occupied = {}, {}, set(), set()
    for container in containers:
        if not isinstance(container, dict):
            raise ProtocolError("invalid inventory record")
        owner, items = container.get("owner"), container.get("items")
        if not isinstance(owner, str) or owner not in entities or owner in seen_owners or not isinstance(items, list) or len(items) > 2048:
            raise ProtocolError("unknown/duplicate inventory or invalid item count")
        seen_owners.add(owner)
        for item in items:
            if not isinstance(item, str) or item not in item_ids or item in owners or item == owner:
                raise ProtocolError("inventory item absent, duplicated or self-owned")
            owners[item] = owner
            positions[item] = {"kind": "inventory", "owner": owner}
    for attachment in attachments:
        if not isinstance(attachment, dict):
            raise ProtocolError("invalid attachment record")
        child, parent, slot, bone = (attachment.get(k) for k in ("child", "parent", "slot", "bone"))
        occupy = attachment.get("occupy", True)
        if not isinstance(child, str) or not isinstance(parent, str) or child not in entities or parent not in entities or child == parent or child in owners:
            raise ProtocolError("attachment has an unknown or multiply owned entity")
        if type(slot) is not int or not 0 <= slot <= 0xFFFFFFFF or type(bone) is not bool or type(occupy) is not bool:
            raise ProtocolError("invalid attachment slot")
        key = (parent, slot, bone)
        if occupy and key in occupied:
            raise ProtocolError("attachment slot has two occupants")
        if occupy:
            occupied.add(key)
        owners[child] = parent
        positions[child] = {"kind": "slot", "parent": parent, "slot": slot, "bone": bone}
        if not occupy:
            positions[child]["occupy"] = False
    # Iterative graph walk also covers cycles crossing inventories and slots.
    depths = {}
    for entity in entities:
        path, seen, cursor = [], set(), entity
        while cursor not in depths and cursor in owners:
            if cursor in seen:
                raise ProtocolError("containment cycle")
            seen.add(cursor); path.append(cursor); cursor = owners[cursor]
        depth = depths.get(cursor, 0)
        for child in reversed(path):
            depth += 1
            depths[child] = depth
    for obj in objects:
        reported = obj.get("state", {}).get("inventory")
        if reported is not None and type(reported) is not bool:
            raise ProtocolError("inventory flag must be boolean")
        is_inventory = positions.get(obj["id"], {}).get("kind") == "inventory"
        if reported is not None and reported != is_inventory:
            raise ProtocolError("inventory flag disagrees with authoritative membership")
    return positions, sorted(positions, key=lambda x: (depths.get(x, 0), x))
