"""Extract local references, compile against the actual game runtime, package the mod."""
import os
from pathlib import Path
import subprocess

from third_party.sims3_mcp.dbpf import Package, PackageWriter, TYPE_S3SA, TYPE_XML, fnv64, s3sa_decode, s3sa_encode

ROOT = Path(__file__).resolve().parent.parent


def extract_references(game_bin, refs):
    game_bin = Path(game_bin).resolve()
    version_path = game_bin / "skuversion.txt"
    version = version_path.read_text(encoding="utf-8-sig", errors="replace")
    if not any(line.strip().lower().startswith("gameversion") and "1.67." in line for line in version.splitlines()):
        raise ValueError("Expected Windows Sims 3 version 1.67 in Game/Bin/skuversion.txt")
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
    return extracted


def build(game_bin):
    compiler = Path(os.environ.get("WINDIR", "C:/Windows")) / "Microsoft.NET/Framework/v2.0.50727/csc.exe"
    if not compiler.is_file():
        raise ValueError("The legacy .NET 2.0 compiler is missing; enable Windows .NET Framework 3.5")
    extracted = extract_references(game_bin, ROOT / "refs")
    output_dir = ROOT / "build"
    output_dir.mkdir(exist_ok=True)
    output_dll = output_dir / "Sims3Coop.dll"
    patcher_project = ROOT / "tools/EnginePatcher/EnginePatcher.csproj"
    subprocess.run(["dotnet", "build", str(patcher_project), "-c", "Release", "--nologo"], check=True)
    patcher = ROOT / "tools/EnginePatcher/bin/Release/net6.0/EnginePatcher.dll"
    generated = output_dir / "generated"
    generated.mkdir(exist_ok=True)
    for interface, wrapper in (("Sims3.SimIFace.ISacsProxy", "SacsProxy"), ("Sims3.SimIFace.IAnimation", "AnimationProxy")):
        for reference in extracted:
            result = subprocess.run(["dotnet", str(patcher), "proxy", str(reference), interface, wrapper,
                                     str(generated / (wrapper + ".cs"))], capture_output=True, text=True)
            if result.returncode == 0:
                break
        else:
            raise ValueError("Cannot generate presentation adapter for " + interface)
    command = [str(compiler), "/nologo", "/noconfig", "/nostdlib+", "/target:library",
               "/platform:x86", "/optimize+", f"/out:{output_dll}"]
    command += [f"/reference:{p}" for p in extracted]
    command += [str(p) for p in sorted((ROOT / "mod").glob("*.cs"))]
    command += [str(p) for p in sorted(generated.glob("*.cs"))]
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


def build_engine_patch(game_bin):
    """Prepare a separate core override package. Never edits the installed game."""
    # First build/extract/validate the script mod using the same game libraries.
    build(game_bin)
    patcher = ROOT / "tools/EnginePatcher/bin/Release/net6.0/EnginePatcher.dll"
    import uuid
    directory = ROOT / "build" / ("engine-patch-" + uuid.uuid4().hex)
    directory.mkdir()
    return make_override(game_bin, patcher, ROOT / "refs", directory, ROOT / "dist")


def make_override(game_bin, patcher, refs, directory, dist, *, dotnet="dotnet"):
    package = Package(str(Path(game_bin) / "gameplay.package"))
    env = os.environ.copy()
    if Path(dotnet).is_absolute():
        home = str(Path(dotnet).parent)
        env.update(DOTNET_ROOT=home, DOTNET_ROOT_X64=home, DOTNET_MULTILEVEL_LOOKUP="0",
                   DOTNET_CLI_HOME=str(directory), DOTNET_CLI_TELEMETRY_OPTOUT="1")
    for i, entry in enumerate(package.find(TYPE_S3SA)):
        original = refs / f"gameplay_{i:02}.dll"
        output = directory / f"gameplay_{i:02}.patched.dll"
        if output.exists():
            raise FileExistsError("Previous engine patch exists; select a clean build directory")
        result = subprocess.run([str(dotnet), "--roll-forward", "Major", str(patcher), "patch", str(original), str(output)],
                                cwd=directory, env=env, capture_output=True, text=True, errors="replace",
                                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
        if result.returncode != 0:
            continue
        writer = PackageWriter()
        wrapped = s3sa_encode(output.read_bytes())
        original_resource = package.read(entry)
        if original_resource[0] > 1:
            import struct
            count = struct.unpack_from("<i", original_resource, 1)[0]
            if not 0 <= count <= 1024:
                raise ValueError("Invalid original S3SA game version")
            wrapped = original_resource[:5 + count * 2] + wrapped[1:]
        writer.add(TYPE_S3SA, entry.group, entry.instance, wrapped)
        target = dist / "Sims3Coop.engine-gates.experimental.package"
        writer.save(str(target))
        return target
    raise ValueError("Installed gameplay assemblies do not match mandatory queue/heartbeat/funds signatures")
