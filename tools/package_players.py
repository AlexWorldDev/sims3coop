"""Build a local two-player kit. No original or patched game assembly is shipped."""
import json
from pathlib import Path
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from sims3coop.kit import ENGINE, PATCHER, SCRIPT, digest
from third_party.sims3_mcp.dbpf import Package, TYPE_S3SA, fnv64


def package():
    output = ROOT / "release/Sims3Coop-0.5-players.zip"
    output.parent.mkdir(exist_ok=True)
    files = {name: ROOT / "tools/EnginePatcher/bin/Release/net6.0" / name for name in PATCHER}
    files[SCRIPT] = ROOT / "dist" / SCRIPT
    scripts = Package(str(files[SCRIPT])).find(TYPE_S3SA)
    if len(scripts) != 1 or scripts[0].instance != fnv64("Sims3Coop"):
        raise ValueError("Unexpected script assembly in player package")
    hashes = {name: digest(path) for name, path in files.items()}
    hashes[ENGINE] = digest(ROOT / "dist" / ENGINE)
    paths = [ROOT / name for name in ("Start-Coop.cmd", "Test-Network.cmd", "README.md", "LICENSE",
                                      "mod/Resource.cfg", "docs/first-session.md")]
    for folder in ("sims3coop", "third_party"):
        paths.extend(p for p in (ROOT / folder).rglob("*") if p.is_file() and
                     (p.suffix in (".py", ".md") or p.name.startswith("LICENSE")))
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(paths):
            archive.write(path, "Sims3Coop/" + path.relative_to(ROOT).as_posix())
        for name, path in files.items():
            archive.write(path, "Sims3Coop/kit/" + name)
        archive.writestr("Sims3Coop/kit/hashes.json", json.dumps(hashes, indent=2))
    with zipfile.ZipFile(output) as archive:
        if archive.testzip() is not None:
            raise ValueError("Player kit failed integrity check")
    print(output, digest(output))


if __name__ == "__main__":
    package()
