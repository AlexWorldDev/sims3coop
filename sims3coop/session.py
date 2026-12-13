"""Shared save fingerprints and local, private invitations."""
import hashlib
import json
import secrets
from pathlib import Path

from .protocol import canonical


def tree_hash(folder, suffixes=None, *, progress=None):
    folder = Path(folder).resolve()
    if not folder.is_dir():
        raise ValueError(f"Folder not found: {folder}")
    digest, count = hashlib.sha256(), 0
    for path in sorted(folder.rglob("*"), key=lambda p: p.relative_to(folder).as_posix().lower()):
        if path.is_symlink():
            raise ValueError(f"Symbolic links are not supported: {path}")
        if not path.is_file() or (suffixes and path.suffix.lower() not in suffixes):
            continue
        count += 1
        name = path.relative_to(folder).as_posix()
        digest.update(name.lower().encode("utf-8") + b"\0")
        if progress:
            before = path.stat()
            progress(name, before.st_size, None)
        with path.open("rb") as stream:
            file_hash = hashlib.file_digest(stream, "sha256").digest()
        digest.update(file_hash)
        if progress:
            after = path.stat()
            if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
                raise ValueError("Файл изменился во время проверки: " + name)
            progress(name, after.st_size, file_hash.hex())
    if not count:
        raise ValueError(f"No matching files: {folder}")
    return digest.hexdigest()


def make_manifest(save, game_version, content_hash):
    if not game_version.startswith("1.67."):
        raise ValueError("This prototype targets Windows 1.67 only")
    if len(content_hash) != 64 or any(c not in "0123456789abcdef" for c in content_hash):
        raise ValueError("Expected the SHA-256 of your matching DLC/Store/Mods content inventory")
    return {"protocol": 1, "game_version": game_version,
            "save_sha256": tree_hash(save), "content_sha256": content_hash}


def fingerprint(manifest):
    return hashlib.sha256(canonical(manifest)).hexdigest()


def create_invitation(manifest, path):
    data = {"session": secrets.token_hex(16), "secret": secrets.token_hex(32),
            "manifest": manifest}
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    # Never silently replace the key of a running session.
    with path.open("x", encoding="utf-8") as stream:
        json.dump(data, stream, indent=2)
    return data


def load_invitation(path):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("manifest"), dict):
        raise ValueError("Invalid invitation")
    if len(bytes.fromhex(data["secret"])) != 32 or len(bytes.fromhex(data["session"])) != 16:
        raise ValueError("Invalid invitation key")
    if data["manifest"].get("protocol") != 1:
        raise ValueError("Unsupported invitation version")
    return data
