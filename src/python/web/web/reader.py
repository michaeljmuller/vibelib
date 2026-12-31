"""New versions of the Kobo reader app, for the devices that run it.

Only the newest is kept, as the one file that the app's release script made: a line
of JSON, then the compressed program. The line has a manifest (version, notes, size
and SHA-256 of the program) and a signature over it. The app checks the signature
with a key of its own, and the private half is not on this server. So whoever gets
in here, or has the API token, can take the updates away but cannot change one.

This module therefore checks a file only so far that a broken upload does not
replace a good version. The devices fetch under /opds, which is in their scope; see
auth.py. docs/reader-app.txt describes the addresses.
"""

import hashlib
import json
import logging
import os
import re
import tempfile
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, Response, UploadFile

from . import auth

log = logging.getLogger("vibelib.reader")

MAX_UPLOAD_BYTES = 64 * 1024 * 1024
MAX_LINE_BYTES = 64 * 1024
VERSION = re.compile(r"\d+\.\d+\.\d+")

router = APIRouter()


class BadPackage(ValueError):
    pass


def _path() -> Path:
    return Path(os.environ.get("READER_APP_DIR", "/reader")) / "newest"


def _split(package: bytes) -> tuple[bytes, dict, bytes]:
    """The line, its manifest and the program, if they belong together."""
    line, newline, program = package.partition(b"\n")
    try:
        if not newline or len(line) > MAX_LINE_BYTES:
            raise ValueError("no first line")
        signed = json.loads(line)
        manifest = json.loads(signed["manifest"])
        version, size, digest = manifest["version"], manifest["size"], manifest["sha256"]
        if not isinstance(signed["signature"], str) or not VERSION.fullmatch(version):
            raise ValueError("no version or signature")
    except (ValueError, KeyError, TypeError) as exc:
        raise BadPackage("That is not a version of the reader app.") from exc
    if len(program) != size or hashlib.sha256(program).hexdigest() != digest:
        raise BadPackage("The file is damaged or not complete.")
    return line, manifest, program


def _newest() -> tuple[bytes, dict, bytes]:
    try:
        return _split(_path().read_bytes())
    except FileNotFoundError:
        raise HTTPException(404, "no version of the reader app here") from None
    except BadPackage:
        log.error("%s is damaged; upload the version again", _path())
        raise HTTPException(404, "no version of the reader app here") from None


@router.get("/opds/reader.json")
def offer():
    """The signed line, byte for byte."""
    return Response(_newest()[0], media_type="application/json")


@router.get("/opds/reader/{version}")
def program(version: str):
    """The program. The version is in the address so that a device never gets another
    one than it was offered, if a newer one arrives in between."""
    _, manifest, packed = _newest()
    if manifest["version"] != version:
        raise HTTPException(404, "that version is not here")
    return Response(packed, media_type="application/octet-stream")


@router.put("/api/admin/reader")
def upload(file: UploadFile = File(...), admin: dict = Depends(auth.require_admin)):
    """Replaces the version on offer, in one step."""
    package = file.file.read(MAX_UPLOAD_BYTES + 1)
    if len(package) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, "That file is larger than 64 MB.")
    try:
        _, manifest, _ = _split(package)
    except BadPackage as exc:
        raise HTTPException(415, str(exc)) from None
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, name = tempfile.mkstemp(dir=path.parent, suffix=".new")
    new = Path(name)
    try:
        with os.fdopen(handle, "wb") as out:
            out.write(package)
            out.flush()
            os.fsync(out.fileno())
        os.replace(new, path)
    finally:
        new.unlink(missing_ok=True)
    log.info("version %s of the reader app is on offer", manifest["version"])
    return {"version": manifest["version"], "size": manifest["size"]}
