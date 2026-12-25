"""Publish a checked DXF last, with no replacement of existing destinations."""
from contextlib import suppress
from hashlib import sha256
import os
from pathlib import Path
import stat
from tempfile import TemporaryDirectory

from . import records
from .manifest import engineering_json


def _install(source, destination):
    # Windows rename fails on an existing target. POSIX rename would overwrite
    # it, so link only the private, completed copy, never the user's drawing.
    if os.name == "nt":
        os.rename(source, destination)
    else:
        os.link(source, destination)
        with suppress(OSError):
            source.unlink()


def _check_copy(path, expected):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or records.digest(path) != expected:
        raise ValueError(f"Revision file changed during verification: {path.name}")
    return info


def verified_copy(backup, fingerprint, output):
    backup, output = Path(backup), Path(output)
    if records.digest(backup) != fingerprint:
        raise ValueError("Backup fingerprint mismatch")
    if os.path.lexists(output):
        raise FileExistsError(output)
    with TemporaryDirectory(dir=output.parent, prefix=".restore-", ignore_cleanup_errors=True) as temp:
        staged = Path(temp) / "copy.dxf"
        records.copy_new(backup, staged)
        if records.digest(backup) != fingerprint:
            raise ValueError("Backup changed during copy")
        _check_copy(staged, fingerprint)
        _install(staged, output)


def _metadata(path, payload):
    expected = records.specification_digest(payload)
    records.write_json(path, payload)
    data = path.read_bytes()
    if records.specification_digest(engineering_json(data)) != expected:
        raise ValueError(f"Revision metadata readback differs: {path.name}")
    return sha256(data).hexdigest()


class RevisionFiles:
    """An exclusive directory is reserved only after the in-memory checks.

    A candidate, a backup or an interrupted metadata write is never a result.
    A successful transaction has all four files, with revised.dxf appearing last.
    """

    def __init__(self, drawing, fingerprint, outdir):
        self.drawing = Path(drawing)
        self.fingerprint = fingerprint
        self.root = Path(outdir)
        self.backup = self.root / "baseline.dxf"
        self.candidate = self.root / "revision-candidate.dxf"
        self.stage = "backup"
        self.details = {}

    def __enter__(self):
        self.root.mkdir()
        return self

    def save(self, doc):
        from .dxf import save_new

        verified_copy(self.drawing, self.fingerprint, self.backup)
        self.stage = "save"
        save_new(doc, self.candidate)
        self.stage = "readback"

    def __exit__(self, kind, exc, tb):
        if exc is not None:
            # Failure evidence is best effort even if storage is full. Never
            # hide the triggering error or overwrite an intervening file.
            with suppress(Exception):
                records.write_json(self.root / "revision-failure.json", {
                    **self.details, "stage": self.stage, "error": str(exc),
                    "input_sha256": self.fingerprint, "completed": False})

    def publish(self, job, receipt):
        self.stage = "metadata"
        fingerprint = receipt["revised_sha256"]
        with TemporaryDirectory(dir=self.root, prefix=".metadata-", ignore_cleanup_errors=True) as temp:
            manifest = Path(temp) / "job.json"
            log = Path(temp) / "revision.json"
            job_hash = _metadata(manifest, job)
            log_hash = _metadata(log, {**receipt, "job_sha256": job_hash})
            self.stage = "publish"
            final = self.root / "revised.dxf"
            if os.path.lexists(final):
                raise FileExistsError(final)
            installed = []
            try:
                for source, digest in ((manifest, job_hash), (log, log_hash)):
                    info = _check_copy(source, digest)
                    dest = self.root / source.name
                    _install(source, dest)
                    installed.append((dest, info, digest))
                for path, _, digest in installed:
                    _check_copy(path, digest)
                if records.digest(self.drawing) != self.fingerprint:
                    raise ValueError("Source changed during revision")
                _check_copy(self.backup, self.fingerprint)
                _check_copy(self.candidate, fingerprint)
                _install(self.candidate, final)
            except BaseException:
                # Roll back only the exact files installed by this transaction.
                for path, info, digest in reversed(installed):
                    with suppress(OSError):
                        if os.path.samestat(info, path.lstat()) and records.digest(path) == digest:
                            path.unlink()
                raise
