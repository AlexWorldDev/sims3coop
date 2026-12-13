"""Host-authoritative session state machine, independent of TS3 and transport."""
import copy
import time

from .protocol import ProtocolError, SessionBusy
from .world import REQUEST, integer, text, validate_intent, validate_world


class Authority:
    def __init__(self, journal, *, now=time.monotonic, allow_shared=False):
        self.journal, self.now = journal, now
        self.allow_shared = allow_shared is True
        self.world = None
        self.revision = 0
        self.host_online = False
        self.last_host = 0
        self.peers = {}
        self.capabilities = set()
        self.speed_votes = {}
        self.checkpoint = None
        self.parked = False

    def attach(self, player, household):
        if player not in ("one", "two") or player in self.peers:
            raise ProtocolError("invalid or already connected player")
        from .server import identifier
        identifier(household)
        if self.world and not any(h["id"] == household for h in self.world["households"]):
            raise ProtocolError("selected household absent from host world")
        self.journal.reserve_household(player, household, allow_shared=self.allow_shared)
        self.peers[player] = {"household": household, "ready": False, "revision": 0, "last_ack": 0}
        # Reconnection always starts paused until its fresh world is acknowledged.
        self.speed_votes[player] = 0
        if player == "one":
            self.host_online = True
            self.last_host = self.now()

    def detach(self, player):
        self.peers.pop(player, None)
        self.speed_votes.pop(player, None)
        if player == "one":
            self.host_online = False
        # Disconnect is a pause vote even if only the host remains.
        for vote in self.speed_votes:
            self.speed_votes[vote] = 0
        if self.checkpoint and self.checkpoint["stage"] not in ("complete", "failed"):
            self.checkpoint = {**self.checkpoint, "stage": "failed", "error": "player disconnected during checkpoint"}

    def publish(self, player, world, capabilities):
        if player != "one" or not self.host_online:
            raise ProtocolError("only the connected host may publish world facts")
        clean = validate_world(world)
        if not isinstance(capabilities, list) or len(capabilities) > 32:
            raise ProtocolError("invalid adapter capabilities")
        for capability in capabilities:
            text(capability, 64, "capability")
        if self.world and clean["epoch"] == self.world["epoch"] and clean["tick"] <= self.world["tick"]:
            raise ProtocolError("stale host world")
        available = {h["id"] for h in clean["households"]}
        if any(p["household"] not in available for p in self.peers.values()):
            raise ProtocolError("reserved household absent from host world")
        changed = not self.world or self.world["epoch"] != clean["epoch"]
        if changed:
            self.journal.new_epoch(clean["epoch"])
            for peer in self.peers.values():
                peer["ready"] = False
            for vote in self.speed_votes:
                self.speed_votes[vote] = 0
            if self.checkpoint and self.checkpoint["stage"] not in ("complete", "failed"):
                self.checkpoint = {**self.checkpoint, "stage": "failed", "error": "host world changed"}
        self.world = clean
        self.parked = False
        self.capabilities = set(capabilities)
        self.revision += 1
        self.last_host = self.now()
        self.advance_checkpoint()

    def acknowledge(self, player, epoch, revision):
        if not self.world or epoch != self.world["epoch"]:
            raise ProtocolError("cannot acknowledge a different world")
        integer(revision, 1, self.revision, "applied revision")
        peer = self.peers[player]
        if revision < peer["revision"]:
            raise ProtocolError("mirror revision moved backwards")
        peer["revision"], peer["ready"], peer["last_ack"] = revision, True, self.now()
        self.advance_checkpoint()

    def available(self):
        return bool(self.world and self.host_online and self.now() - self.last_host <= 5)

    def idle_host(self, player, epoch, revision):
        if player != "one":
            raise ProtocolError("only the host may confirm an idle world")
        # A guest may have just arrived. Do not hide a world already sent.
        if (len(self.peers) != 1 or not self.world or epoch != self.world["epoch"]
                or revision != self.revision or self.world["clock"]["speed"] != 0
                or self.speed_votes.get("one") != 0
                or self.checkpoint and self.checkpoint["stage"] not in ("complete", "failed")):
            return
        self.parked = True
        self.last_host = self.now()
        self.acknowledge(player, epoch, revision)

    def mirrors_ready(self):
        return bool(self.peers) and all(p["ready"] and self.now() - p["last_ack"] <= 5 for p in self.peers.values())

    def require_ready(self, player):
        if player not in self.peers or not self.available() or not self.mirrors_ready():
            raise SessionBusy("session is waiting for host or mirror readiness")
        if self.checkpoint and self.checkpoint["stage"] not in ("complete", "failed"):
            raise SessionBusy("checkpoint barrier blocks gameplay commands")

    def submit(self, player, request, epoch, action):
        if not isinstance(request, str) or not REQUEST.fullmatch(request):
            raise ProtocolError("invalid request ID")
        if not self.world or epoch != self.world["epoch"]:
            raise ProtocolError("intent refers to a different world")
        # Duplicates must remain queryable after an object is consumed/deleted.
        old = self.journal.db.execute("SELECT serial FROM commands WHERE player=? AND request=?", (player, request)).fetchone()
        if old:
            return self.journal.accept(player, request, epoch, action)
        self.require_ready(player)
        clean = validate_intent(action, self.peers[player]["household"], self.world, self.capabilities)
        return self.journal.accept(player, request, epoch, clean)

    def dispatch(self):
        if not self.available() or not self.mirrors_ready():
            return []
        commands = self.journal.pending(self.world["epoch"])
        # One game command in flight: shared targets and queues are serialized by the host.
        if commands:
            command = commands[0]
            if command["player"] not in self.peers:
                return []
            self.journal.dispatch(command["serial"])
            return [{**self.journal.get(command["serial"]), "household": self.peers[command["player"]]["household"]}]
        self.advance_checkpoint()
        return []

    def outcome(self, player, serial, epoch, status, result):
        if player != "one" or not self.available() or epoch != self.world["epoch"]:
            raise ProtocolError("only the current host can resolve commands")
        if len(__import__("json").dumps(result)) > 16384:
            raise ProtocolError("command result too large")
        outcome = self.journal.finish(serial, epoch, status, result)
        self.advance_checkpoint()
        return outcome

    def vote_speed(self, player, speed):
        self.require_ready(player)
        self.speed_votes[player] = integer(speed, 0, 3, "speed vote")

    def effective_speed(self):
        barrier = self.checkpoint and self.checkpoint["stage"] not in ("complete", "failed")
        if barrier or not self.available() or not self.mirrors_ready():
            return 0
        # Either player may pause; acceleration requires both to request it.
        return min(self.speed_votes.values(), default=0)

    def request_checkpoint(self, player, request):
        if not isinstance(request, str) or not REQUEST.fullmatch(request):
            raise ProtocolError("invalid checkpoint ID")
        if self.checkpoint and self.checkpoint["id"] == request:
            return copy.deepcopy(self.checkpoint)
        self.require_ready(player)
        if "save" not in self.capabilities:
            raise ProtocolError("host adapter does not support native saving")
        self.checkpoint = {"id": request, "epoch": self.world["epoch"], "stage": "draining", "deadline": self.now() + 600}
        # Saves end paused. No surprise auto-resume after a timeout/reconnect.
        for vote in self.speed_votes:
            self.speed_votes[vote] = 0
        self.advance_checkpoint()
        return copy.deepcopy(self.checkpoint)

    def advance_checkpoint(self):
        checkpoint = self.checkpoint
        if checkpoint and checkpoint["stage"] not in ("complete", "failed") and self.now() > checkpoint["deadline"]:
            checkpoint.update(stage="failed", error="checkpoint deadline exceeded; session remains paused")
        if not checkpoint or not self.world or checkpoint["stage"] in ("complete", "failed", "saving", "uploading"):
            return
        if checkpoint["stage"] == "draining":
            if self.journal.pending(self.world["epoch"]):
                return
            # Require a subsequently published paused frame, not an optimistic pause request.
            checkpoint.update(stage="pausing", minimum_revision=self.revision + 1)
        elif checkpoint["stage"] == "pausing":
            if self.revision < checkpoint["minimum_revision"] or self.world["clock"]["speed"] != 0:
                return
            checkpoint.update(stage="mirroring", revision=self.revision)
        if checkpoint["stage"] == "mirroring" and self.mirrors_ready() and all(
            p["ready"] and p["revision"] >= checkpoint["revision"] for p in self.peers.values()
        ):
            checkpoint["stage"] = "saving"

    def saved(self, player, request, epoch, *, error=None):
        checkpoint = self.checkpoint
        if player != "one" or not checkpoint or checkpoint["id"] != request or checkpoint["epoch"] != epoch or checkpoint["stage"] != "saving":
            raise ProtocolError("unexpected native save result")
        checkpoint["stage"] = "failed" if error else "uploading"
        if error:
            checkpoint["error"] = text(error, 1024, "save error")

    def checkpoint_committed(self, request, digest):
        if not self.checkpoint or self.checkpoint["id"] != request or self.checkpoint["stage"] != "uploading":
            raise ProtocolError("checkpoint is not awaiting an archive")
        self.checkpoint.update(stage="complete", sha256=digest)

    def view(self, player, after=0, *, include_world=True):
        peer = self.peers[player]
        return {"type": "authority", "revision": self.revision, "players": len(self.peers),
                "status": "ready" if self.available() and self.mirrors_ready() else "waiting",
                "world": copy.deepcopy(self.world) if include_world else None, "household": peer["household"],
                "speed": self.effective_speed(), "capabilities": sorted(self.capabilities),
                "commands": self.dispatch() if player == "one" else [],
                "results": self.journal.results(player, after), "checkpoint": copy.deepcopy(self.checkpoint)}
