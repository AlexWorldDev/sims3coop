"""Build a Windows x64 one-file EXE with the kit, Tcl/Tk, Python and private .NET."""
import argparse
import importlib.metadata
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from sims3coop.kit import ENGINE, PATCHER, SCRIPT, digest
from third_party.sims3_mcp.dbpf import Package, TYPE_S3SA, fnv64


def pack_runtime(home, version, target):
    folders = [home / "host/fxr" / version, home / "shared/Microsoft.NETCore.App" / version]
    if not (folders[0] / "hostfxr.dll").is_file() or not (folders[1] / "coreclr.dll").is_file():
        raise ValueError(f"Missing x64 .NET runtime {version} in {home}")
    files = [home / name for name in ("dotnet.exe", "LICENSE.txt", "ThirdPartyNotices.txt")]
    for folder in folders:
        files.extend(p for p in folder.rglob("*") if p.is_file())
    with zipfile.ZipFile(target, "x", zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        for path in sorted(files):
            archive.write(path, path.relative_to(home).as_posix())


def build():
    parser = argparse.ArgumentParser()
    variant = parser.add_mutually_exclusive_group()
    variant.add_argument("--recovery", action="store_true", help="Leave the original launcher in place")
    variant.add_argument("--startup", action="store_true", help="Separate startup compatibility test build")
    variant.add_argument("--sync", action="store_true", help="Separate catalog synchronization test build")
    variant.add_argument("--easy", action="store_true", help="Separate one-click installer and room launcher")
    variant.add_argument("--pause", action="store_true", help="Quick start with automatic pause for shared cities")
    variant.add_argument("--city", action="store_true", help="Quick start with selectable city source")
    variant.add_argument("--match", action="store_true", help="Quick start with interactive file comparison")
    variant.add_argument("--guard", action="store_true", help="Check save structure and isolate guest checkpoints")
    variant.add_argument("--join", action="store_true", help="Inventory matching and mailbox recovery")
    variant.add_argument("--rpc", action="store_true", help="Extended world sync and stalled mailbox diagnostics")
    variant.add_argument("--blocks", action="store_true")
    variant.add_argument("--pages", action="store_true", help="Paged sync for fragmented game memory")
    parser.add_argument("--runtime", default="9.0.17")
    parser.add_argument("--dotnet-home", type=Path, default=Path(os.environ["ProgramFiles"]) / "dotnet")
    args = parser.parse_args()
    if sys.platform != "win32" or sys.maxsize < 2**32:
        raise ValueError("Build with Windows x64 Python")
    out = ROOT / "release"
    out.mkdir(exist_ok=True)
    work = ROOT / "build/portable"
    work.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=work) as temporary:
        stage = Path(temporary)
        kit = stage / "kit"
        kit.mkdir()
        script = ROOT / "dist" / SCRIPT
        scripts = Package(str(script)).find(TYPE_S3SA)
        if len(scripts) != 1 or scripts[0].instance != fnv64("Sims3Coop"):
            raise ValueError("Unexpected script assembly")
        shutil.copyfile(script, kit / SCRIPT)
        for name in PATCHER:
            shutil.copyfile(ROOT / "tools/EnginePatcher/bin/Release/net6.0" / name, kit / name)
        pack_runtime(args.dotnet_home, args.runtime, kit / "runtime.zip")
        hashes = {p.name: digest(p) for p in kit.iterdir()}
        hashes[ENGINE] = digest(ROOT / "dist" / ENGINE)
        (kit / "hashes.json").write_text(json.dumps(hashes, indent=2), encoding="utf-8")
        licenses = stage / "licenses"
        licenses.mkdir()
        for package in ("spake2", "cryptography", "cffi", "pycparser"):
            distribution = importlib.metadata.distribution(package)
            for entry in distribution.files:
                if entry.name.startswith("LICENSE") and ".dist-info" in str(entry) and entry.locate().is_file():
                    shutil.copyfile(entry.locate(), licenses / (package + "-" + entry.name + ".txt"))
        py = Path(sys.base_prefix)
        pyi = importlib.metadata.distribution("pyinstaller")
        copying = next(p.locate() for p in pyi.files if p.name == "COPYING.txt" and ".dist-info" in str(p))
        for name, src in {
            "Sims3Coop": ROOT / "LICENSE", "Python": py / "LICENSE.txt",
            "Tk": py / "tcl/tk8.6/license.terms", "PyInstaller": copying,
            "Mono.Cecil": ROOT / "third_party/mono_cecil/LICENSE.txt",
            "Sims3MCP": ROOT / "third_party/sims3_mcp/LICENSE",
            "Sims3Online": ROOT / "third_party/sims3online/LICENSE",
            "dotnet": args.dotnet_home / "LICENSE.txt",
            "dotnet-third-parties": args.dotnet_home / "ThirdPartyNotices.txt",
        }.items():
            shutil.copyfile(src, licenses / (name + ".txt"))
        subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--onefile", "--windowed",
                        "--noupx", "--name", "Sims3Coop", "--paths", str(ROOT),
                        "--distpath", str(stage), "--specpath", str(stage), "--workpath", str(work),
                        "--add-data", f"{kit};kit", "--add-data", f"{licenses};licenses",
                        "--add-data", f"{ROOT / 'mod/Resource.cfg'};mod",
                        "--add-data", f"{ROOT / 'docs/first-session.md'};docs",
                        str(ROOT / "tools/portable.py")], check=True, cwd=ROOT)
        exe = stage / "Sims3Coop.exe"
        target = out / ("Sims3Coop-Blocks.exe" if args.blocks else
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
                        "Sims3Coop-Recovery.exe" if args.recovery else exe.name)
        exe.replace(target)
        print(target, target.stat().st_size, digest(target))


if __name__ == "__main__":
    build()
