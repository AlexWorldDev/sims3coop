"""Package only authored source and the attributed MIT dependency; never game files."""
from pathlib import Path
import zipfile

ROOT = Path(__file__).resolve().parents[1]
FILES = ["README.md", "LICENSE", "pyproject.toml", "global.json", ".gitignore", ".gitattributes", "Start-Coop.cmd", "Test-Network.cmd"]
FOLDERS = ["sims3coop", "mod", "tests", "third_party", "tools", "docs", ".github"]


def main():
    target = ROOT / "release/Sims3Coop-0.3-source.zip"
    target.parent.mkdir(exist_ok=True)
    paths = [ROOT / name for name in FILES]
    for folder in FOLDERS:
        paths.extend(p for p in (ROOT / folder).rglob("*") if p.is_file()
                     and not {"__pycache__", "bin", "obj"}.intersection(p.parts) and p.suffix != ".pyc")
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(paths):
            archive.write(path, "Sims3Coop/" + path.relative_to(ROOT).as_posix())
    with zipfile.ZipFile(target) as archive:
        if archive.testzip() is not None:
            raise RuntimeError("Archive integrity check failed")
        if any(name.endswith((".dll", ".exe", ".package")) for name in archive.namelist()):
            raise RuntimeError("Unexpected binary or game resource in source release")
    print(target)
    print(f"{len(paths)} files; {target.stat().st_size} bytes; source only, no game binaries")


if __name__ == "__main__":
    main()
