"""Exercise the shipped binary in an isolated profile using local build fixtures."""
from contextlib import closing
import argparse
import os
from pathlib import Path
import queue
import shutil
import socket
import sqlite3
import struct
import subprocess
import sys
import tempfile
import threading

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from third_party.sims3_mcp.dbpf import Package, TYPE_S3SA, s3sa_encode, PackageWriter
from sims3coop.kit import ENGINE, SCRIPT, digest


def fixture(game):
    game.mkdir(parents=True)
    (game / "skuversion.txt").write_text("GameVersion = 1.67.2.024037")
    source = Package(str(ROOT / "dist" / ENGINE))
    entry = source.find(TYPE_S3SA)[0]
    data = source.read(entry)
    header = data[:5 + struct.unpack_from("<i", data, 1)[0] * 2] if data[0] > 1 else data[:1]
    for base in ("scripts", "simcore", "gameplay"):
        writer = PackageWriter()
        for idx, path in enumerate(sorted((ROOT / "refs").glob(base + "_*.dll"))):
            value = s3sa_encode(path.read_bytes())
            if path.name == "gameplay_02.dll":
                writer.add(TYPE_S3SA, entry.group, entry.instance, header + value[1:])
            else:
                writer.add(TYPE_S3SA, 0, 100 + idx, value)
        writer.save(str(game / (base + ".package")))


def verify(root, name="Sims3Coop.exe"):
    app = root / "Чистая папка"
    app.mkdir()
    exe = app / name
    shutil.copyfile(ROOT / "release" / exe.name, exe)
    profile = root / "Новое имя"
    temp = profile / "Temp"
    temp.mkdir(parents=True)
    env = {**os.environ, "PATH": str(Path(os.environ["SystemRoot"]) / "System32"),
           "TEMP": str(temp), "TMP": str(temp), "USERPROFILE": str(profile),
           "LOCALAPPDATA": str(profile), "APPDATA": str(profile),
           "DOTNET_ROOT": str(root / "nodotnet"), "DOTNET_MULTILEVEL_LOOKUP": "0",
           "PYTHONPATH": "", "PYTHONHOME": ""}
    for name in ("dotnet", "python"):
        assert not shutil.which(name, path=env["PATH"])
    options = dict(cwd=app, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                   encoding="utf-8", errors="replace", env=env, creationflags=subprocess.CREATE_NO_WINDOW)

    def run(*args):
        prefix = [] if args[0] == "--self-test" else ["--worker"]
        result = subprocess.run([exe, *prefix, *args], stdin=subprocess.DEVNULL, timeout=90, **options)
        if result.returncode:
            raise RuntimeError(f"{args[0]} failed ({result.returncode}): {result.stdout}")
        print(args[0], "OK", flush=True)
        return result.stdout

    demo = run("--self-test")
    assert "PASS:" in demo
    game = root / "offline-sample/Game/Bin"
    fixture(game)
    variant = "Sims3Coop-Guard.exe" if exe.name in ("Sims3Coop-Join.exe", "Sims3Coop-RPC.exe", "Sims3Coop-Pages.exe", "Sims3Coop-Blocks.exe") else exe.name
    if variant in ("Sims3Coop-Easy.exe", "Sims3Coop-Pause.exe", "Sims3Coop-City.exe",
                    "Sims3Coop-Match.exe", "Sims3Coop-Guard.exe"):
        quick = run("quick-demo", "--game-bin", game)
        assert "QUICK:ok" in quick
        if variant in ("Sims3Coop-City.exe", "Sims3Coop-Match.exe", "Sims3Coop-Guard.exe"):
            assert "GUEST-CITY:ok" in quick
        if variant in ("Sims3Coop-Match.exe", "Sims3Coop-Guard.exe"):
            assert "MATCH:ok" in quick and "SCRIPT-ONLY:ok" in quick
        if variant == "Sims3Coop-Guard.exe":
            assert "GUARD:ok" in quick
    mods = root / "dummy-profile/Mods"
    log = run("install-kit", "--game-bin", game, "--mods", mods)
    assert "Пакеты установлены" in log
    for name in (SCRIPT, ENGINE):
        assert digest(mods / "Packages" / name) == digest(ROOT / "dist" / name)
    (mods.parent / "Options.ini").write_bytes(b"fullscreen = 1\r\nresolution = 1366 768 60\r\n")
    (mods.parent / "xcpt-PRIVATE.txt").write_bytes(
        b'User name: PRIVATE\r\naddress: 0xabcdef "C:\\PRIVATE\\TS3W.exe":0x1234\r\n')
    preview = run("diagnose", "--saves", mods.parent / "Saves", "--game-bin", game)
    assert preview.count("совпадает с EXE") == 2 and "1.67.2.024037" in preview
    assert "TS3W.exe" in preview and "PRIVATE" not in preview and "1366 768" in preview
    local = profile / "Sims3Coop/local"
    assert any((local / "install-backups").iterdir())
    inventory = local / "content.json"
    run("inventory", "--folder", game, "--folder", mods, "--out", inventory)
    save = root / "Город.sims3"
    save.mkdir()
    (save / "Meta.data").write_bytes(b"fixture")
    (save / "town.nhd").write_bytes(b"mock")
    inputs = ["--inventory", inventory, "--save", save]
    room = local / "room"
    run("create-authority", *inputs, "--allow-shared", "--out", room)
    roles = [("one", room / "host.json"), ("two", room / "guest.json")]
    for role, invitation in roles:
        run("check-room", *inputs, "--player", role, "--invite", invitation)

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = str(sock.getsockname()[1])
    data = room / "authority"
    server = subprocess.Popen([exe, "--worker", "authority-server", "--launcher-pipe",
                               "--config", room / "server.json", "--data", data,
                               "--bind", "127.0.0.1", "--port", port], stdin=subprocess.PIPE, **options)
    lines = queue.Queue()
    def read_log():
        for line in server.stdout:
            lines.put(line)
        lines.put("")
    thread = threading.Thread(target=read_log, daemon=True)
    thread.start()
    try:
        line = lines.get(timeout=30)
        if "listening on" not in line:
            raise RuntimeError("Server startup failed: " + line)
        for role, invitation in roles:
            log = run("probe-room", "--player", role, "--host", "127.0.0.1",
                      "--port", port, "--invite", invitation)
            assert "разрешена" in log
    finally:
        server.stdin.close()
        code = server.wait(timeout=20)
        thread.join(timeout=5)
        server.stdout.close()
        if code:
            raise RuntimeError(f"Server exit code {code}")
    with closing(sqlite3.connect(data / "commands.sqlite3")) as db:
        assert db.execute("SELECT COUNT(*) FROM metadata WHERE key LIKE 'lease:%'").fetchone()[0] == 0
    assert list(app.iterdir()) == [exe]
    print("PASS: isolated EXE, package hashes, invitations, both probes and server shutdown", digest(exe))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    variant = parser.add_mutually_exclusive_group()
    variant.add_argument("--recovery", action="store_true")
    variant.add_argument("--startup", action="store_true")
    variant.add_argument("--sync", action="store_true")
    variant.add_argument("--easy", action="store_true")
    variant.add_argument("--pause", action="store_true")
    variant.add_argument("--city", action="store_true")
    variant.add_argument("--match", action="store_true")
    variant.add_argument("--guard", action="store_true")
    variant.add_argument("--join", action="store_true")
    variant.add_argument("--rpc", action="store_true")
    variant.add_argument("--blocks", action="store_true")
    variant.add_argument("--pages", action="store_true")
    args = parser.parse_args()
    if not __debug__ or sys.platform != "win32":
        raise RuntimeError("Use Windows Python without -O")
    (ROOT / "local").mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=ROOT / "local") as tmp:
        verify(Path(tmp), "Sims3Coop-Blocks.exe" if args.blocks else
                        "Sims3Coop-Pages.exe" if args.pages else
               "Sims3Coop-RPC.exe" if args.rpc else
               "Sims3Coop-Join.exe" if args.join else
               "Sims3Coop-Guard.exe" if args.guard else
               "Sims3Coop-Match.exe" if args.match else
               "Sims3Coop-City.exe" if args.city else
               "Sims3Coop-Pause.exe" if args.pause else
               "Sims3Coop-Easy.exe" if args.easy else
               "Sims3Coop-Sync.exe" if args.sync else
               "Sims3Coop-Startup.exe" if args.startup else
               "Sims3Coop-Recovery.exe" if args.recovery else "Sims3Coop.exe")
