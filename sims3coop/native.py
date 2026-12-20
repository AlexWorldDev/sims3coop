"""Typed companion-side RPC for the native TS3 command backend.

Capabilities are inspected from the running mod. Contract tests use a substitute
game API and cannot establish compatibility with the actual Sims 3 runtime.
"""
import asyncio
import base64
import logging
from pathlib import Path
import secrets
import time

from .mailbox import INBOUND, OUTBOUND, parse_state, read_slot, write_slot
from .protocol import ProtocolError
from .world import validate_world

MOTIVES = ("Hunger", "Energy", "Bladder", "Social", "Hygiene", "Fun")
LARGE_RPC = {"catalog", "catalog_bulk", "catalog_sliced", "mirror_bind_bulk",
             "mirror_bulk", "mirror_commit", "mirror_delta"}
READ_ONLY_RPC = {"info", "mirror_status", "catalog", "catalog_bulk", "catalog_sliced", "page"}


def un64(value):
    return base64.b64decode(value, validate=True).decode("utf-8")


def parse_capture(text):
    world = {"households": [], "sims": [], "objects": [], "presentation": [], "presentation_baseline": [], "containers": [], "attachments": []}
    sims = {}
    objects = {}
    for line in text.splitlines():
        parts = line.split("\t")
        if parts[0] == "T" and len(parts) == 5:
            world.update(epoch=parts[1], tick=int(parts[2]), clock={"ticks": int(parts[3]), "speed": int(parts[4])})
        elif parts[0] == "H" and len(parts) == 4:
            world["households"].append({"id": parts[1], "funds": int(parts[2]), "home_lot": parts[3]})
        elif parts[0] == "S" and len(parts) in (13, 16):
            sim = {"id": parts[1], "household": parts[2], "lot": parts[3],
                   "position": [float(v) for v in parts[4:7]],
                   "motives": dict(zip(MOTIVES, map(float, parts[7:13]))), "queue": []}
            if len(parts) == 16:
                sim["forward"] = list(map(float, parts[13:16]))
            world["sims"].append(sim)
            sims[sim["id"]] = sim
        elif parts[0] == "Q" and len(parts) in (5, 12, 13):
            if parts[1] not in sims:
                raise ProtocolError("native queue references absent sim")
            sims[parts[1]]["queue"].append({"id": parts[2], "definition": un64(parts[3]), "stage": parts[4]})
            if len(parts) == 13:
                if parts[12] not in ("0", "1"):
                    raise ProtocolError("invalid autonomous flag")
                sims[parts[1]]["queue"][-1]["autonomous"] = parts[12] == "1"
            if len(parts) >= 12:
                sims[parts[1]]["queue"][-1].update(caption=un64(parts[5]), target=parts[6], group=parts[7], hidden=parts[8] == "1", progress=float(parts[9]), nested=parts[10] == "1", cancellable=parts[11] == "1")
        elif parts[0] == "O" and len(parts) in (9, 12, 13, 14):
            obj = {"id": parts[1], "resource": un64(parts[2]), "lot": parts[3],
                                     "position": [float(v) for v in parts[4:7]],
                                     "state": {"charred": parts[7] == "1", "inventory": parts[8] == "1"}}
            if len(parts) >= 12:
                obj["forward"] = list(map(float, parts[9:12]))
            if len(parts) >= 13:
                obj["identity"] = parts[12]
            if len(parts) == 14:
                obj["class"] = un64(parts[13])
            world["objects"].append(obj)
            objects[obj["id"]] = obj
        elif parts[0] == "P" and len(parts) == 4:
            token = un64(parts[3])
            if parts[1] not in objects or not token.startswith(("b:", "d:")):
                raise ProtocolError("invalid object scalar record")
            objects[parts[1]]["state"][parts[2]] = token == "b:1" if token.startswith("b:") else float(token[2:])
        elif parts[0] in ("V", "B") and len(parts) >= 5:
            world["presentation" if parts[0] == "V" else "presentation_baseline"].append({"sequence": int(parts[1]), "domain": parts[2], "method": un64(parts[3]),
                                          "result": un64(parts[4]), "arguments": [un64(p) for p in parts[5:]]})
        elif parts[0] == "W" and len(parts) == 3:
            world["presentation_base"], world["presentation_head"] = int(parts[1]), int(parts[2])
        elif parts[0] == "I" and len(parts) == 3:
            world["containers"].append({"owner": parts[1], "items": parts[2].split(",") if parts[2] else []})
        elif parts[0] == "A" and len(parts) in (5, 6):
            if parts[4] not in ("0", "1") or (len(parts) == 6 and parts[5] not in ("0", "1")):
                raise ProtocolError("invalid attachment bone flag")
            world["attachments"].append({"child": parts[1], "parent": parts[2], "slot": int(parts[3]), "bone": parts[4] == "1"})
            if len(parts) == 6:
                world["attachments"][-1]["occupy"] = parts[5] == "1"
        else:
            raise ProtocolError("unrecognized native snapshot record")
    return validate_world(world)


class NativeRPC:
    def __init__(self, memory):
        self.memory = memory
        first = read_slot(memory, OUTBOUND)
        if not first:
            raise ProtocolError("native mod is not ready")
        state = parse_state(first[1])
        self.epoch, self.household = state["epoch"], state["household"]
        old = read_slot(memory, INBOUND)
        self.seq = old[0] + 2 if old else 2
        self.lock = asyncio.Lock()
        self.failure = None
        self.observed = set()

    async def prepare_frames(self):
        """Negotiate optional large frames once, before joining the network."""
        if self.memory.supports_bulk:
            return
        if self.household == "0":
            raise ProtocolError("Сначала выберите семью и дождитесь режима жизни")
        if getattr(self.memory, "prefer_pages", False) is True:
            if getattr(self.memory, "allow_blocks", False) is True:
                logging.getLogger("sims3coop").info("Обмен блоками по 64 КБ")
                info = await self.call("info", ["blocks"])
            else:
                logging.getLogger("sims3coop").info("Мало непрерывной памяти · обмен частями без запроса двух буферов по 8 МБ")
                info = await self.call("info")
        else:
            info = await self.call("info", ["frames"])
        if "frames=ready" not in info.split("\t"):
            return  # Keep the paged transport for constrained runtimes.
        self.memory.locate()
        if getattr(self.memory, "supports_bulk", None) is False:
            raise ProtocolError("Игра подготовила буферы, но часть недоступна. Повторите подключение на паузе.")
        current = read_slot(self.memory, OUTBOUND)
        if not current:
            raise ProtocolError("native mailbox unavailable after frame preparation")
        state = parse_state(current[1])
        if state["epoch"] != self.epoch or state["household"] != self.household:
            raise ProtocolError("world or household changed during frame preparation")

    async def call(self, operation, parts=(), *, request=None, timeout=None):
        async with self.lock:
            if self.failure:
                # Cleanup must not overwrite an outstanding game command.
                raise TimeoutError(self.failure)
            stage = operation + ("." + str(parts[0]) if operation == "info" and parts else "")
            first = stage not in self.observed and operation in LARGE_RPC | {"info", "role", "guest_pause", "mirror_status"}
            if first:
                self.observed.add(stage)
                logging.getLogger("sims3coop").info("Подключение · %s", stage)
            if timeout is None:
                timeout = 60 if operation in LARGE_RPC else 10
            request = request or secrets.token_hex(16)
            payload = "\t".join(str(p) for p in parts)
            if any("\t" in str(p) or "\n" in str(p) for p in parts):
                raise ProtocolError("invalid native argument delimiter")
            data = base64.b64encode(payload.encode("utf-8")).decode("ascii")
            message = f"NATIVE|{self.epoch}|{request}|{operation}|{data}"
            sent = self.seq
            write_slot(self.memory, INBOUND, sent, message)
            self.seq += 2
            started = progress = time.monotonic()
            deadline = started + timeout
            previous = None
            updates = 0
            scanned = warned = retried = False
            ack = None
            while time.monotonic() < deadline:
                item = read_slot(self.memory, OUTBOUND)
                if item:
                    state = parse_state(item[1])
                    if state["epoch"] != self.epoch:
                        raise ProtocolError("native world changed during RPC")
                    if previous != item[0]:
                        if previous is not None:
                            updates += 1
                        previous, progress = item[0], time.monotonic()
                    if state["native_reply"]:
                        result = un64(state["native_reply"]).split("\t", 2)
                        if len(result) == 3 and result[0] == request:
                            if result[1] != "ok":
                                raise ProtocolError("native operation failed: " + un64(result[2]))
                            if first:
                                logging.getLogger("sims3coop").info("Готово · %s · %.2f с", stage, time.monotonic()-started)
                                if operation in LARGE_RPC and hasattr(self.memory, "report_space"):
                                    self.memory.report_space(stage)
                            return result[2]
                now = time.monotonic()
                if updates >= 8 and not retried and operation == "info" and hasattr(self.memory, "acknowledged"):
                    ack = self.memory.acknowledged(sent)
                    if ack is False and read_slot(self.memory, INBOUND) == (sent, message):
                        # The pump is alive but skipped this sequence. Only
                        # repeat the idempotent handshake, keeping its ID.
                        sent = self.seq
                        self.seq += 2
                        write_slot(self.memory, INBOUND, sent, message)
                        retried = True
                if not warned and now - started >= 5:
                    logging.getLogger("sims3coop").warning(
                        "Жду ответ игры · %s · обновлений %d · лимит %s с", operation, updates, timeout)
                    warned = True
                # A stale array can retain its magic after a managed heap move.
                # Probe once; never replay a gameplay effect or a frame write.
                if (not scanned and timeout >= 10 and operation != "save"
                        and now - progress >= 4 and hasattr(self.memory, "refresh_stalled")):
                    scanned = True
                    if self.memory.refresh_stalled():
                        live = read_slot(self.memory, OUTBOUND)
                        if not live or parse_state(live[1])["epoch"] != self.epoch:
                            raise ProtocolError("world changed during mailbox recovery")
                        inbox = read_slot(self.memory, INBOUND)
                        previous_slot = (inbox is not None and inbox[0] == sent - 2 or
                                         sent == 2 and self.memory.read(INBOUND, 8) == bytes(8))
                        if operation in READ_ONLY_RPC and previous_slot:
                            write_slot(self.memory, INBOUND, sent, message)
                        deadline = max(deadline, time.monotonic() + 5)
                await asyncio.sleep(0.03)
            # Do not silently mint a different request ID and repeat a side effect.
            if hasattr(self.memory, "acknowledged"):
                ack = self.memory.acknowledged(sent)
            self.failure = (f"Нет ответа игры · операция {stage} · {time.monotonic()-started:.1f} с · "
                            f"скрипт принял {ack} · повтор {int(retried)} · "
                            f"обновлений {updates} · без обновлений {time.monotonic()-progress:.1f} с · "
                            f"поиск канала {int(scanned)} · результат неизвестен · {request}")
            if hasattr(self.memory, "report_space"):
                self.memory.report_space("таймаут")
            raise TimeoutError(self.failure)


def dormant_props(world):
    """Unreferenced TS3 prop templates recreated in the off-world pool on load."""
    referenced = {c["owner"] for c in world["containers"]}
    referenced.update(item for c in world["containers"] for item in c["items"])
    referenced.update(value for a in world["attachments"] for value in (a["child"], a["parent"]))
    referenced.update(q.get("target") for s in world["sims"] for q in s["queue"])
    for event in world["presentation"] + world["presentation_baseline"]:
        referenced.update(t[2:] for t in [event["result"], *event["arguments"]] if t.startswith("g:"))
    return {o["id"] for o in world["objects"]
            if o["lot"] == "18446744073709551615" and o["id"] not in referenced
            and o.get("class", "").startswith("Sims3.Gameplay.Objects.")
            and (o["position"] == [-20000] * 3 or
                 (o["position"] == [0] * 3 and o["class"] == "Sims3.Gameplay.Objects.FoodObjects.Ingredient"))}


class NativeHost:
    capabilities = ["go_here", "interact", "cancel", "menu", "move_object", "save"]

    def __init__(self, memory, saves_folder):
        self.rpc = NativeRPC(memory)
        self.saves = Path(saves_folder).resolve()
        self.world = None
        self._dormant = None
        self.sliced_catalog = False

    def decode_catalog(self, raw):
        world = parse_capture(raw)
        dormant = dormant_props(world)
        # Once an item enters gameplay it stays managed even if it later
        # returns off-world. Disappearing from the stream means destruction.
        if self._dormant is None:
            self._dormant = dormant
        else:
            self._dormant.intersection_update(dormant)
        world["objects"] = [o for o in world["objects"] if o["id"] not in self._dormant]
        self.world = world
        return world

    async def initialize(self):
        info = await self.rpc.call("info")
        self.sliced_catalog = "catalog=sliced-v1" in info.split("\t") and (
            getattr(self.rpc.memory, "supports_bulk", False) or "binding=pages-v1" in info.split("\t"))
        self.capabilities = list(type(self).capabilities)
        if "animation_mirror=boundary-stream" in info:
            self.capabilities.append("presentation-sacs-v1")
        if "containers=inventory-slot" in info:
            self.capabilities.append("inventory-slot-v1")
        await self.rpc.call("role", ["host"])
        return info

    async def capture(self):
        if getattr(self.rpc.memory, "supports_bulk", False):
            operation = "catalog_sliced" if self.sliced_catalog else "catalog_bulk"
            sequence = int(await self.rpc.call(operation))
            return self.decode_catalog(self.rpc.memory.read_bulk(self.rpc.epoch, sequence))
        length = int(await self.rpc.call("catalog_sliced" if self.sliced_catalog else "catalog"))
        if not 0 <= length <= 8 * 1024**2:
            raise ProtocolError("native capture too large")
        pieces = []
        for offset in range(0, length, 4000):
            pieces.append(un64(await self.rpc.call("page", [offset])))
        return self.decode_catalog("".join(pieces))

    async def speed(self, value):
        await self.rpc.call("speed", [value])

    async def poll_speed(self):
        value = int(await self.rpc.call("poll_speed"))
        return value if value >= 0 else None

    async def ack_speed(self, value):
        await self.rpc.call("ack_speed", [value])

    async def execute(self, command):
        action = command["action"]
        if not self.world or command["epoch"] != self.world["epoch"]:
            raise ProtocolError("native command refers to stale host world")
        kind = action["kind"]
        household = next((s["household"] for s in self.world["sims"] if s["id"] == action.get("actor")), None)
        if command.get("household") is not None:
            household = command["household"]
        if kind == "move_object":
            if household is None:
                household = next((h["id"] for h in self.world["households"] if h.get("home_lot") == next(o["lot"] for o in self.world["objects"] if o["id"] == action["target"])), None)
            parts = [household, action["target"], *action["position"]]
        else:
            parts = [household, action["actor"]]
            if kind == "go_here":
                parts += action["position"]
            elif kind in ("interact", "menu"):
                parts += [action["target"]]
                if kind == "interact":
                    parts += [action["definition"]]
                    if "choice" in action:
                        choice = action["choice"]
                        parts += [base64.b64encode(v.encode()).decode() for v in (choice["caption"], "\n".join(choice["path"]), choice["variant"], "\n".join(choice["selected"]) + ("\n" if choice["selected"] else ""))]
            elif kind == "cancel":
                parts += [action["interaction"]]
        try:
            result = await self.rpc.call(kind, parts, request="command-" + str(command["serial"]))
        except ProtocolError as exc:
            return {"status": "failed", "result": {"reason": str(exc)}}
        if kind == "menu":
            result = {"definitions": [un64(line) for line in un64(result).splitlines()]}
        elif kind in ("interact", "go_here"):
            result = {"interaction": result, "queued": True}
        else:
            result = {"native": result}
        return {"status": "completed", "result": result}

    async def save(self, request):
        target = self.saves / ("Coop_" + request + ".sims3")
        if target.exists():
            raise ValueError("native checkpoint target already exists")
        name = await self.rpc.call("save", [request], request="save-" + request, timeout=300)
        if name != target.name or not target.is_dir():
            raise ProtocolError("native saver did not produce the expected save directory")
        metadata = target / "Meta.data"
        if not metadata.is_file() or not metadata.stat().st_size or not any(p.is_file() and p.stat().st_size for p in target.glob("*.nhd")):
            raise ProtocolError("native saver produced an incomplete save (Meta.data/world missing)")
        return target
