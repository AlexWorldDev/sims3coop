"""Extract local references, compile against the actual game runtime, package the mod."""
import os
from pathlib import Path
import subprocess

from third_party.sims3_mcp.dbpf import Package, PackageWriter, TYPE_S3SA, TYPE_XML, fnv64, s3sa_decode, s3sa_encode

ROOT = Path(__file__).resolve().parent.parent


def build(game_bin):
    game_bin = Path(game_bin).resolve()
    version_path = game_bin / "skuversion.txt"
    version = version_path.read_text(encoding="utf-8-sig", errors="replace")
    if not any(line.strip().lower().startswith("gameversion") and "1.67." in line for line in version.splitlines()):
        raise ValueError("Expected Windows Sims 3 version 1.67 in Game/Bin/skuversion.txt")
    compiler = Path(os.environ.get("WINDIR", "C:/Windows")) / "Microsoft.NET/Framework/v2.0.50727/csc.exe"
    if not compiler.is_file():
        raise ValueError("The legacy .NET 2.0 compiler is missing; enable Windows .NET Framework 3.5")
    refs = ROOT / "refs"
    refs.mkdir(exist_ok=True)
    extracted = []
    # Local-only copyrighted references are never placed in dist/ or version control.
    for package_name in ("simcore", "scripts", "gameplay"):
        package = Package(str(game_bin / (package_name + ".package")))
        entries = package.find(TYPE_S3SA)
        if not entries:
            raise ValueError(f"No script assemblies in {package_name}.package")
        for i, entry in enumerate(entries):
            data = s3sa_decode(package.read(entry))
            if not data.startswith(b"MZ"):
                raise ValueError(f"Invalid assembly in {package_name} at {i}")
            output = refs / f"{package_name}_{i:02}.dll"
            output.write_bytes(data)
            extracted.append(output)
    output_dir = ROOT / "build"
    output_dir.mkdir(exist_ok=True)
    output_dll = output_dir / "Sims3Coop.dll"
    command = [str(compiler), "/nologo", "/noconfig", "/nostdlib+", "/target:library",
               "/platform:x86", "/optimize+", f"/out:{output_dll}"]
    command += [f"/reference:{p}" for p in extracted]
    command += [str(p) for p in sorted((ROOT / "mod").glob("*.cs"))]
    subprocess.run(command, check=True)
    tuning = b'<?xml version="1.0" encoding="utf-8"?><base><Current_Tuning><kInstantiator value="True" /></Current_Tuning></base>'
    writer = PackageWriter()
    writer.add(TYPE_S3SA, 0, fnv64("Sims3Coop"), s3sa_encode(output_dll.read_bytes()))
    writer.add(TYPE_XML, 0, fnv64("Sims3Coop.Bootstrap"), tuning)
    dist = ROOT / "dist"
    dist.mkdir(exist_ok=True)
    target = dist / "Sims3Coop.experimental.package"
    writer.save(str(target))
    # Verify an independently re-read package contains the assembly actually built.
    packaged = Package(str(target))
    decoded = s3sa_decode(packaged.read(packaged.find(TYPE_S3SA)[0]))
    if decoded[:output_dll.stat().st_size] != output_dll.read_bytes():
        raise ValueError("Packaged assembly verification failed")
    return target
