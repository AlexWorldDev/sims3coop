"""Separate host and guest keys. Never give the guest the host/server credential."""
import json
from pathlib import Path
import secrets


def create_session(manifest, directory, *, allow_shared=False, root_hashes=None):
    directory = Path(directory)
    if directory.exists():
        raise FileExistsError("session directory already exists")
    directory.mkdir(parents=True, exist_ok=False)
    manifest = {**manifest, "protocol": 2}
    session = secrets.token_hex(16)
    keys = {p: secrets.token_hex(32) for p in ("one", "two")}
    server = {"protocol": 2, "session": session, "manifest": manifest, "keys": keys,
              "allow_shared": allow_shared is True}
    host = {"session": session, "manifest": manifest, "player": "one", "secret": keys["one"]}
    guest = {"session": session, "manifest": manifest, "player": "two", "secret": keys["two"]}
    if root_hashes is not None:
        host["root_hashes"] = guest["root_hashes"] = list(root_hashes)
    for name, value in (("server.json", server), ("host.json", host), ("guest.json", guest)):
        with (directory / name).open("x", encoding="utf-8") as stream:
            json.dump(value, stream, indent=2)
    return server, host, guest
