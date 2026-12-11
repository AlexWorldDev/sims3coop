import argparse
import asyncio
import hashlib
import json
import logging
from pathlib import Path
import subprocess
import sys

from . import VERSION
from .protocol import canonical
from .session import create_invitation, load_invitation, make_manifest, tree_hash

CONTENT_SUFFIXES = {".package", ".ebc", ".dbc", ".dll", ".exe", ".world"}


def inventory(folders):
    # Order is intentional: both players must select the same logical roots in the same order.
    return {"format": 1, "roots": [{"path": str(Path(p).resolve()),
            "sha256": tree_hash(p, CONTENT_SUFFIXES)} for p in folders]}


def content_hash(data):
    if data.get("format") != 1 or not data.get("roots"):
        raise ValueError("Invalid content inventory")
    return hashlib.sha256(canonical([r["sha256"] for r in data["roots"]])).hexdigest()


def check_inventory(path):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    for item in data["roots"]:
        logging.info("Checking content: %s", item["path"])
        if tree_hash(item["path"], CONTENT_SUFFIXES) != item["sha256"]:
            raise ValueError("Content changed; recreate inventory: " + item["path"])
    return content_hash(data)


def manifest_args(parser):
    parser.add_argument("--save", required=True, help="Unmodified shared baseline .sims3 folder")
    parser.add_argument("--inventory", required=True, help="Local content inventory JSON")
    parser.add_argument("--game-version", default="1.67.2.024037")


def parser():
    p = argparse.ArgumentParser(description="Sims 3 Co-op 0.1 — experimental position/funds prototype")
    p.add_argument("--version", action="version", version=VERSION)
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("launcher", help="Open the Windows launcher")
    inv = sub.add_parser("inventory", help="Hash matching game + DLC, Store, Mods content")
    inv.add_argument("--folder", action="append", required=True)
    inv.add_argument("--out", required=True)
    new = sub.add_parser("create", help="Create a private invitation (contains a session key)")
    manifest_args(new)
    new.add_argument("--out", required=True)
    server = sub.add_parser("server", help="Start a two-household relay")
    server.add_argument("--invite", required=True)
    server.add_argument("--bind", default="127.0.0.1")
    server.add_argument("--port", type=int, default=37463)
    join = sub.add_parser("join", help="Connect a running game to the relay")
    manifest_args(join)
    join.add_argument("--invite", required=True)
    join.add_argument("--host", default="127.0.0.1")
    join.add_argument("--port", type=int, default=37463)
    join.add_argument("--player", choices=("one", "two"), required=True)
    join.add_argument("--pid", type=int, required=True, help="Your TS3W.exe process ID")
    build = sub.add_parser("build", help="Build a .package against your installed game")
    build.add_argument("--game-bin", required=True)
    demo = sub.add_parser("demo", help="Exercise two synthetic households over real TCP; no game")
    demo.add_argument("--seconds", type=float, default=3)
    return p


def main(argv=None):
    args = parser().parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s", stream=sys.stdout)
    try:
        if args.command == "launcher":
            from .launcher import launch
            launch()
        elif args.command == "inventory":
            print("Hashing content. Large game/DLC/Store collections may take several minutes.", flush=True)
            data = inventory(args.folder)
            out = Path(args.out)
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(json.dumps(data, indent=2), encoding="utf-8")
            print("Content fingerprint:", content_hash(data))
        elif args.command == "create":
            manifest = make_manifest(args.save, args.game_version, check_inventory(args.inventory))
            create_invitation(manifest, args.out)
            print("Created invitation:", args.out)
            print("Share privately with the other player together with an identical copy of the baseline save.")
        elif args.command == "server":
            from .server import Server
            asyncio.run(Server(load_invitation(args.invite)).run(args.bind, args.port))
        elif args.command == "join":
            from .client import run_game
            from .windows import GameMemory
            invite = load_invitation(args.invite)
            print("Verifying save and installed content...", flush=True)
            manifest = make_manifest(args.save, args.game_version, check_inventory(args.inventory))
            if manifest != invite["manifest"]:
                raise ValueError("Save, version or DLC/Store/Mods content differs from the invitation")
            memory = GameMemory(args.pid)
            try:
                print("Looking for the loaded game mod...", flush=True)
                memory.locate()
                asyncio.run(run_game(args.host, args.port, invite, args.player, manifest, memory))
            finally:
                memory.close()
        elif args.command == "build":
            from .build import build
            print("Built:", build(args.game_bin))
        elif args.command == "demo":
            from .demo import demo
            asyncio.run(demo(args.seconds))
        return 0
    except KeyboardInterrupt:
        print("Stopped.")
        return 0
    except (OSError, ValueError, KeyError, TimeoutError, subprocess.CalledProcessError) as exc:
        print("ERROR:", exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
