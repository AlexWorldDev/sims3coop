"""Crash-resistant command ledger. Accepted intents and terminal outcomes survive restart."""
import hashlib
import json
from pathlib import Path
import sqlite3

from .protocol import ProtocolError, canonical


class Journal:
    def __init__(self, path):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=FULL")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS commands (
                serial INTEGER PRIMARY KEY AUTOINCREMENT, player TEXT NOT NULL,
                request TEXT NOT NULL, digest TEXT NOT NULL, epoch TEXT NOT NULL,
                action TEXT NOT NULL, status TEXT NOT NULL, result TEXT,
                UNIQUE(player, request));
            CREATE TABLE IF NOT EXISTS checkpoints (
                id TEXT PRIMARY KEY, revision INTEGER NOT NULL, digest TEXT NOT NULL,
                metadata TEXT NOT NULL);
        """)
        self.db.row_factory = sqlite3.Row

    def close(self):
        self.db.close()

    def bind(self, session, fingerprint):
        value = canonical({"session": session, "fingerprint": fingerprint}).decode()
        old = self.db.execute("SELECT value FROM metadata WHERE key='binding'").fetchone()
        if old is not None and old["value"] != value:
            raise ProtocolError("journal belongs to a different session")
        with self.db:
            self.db.execute("INSERT OR IGNORE INTO metadata VALUES ('binding', ?)", (value,))

    def reserve_household(self, player, household, *, allow_shared=False):
        key = "lease:" + player
        old = self.db.execute("SELECT value FROM metadata WHERE key=?", (key,)).fetchone()
        if old and old["value"] != household:
            raise ProtocolError("player has a different household reservation")
        duplicate = self.db.execute("SELECT key FROM metadata WHERE key LIKE 'lease:%' AND value=? AND key!=?", (household, key)).fetchone()
        if duplicate and not allow_shared:
            raise ProtocolError("household already reserved")
        with self.db:
            self.db.execute("INSERT OR IGNORE INTO metadata VALUES (?, ?)", (key, household))

    @staticmethod
    def decode(row):
        if row is None:
            return None
        return {"serial": row["serial"], "player": row["player"], "request": row["request"],
                "epoch": row["epoch"], "action": json.loads(row["action"]), "status": row["status"],
                "result": json.loads(row["result"]) if row["result"] is not None else None}

    def accept(self, player, request, epoch, action):
        encoded = canonical(action).decode()
        digest = hashlib.sha256(encoded.encode()).hexdigest()
        old = self.db.execute("SELECT * FROM commands WHERE player=? AND request=?", (player, request)).fetchone()
        if old:
            if old["digest"] != digest or old["epoch"] != epoch:
                raise ProtocolError("request ID reused with different content or world")
            return self.decode(old)
        pending = self.db.execute("SELECT COUNT(*) FROM commands WHERE status IN ('accepted','dispatched')").fetchone()[0]
        if pending >= 128:
            raise ProtocolError("host command backlog full")
        with self.db:
            cursor = self.db.execute("INSERT INTO commands(player,request,digest,epoch,action,status) VALUES(?,?,?,?,?,'accepted')",
                                     (player, request, digest, epoch, encoded))
        return self.get(cursor.lastrowid)

    def get(self, serial):
        return self.decode(self.db.execute("SELECT * FROM commands WHERE serial=?", (serial,)).fetchone())

    def pending(self, epoch):
        return [self.decode(r) for r in self.db.execute("SELECT * FROM commands WHERE epoch=? AND status IN ('accepted','dispatched') ORDER BY serial", (epoch,))]

    def dispatch(self, serial):
        with self.db:
            self.db.execute("UPDATE commands SET status='dispatched' WHERE serial=? AND status='accepted'", (serial,))

    def finish(self, serial, epoch, status, result):
        if status not in ("completed", "failed"):
            raise ProtocolError("invalid command outcome")
        old = self.get(serial)
        if not old or old["epoch"] != epoch:
            raise ProtocolError("unknown command or stale epoch")
        if old["status"] in ("completed", "failed", "uncertain"):
            if old["status"] != status or old["result"] != result:
                raise ProtocolError("conflicting terminal result")
            return old
        if old["status"] != "dispatched":
            raise ProtocolError("outcome received before dispatch")
        with self.db:
            self.db.execute("UPDATE commands SET status=?, result=? WHERE serial=?", (status, canonical(result).decode(), serial))
        return self.get(serial)

    def new_epoch(self, epoch):
        # A reloaded game cannot prove whether commands since its last save ran.
        # Never blindly replay them in a different world and duplicate a purchase/action.
        with self.db:
            self.db.execute("UPDATE commands SET status='uncertain',result=? WHERE epoch!=? AND status IN ('accepted','dispatched')",
                            (canonical({"reason": "host world changed before outcome was recorded"}).decode(), epoch))

    def results(self, player, after=0):
        return [self.decode(r) for r in self.db.execute("SELECT * FROM commands WHERE player=? AND serial>? ORDER BY serial LIMIT 128", (player, after))]
