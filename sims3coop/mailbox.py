"""Local bridge format. No sockets, file APIs or P/Invoke are needed inside the game."""
import struct

MAGIC = b"S3COOP_V1_4097AEE14B9C4B2691F0AB"
HEADER = 64
SLOT = 16384
TOTAL = HEADER + 2 * SLOT
OUTBOUND = HEADER
INBOUND = HEADER + SLOT


def initial_region():
    value = bytearray(TOTAL)
    value[:len(MAGIC)] = MAGIC
    struct.pack_into("<II", value, 32, 1, TOTAL)
    return value


def read_slot(memory, offset):
    before = memory.read(offset, 8)
    seq, length = struct.unpack("<II", before)
    if not seq or seq & 1 or length > SLOT - 8:
        return None
    data = memory.read(offset + 8, length)
    if memory.read(offset, 8) != before:
        return None
    return seq, data.decode("utf-8", errors="strict")


def write_slot(memory, offset, seq, text):
    data = text.encode("utf-8")
    if len(data) > SLOT - 8 or seq < 2 or seq & 1:
        raise ValueError("Invalid mailbox publication")
    memory.write(offset, struct.pack("<I", seq - 1))
    memory.write(offset + 4, struct.pack("<I", len(data)))
    memory.write(offset + 8, data)
    memory.write(offset, struct.pack("<I", seq))


def parse_state(text):
    fields = text.split("|")
    if len(fields) == 2 and fields[0] == "ERROR":
        raise ValueError("Game mod: " + fields[1])
    if len(fields) not in (8, 9) or fields[0] != "STATE":
        raise ValueError("Invalid game mailbox state")
    sims = []
    if fields[6]:
        for item in fields[6].split(";"):
            sid, lot, x, y, z = item.split(",")
            sims.append({"id": sid, "lot": lot, "position": [float(x), float(y), float(z)]})
    return {"epoch": fields[1], "tick": int(fields[2]), "household": fields[3],
            "funds": int(fields[4]), "name": fields[5], "sims": sims,
            "missing": int(fields[7]), "native_reply": fields[8] if len(fields) == 9 else None}


def format_apply(epoch, own_household, world):
    households = world.get("households", [])
    if not households:
        return f"APPLY|{epoch}|{own_household}|0|0|"
    if len(households) != 1:
        raise ValueError("Only two households are supported")
    remote = households[0]
    entries = []
    for sim in remote["sims"]:
        entries.append(",".join([sim["id"]] + [format(float(p), ".9g") for p in sim["position"]]))
    return "|".join(["APPLY", str(epoch), own_household, remote["household"],
                     str(remote["funds"]), ";".join(entries)])
