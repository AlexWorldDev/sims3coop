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

CONTENT_SUFFIXES = {".package", ".ebc", ".dbc", ".dll", ".exe", ".world", ".asi"}


def inventory(folders):
    # Order is intentional: both players must select the same logical roots in the same order.
    return {"format": 1, "roots": [{"path": str(Path(p).resolve()),
            "sha256": tree_hash(p, CONTENT_SUFFIXES)} for p in folders]}


def content_hash(data):
    if data.get("format") != 1 or not data.get("roots"):
        raise ValueError("Invalid content inventory")
    return hashlib.sha256(canonical([r["sha256"] for r in data["roots"]])).hexdigest()


def check_inventory(path, *, expected_roots=None):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if expected_roots is not None and len(expected_roots) != len(data["roots"]):
        raise ValueError("Разное число папок в описи. Сверьте список и порядок папок с хостом.")
    for index, item in enumerate(data["roots"]):
        logging.info("Checking content: %s", item["path"])
        if tree_hash(item["path"], CONTENT_SUFFIXES) != item["sha256"]:
            raise ValueError("Content changed; recreate inventory: " + item["path"])
        if expected_roots is not None and item["sha256"] != expected_roots[index]:
            raise ValueError(f"Отличается содержимое папки №{index + 1} или её порядок в описи. Проверьте {item['path']}")
    return content_hash(data)


def check_save(folder):
    save = Path(folder)
    if not (save / "Meta.data").is_file() or not (save / "Meta.data").stat().st_size or not any(
            p.is_file() and p.stat().st_size for p in save.glob("*.nhd")):
        raise ValueError("В выбранной папке сохранения нет полных Meta.data и .nhd")
    return save


def verify_player(args):
    invite = json.loads(Path(args.invite).read_text(encoding="utf-8"))
    expected = args.player if args.command == "check-room" else ("one" if args.command == "authority-host" else "two")
    if invite.get("player") != expected or invite.get("manifest", {}).get("protocol") != 2:
        raise ValueError("Выберите host.json для хоста или guest.json для гостя")
    if len(bytes.fromhex(invite["secret"])) != 32 or len(bytes.fromhex(invite["session"])) != 16:
        raise ValueError("Повреждено приглашение")
    save = check_save(args.save)
    if tree_hash(save) != invite["manifest"]["save_sha256"]:
        raise ValueError("Сохранение отличается от исходной копии хоста")
    if not args.game_version.startswith("1.67.") or args.game_version != invite["manifest"]["game_version"]:
        raise ValueError("Разные версии игры в настройках комнаты")
    if check_inventory(args.inventory, expected_roots=invite.get("root_hashes")) != invite["manifest"]["content_sha256"]:
        raise ValueError("Опись контента не совпадает с описью хоста")
    return invite


async def controlled_connection(connect, reader, on_save=None):
    """Run normal pause/role cleanup when the launcher closes its pipe."""
    import threading
    loop = asyncio.get_running_loop()
    task = asyncio.create_task(connect())
    active = None
    async def perform():
        try:
            await on_save()
        except Exception as exc:
            logging.error("Сохранение не завершено. %s", exc)
    def request_save():
        nonlocal active
        if active and not active.done():
            logging.warning("Сохранение уже выполняется")
        elif not task.done() and on_save:
            active = asyncio.create_task(perform())
    def wait_for_stop():
        try:
            while reader.read(1) == b"S":
                loop.call_soon_threadsafe(request_save)
        finally:
            if not loop.is_closed():
                loop.call_soon_threadsafe(task.cancel)
    threading.Thread(target=wait_for_stop, daemon=True).start()
    try:
        await task
    except asyncio.CancelledError:
        pass
    finally:
        if active:
            active.cancel()
            await asyncio.gather(active, return_exceptions=True)


def manifest_args(parser):
    parser.add_argument("--save", required=True, help="Unmodified shared baseline .sims3 folder")
    parser.add_argument("--inventory", required=True, help="Local content inventory JSON")
    parser.add_argument("--game-version", default="1.67.2.024037")


def parser():
    p = argparse.ArgumentParser(description="Sims 3 Co-op 0.2 development — native gameplay validation pending")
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
    engine_build = sub.add_parser("build-engine", help="Prepare a separate experimental queue/heartbeat/funds core override")
    engine_build.add_argument("--game-bin", required=True)
    installer = sub.add_parser("install", help="Install local experimental builds, checking script resource conflicts")
    installer.add_argument("--mods", required=True)
    kit = sub.add_parser("install-kit", help="Build and install matching packages using the offline player kit")
    kit.add_argument("--game-bin", required=True)
    kit.add_argument("--mods", required=True)
    diagnose = sub.add_parser("diagnose", help="Preview a local startup report without changing any game files")
    diagnose.add_argument("--saves", required=True)
    diagnose.add_argument("--game-bin")
    check = sub.add_parser("check-room", help="Compare invitation, save and content without opening the game")
    manifest_args(check)
    check.add_argument("--player", required=True, choices=["one", "two"])
    check.add_argument("--invite", required=True)
    probe = sub.add_parser("probe-room", help="Check authenticated connection without reserving a household")
    probe.add_argument("--invite", required=True)
    probe.add_argument("--player", required=True, choices=["one", "two"])
    probe.add_argument("--host", required=True)
    probe.add_argument("--port", type=int, default=37464)
    demo = sub.add_parser("demo", help="Exercise two synthetic households over real TCP; no game")
    demo.add_argument("--seconds", type=float, default=3)
    sub.add_parser("authority-demo", help="Test interactions/objects/time/save over v2 using a synthetic engine")
    quick_demo = sub.add_parser("quick-demo", help="Verify pairing and city transfer in two temporary profiles")
    quick_demo.add_argument("--game-bin", required=True)
    new2 = sub.add_parser("create-authority", help="Create v2 server config plus separate private host/guest invitations")
    manifest_args(new2)
    new2.add_argument("--allow-shared", action="store_true", help="Allow both players to control members of the same household")
    new2.add_argument("--out", required=True, help="New directory for server.json, host.json and guest.json")
    server2 = sub.add_parser("authority-server", help="Start a durable host-authoritative protocol v2 server")
    server2.add_argument("--config", required=True)
    server2.add_argument("--data", default="local/authority")
    server2.add_argument("--bind", default="127.0.0.1")
    server2.add_argument("--port", type=int, default=37464)
    info = sub.add_parser("native-info", help="Inspect native backend capabilities and missing hooks in a running game")
    info.add_argument("--pid", type=int, required=True)
    host2 = sub.add_parser("authority-host", help="Attach experimental native host backend (guest native presentation is unfinished)")
    manifest_args(host2)
    host2.add_argument("--pid", type=int, required=True)
    host2.add_argument("--saves", required=True)
    host2.add_argument("--invite", required=True)
    host2.add_argument("--host", default="127.0.0.1")
    host2.add_argument("--port", type=int, default=37464)
    host2.add_argument("--archives", default="local/host-archives")
    guest2 = sub.add_parser("authority-join", help="Attach experimental native guest with engine gate and presentation adapters")
    manifest_args(guest2)
    guest2.add_argument("--pid", type=int, required=True)
    guest2.add_argument("--invite", required=True)
    guest2.add_argument("--host", default="127.0.0.1")
    guest2.add_argument("--port", type=int, default=37464)
    for player in (host2, guest2, server2):
        player.add_argument("--launcher-pipe", action="store_true", help=argparse.SUPPRESS)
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
        elif args.command == "build-engine":
            from .build import build_engine_patch
            print("Prepared a separate local engine override:", build_engine_patch(args.game_bin))
        elif args.command == "install":
            from .install import install
            print("Installed packages; backups:", install(args.mods))
        elif args.command == "demo":
            from .demo import demo
            asyncio.run(demo(args.seconds))
        elif args.command == "authority-demo":
            from .authority_demo import demo
            asyncio.run(demo())
        elif args.command == "quick-demo":
            from .quick_demo import demo
            asyncio.run(demo(Path(args.game_bin)))
        elif args.command == "diagnose":
            from .recovery import report
            print(report(args.saves, args.game_bin))
        elif args.command == "install-kit":
            from .kit import install_kit
            packages, backup = install_kit(args.game_bin, args.mods)
            print("Пакеты установлены в", packages, "Резервная копия в", backup)
        elif args.command == "probe-room":
            from .client import connect
            invite = json.loads(Path(args.invite).read_text(encoding="utf-8"))
            if invite.get("player") != args.player or invite.get("manifest", {}).get("protocol") != 2:
                raise ValueError("Выберите приглашение своего игрока")
            result = asyncio.run(connect(args.host, args.port, invite, args.player, None, invite["manifest"],
                                         protocol=2, probe=True))
            print("Связь с сервером подтверждена. Общая семья", "разрешена." if result["allow_shared"] else "отключена.")
        elif args.command == "check-room":
            verify_player(args)
            print("Роль, приглашение, сохранение и опись совпадают. Сетевое соединение не проверялось.")
        elif args.command == "create-authority":
            from .session_v2 import create_session
            manifest = make_manifest(check_save(args.save), args.game_version, check_inventory(args.inventory))
            roots = json.loads(Path(args.inventory).read_text(encoding="utf-8"))["roots"]
            create_session(manifest, args.out, allow_shared=args.allow_shared, root_hashes=[r["sha256"] for r in roots])
            print("Created server.json and host.json for the host, guest.json for the other player.")
            print("Never share server.json or host.json with the guest.")
        elif args.command == "authority-server":
            from .authoritative_net import AuthoritativeServer
            config = json.loads(Path(args.config).read_text(encoding="utf-8"))
            if config.get("protocol") != 2 or set(config.get("keys", {})) != {"one", "two"}:
                raise ValueError("Protocol v2 server configuration required")
            async def serve():
                await AuthoritativeServer(config, args.data).run(args.bind, args.port)
            asyncio.run(controlled_connection(serve, sys.stdin.buffer.raw) if args.launcher_pipe else serve())
        elif args.command in ("native-info", "authority-host", "authority-join"):
            from .native import NativeHost, NativeRPC
            from .windows import GameMemory
            if args.command != "native-info":
                invite = verify_player(args)
            memory = GameMemory(args.pid)
            try:
                memory.locate()
                if args.command == "native-info":
                    print(asyncio.run(NativeRPC(memory).call("info")))
                else:
                    memory.report_space("до подготовки буферов")
                    asyncio.run(NativeRPC(memory).prepare_frames())
                    memory.report_space("после подготовки буферов")
                    from .authoritative_client import AuthoritativeClient, run_host, run_native_guest
                    client = None
                    async def save_or_copy():
                        if client is None or not client.latest or client.latest.get("players") != 2:
                            raise ValueError("Дождитесь подключения обоих игроков")
                        if args.command == "authority-join":
                            path = await client.recover_copy(Path("local/recovered") / invite["session"])
                            print("Проверенная копия сохранения в", path.resolve(), flush=True)
                        else:
                            import secrets
                            from .authoritative_client import gameplay_ready
                            if not gameplay_ready(client.latest):
                                raise ValueError("Дождитесь окончания синхронизации")
                            checkpoint = await client.checkpoint(secrets.token_hex(8), timeout=620)
                            print("Общее сохранение готово", "Coop_" + checkpoint["id"] + ".sims3", flush=True)
                    async def host():
                        nonlocal client
                        if args.command == "authority-join":
                            from .presentation import NativeGuest
                            mirror = NativeGuest(memory)
                            await mirror.rpc.call("guest_pause")
                            client = await AuthoritativeClient.open(args.host, args.port, invite, mirror.rpc.household)
                            try:
                                await run_native_guest(client, mirror)
                            finally:
                                await client.close()
                            return
                        engine = NativeHost(memory, args.saves)
                        print("Native backend:", await engine.initialize(), flush=True)
                        try:
                            client = await AuthoritativeClient.open(args.host, args.port, invite, engine.rpc.household)
                            try:
                                await run_host(client, engine, args.archives)
                            finally:
                                await client.close()
                        finally:
                            try:
                                await engine.rpc.call("role", ["off"], timeout=3)
                            except (OSError, ValueError, TimeoutError):
                                logging.warning("Host bridge unavailable. Reload the save before playing offline.")
                    asyncio.run(controlled_connection(host, sys.stdin.buffer.raw, save_or_copy) if args.launcher_pipe else host())
            finally:
                memory.close()
        return 0
    except KeyboardInterrupt:
        print("Stopped.")
        return 0
    except (OSError, ValueError, KeyError, EOFError, TimeoutError, subprocess.CalledProcessError) as exc:
        print("ERROR:", exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
