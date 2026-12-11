"""Verified immutable Sims save archives. No live save folder is ever overwritten."""
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import stat
import tempfile
import zipfile

from .protocol import ProtocolError, canonical
from .world import REQUEST

MAX_ARCHIVE = 2 * 1024**3
MAX_FILES = 32768
MANIFEST = "__sims3coop_checkpoint__.json"
RESERVED = {"CON", "PRN", "AUX", "NUL", *("COM" + str(i) for i in range(1, 10)), *("LPT" + str(i) for i in range(1, 10))}


def safe_name(name):
    if not isinstance(name, str) or not name or "\\" in name or ":" in name or any(ord(c) < 32 for c in name):
        raise ProtocolError("unsafe save filename")
    path = PurePosixPath(name)
    if path.is_absolute() or any(p in ("", ".", "..") or p.endswith((".", " ")) or p.split(".")[0].upper() in RESERVED for p in name.split("/")):
        raise ProtocolError("unsafe save path")
    return path


def digest_file(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def make_archive(source, target, metadata):
    source, target = Path(source).resolve(), Path(target).resolve()
    if not source.is_dir() or target == source or source in target.parents:
        raise ValueError("archive must be outside an existing save directory")
    files = []
    total = 0
    for path in sorted(source.rglob("*")):
        info = path.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise ValueError("save contains a symlink or reparse point")
        if not path.is_file():
            continue
        name = path.relative_to(source).as_posix()
        safe_name(name)
        if name.casefold() == MANIFEST.casefold():
            raise ValueError("save contains the reserved checkpoint manifest")
        total += info.st_size
        if total > MAX_ARCHIVE or len(files) >= MAX_FILES:
            raise ValueError("save exceeds checkpoint size limits")
        files.append({"path": name, "size": info.st_size, "sha256": digest_file(path)})
    if not files or not any(f["path"].lower().endswith(".nhd") for f in files):
        raise ValueError("expected a native .sims3 save containing an .nhd world")
    manifest = {"format": 2, "metadata": metadata, "files": files}
    target.parent.mkdir(parents=True, exist_ok=True)
    # Exclusive publication: existing checkpoint archives are immutable.
    with target.open("xb") as output:
        with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr(MANIFEST, canonical(manifest))
            for record in files:
                path = source / record["path"]
                archive.write(path, record["path"])
                if path.stat().st_size != record["size"] or digest_file(path) != record["sha256"]:
                    raise ValueError("native save changed during archive creation; checkpoint not committed")
        output.flush()
        os.fsync(output.fileno())
    verify_archive(target)
    return {"sha256": digest_file(target), "size": target.stat().st_size, "manifest": manifest}


def verify_archive(path):
    path = Path(path)
    if path.stat().st_size > MAX_ARCHIVE:
        raise ProtocolError("checkpoint archive too large")
    with zipfile.ZipFile(path) as archive:
        infos = archive.infolist()
        if len(infos) > MAX_FILES + 1:
            raise ProtocolError("too many checkpoint files")
        names, total = set(), 0
        for info in infos:
            safe_name(info.filename)
            folded = info.filename.casefold()
            if folded in names or info.is_dir() or stat.S_ISLNK(info.external_attr >> 16):
                raise ProtocolError("duplicate or non-regular checkpoint entry")
            names.add(folded)
            total += info.file_size
            if total > MAX_ARCHIVE:
                raise ProtocolError("expanded checkpoint too large")
        info = archive.getinfo(MANIFEST)
        if info.file_size > 8 * 1024**2:
            raise ProtocolError("checkpoint manifest too large")
        manifest = json.loads(archive.read(info))
        if manifest.get("format") != 2 or not isinstance(manifest.get("files"), list):
            raise ProtocolError("unsupported checkpoint format")
        expected = {MANIFEST.casefold()}
        for record in manifest["files"]:
            name = record["path"]
            safe_name(name)
            if name.casefold() in expected:
                raise ProtocolError("duplicate manifest path")
            expected.add(name.casefold())
            item = archive.getinfo(name)
            if item.file_size != record["size"]:
                raise ProtocolError("checkpoint file size mismatch")
            with archive.open(item) as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
            if digest != record["sha256"]:
                raise ProtocolError("checkpoint file hash mismatch")
        if expected != names or not any(r["path"].lower().endswith(".nhd") for r in manifest["files"]):
            raise ProtocolError("checkpoint inventory mismatch or missing world")
        return manifest


def restore_archive(archive_path, destination, expected_sha256):
    archive_path, destination = Path(archive_path), Path(destination).resolve()
    if digest_file(archive_path) != expected_sha256:
        raise ProtocolError("checkpoint download hash mismatch")
    manifest = verify_archive(archive_path)
    if destination.exists():
        raise ValueError("refusing to overwrite an existing save")
    destination.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=".coop-restore-", dir=destination.parent)).resolve()
    try:
        with zipfile.ZipFile(archive_path) as archive:
            for record in manifest["files"]:
                target = staging.joinpath(*safe_name(record["path"]).parts)
                if staging not in target.resolve().parents:
                    raise ProtocolError("save extraction escaped staging")
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(record["path"]) as stream, target.open("xb") as output:
                    shutil.copyfileobj(stream, output, length=65536)
                    output.flush()
                    os.fsync(output.fileno())
        if destination.exists():
            raise ValueError("save destination appeared during extraction")
        staging.rename(destination)
        return manifest
    finally:
        # Only our freshly allocated staging folder, never a caller-provided save path.
        if staging.is_dir() and staging.parent == destination.parent and staging.name.startswith(".coop-restore-"):
            shutil.rmtree(staging)


class CheckpointStore:
    def __init__(self, folder, journal):
        self.folder, self.journal = Path(folder), journal
        self.folder.mkdir(parents=True, exist_ok=True)
        self.uploads = {}

    def begin(self, cid, size, digest, metadata):
        if not isinstance(cid, str) or not REQUEST.fullmatch(cid):
            raise ProtocolError("invalid checkpoint ID")
        if type(size) is not int or not 1 <= size <= MAX_ARCHIVE or not isinstance(digest, str) or len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
            raise ProtocolError("invalid checkpoint upload metadata")
        if self.uploads:
            raise ProtocolError("checkpoint upload already active")
        target = self.folder / (cid + ".zip")
        if target.exists():
            raise ProtocolError("checkpoint ID already stored")
        # Random partial names prevent accidentally reopening or truncating old data.
        descriptor, name = tempfile.mkstemp(prefix=".upload-", suffix=".partial", dir=self.folder)
        stream = os.fdopen(descriptor, "wb")
        self.uploads[cid] = {"stream": stream, "path": Path(name), "size": size,
                             "digest": digest, "offset": 0, "metadata": metadata}

    def chunk(self, cid, offset, data):
        upload = self.uploads.get(cid)
        if not upload or type(offset) is not int or offset != upload["offset"] or not 1 <= len(data) <= 24576:
            raise ProtocolError("invalid checkpoint chunk offset or size")
        if offset + len(data) > upload["size"]:
            raise ProtocolError("checkpoint upload exceeds declared size")
        upload["stream"].write(data)
        upload["offset"] += len(data)

    def commit(self, cid):
        upload = self.uploads.get(cid)
        if not upload or upload["offset"] != upload["size"]:
            raise ProtocolError("checkpoint upload incomplete")
        stream = upload["stream"]
        stream.flush()
        os.fsync(stream.fileno())
        stream.close()
        if digest_file(upload["path"]) != upload["digest"]:
            raise ProtocolError("uploaded checkpoint hash mismatch")
        manifest = verify_archive(upload["path"])
        if manifest["metadata"] != upload["metadata"]:
            raise ProtocolError("checkpoint belongs to another world or barrier")
        target = self.folder / (cid + ".zip")
        upload["path"].rename(target)
        with self.journal.db:
            self.journal.db.execute("INSERT INTO checkpoints VALUES(?,?,?,?)",
                (cid, upload["metadata"]["revision"], upload["digest"], canonical(manifest).decode()))
        del self.uploads[cid]
        return upload["digest"]

    def abort(self):
        for upload in self.uploads.values():
            upload["stream"].close()
        # Incomplete files are retained for diagnosis, never offered as checkpoints.
        self.uploads.clear()
