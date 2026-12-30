"""Cover images, in the tree ingestion extracts them into:
{WEB_COVERS_DIR}/{epub,m4b}/{asset_id}.{jpg,jpeg,png}
{WEB_COVERS_DIR}/{epub,m4b}/thumb/{asset_id}.jpg

Read by the browse UI and by the resolver's cover-image fallback; written by
web.ingest.pipeline, which is why the mount is no longer read-only, and by
replace(), when an admin uploads a better one.

The originals run to 1200x1920 and average 200KB, but the grid draws them into
a 140px-wide tile. Sending the original to fill a thumbnail meant ~12MB for a
first screen of 60 books, so save() writes a downscaled copy alongside it and
the grid asks for that instead. The original stays untouched -- it is what the
detail card shows, and re-deriving a thumbnail from it is always possible."""

import io
import logging
import os
from pathlib import Path

from PIL import Image, ImageOps

log = logging.getLogger("uvicorn.error")

# Enough for a 140px tile on a 2x display, with room for the wider tiles that
# a large window's auto-fill columns stretch to.
THUMB_EDGE = 400
THUMB_QUALITY = 82

# An uploaded cover. The largest original so far is under 5 MB.
MAX_UPLOAD_BYTES = 20 * 1024 * 1024
UPLOAD_FORMATS = ("JPEG", "PNG", "WEBP")


class BadImage(ValueError):
    """An upload that is not a usable cover. The message is for the admin."""


def find_cover(asset_type: str, asset_id: int) -> Path | None:
    covers_dir = os.environ.get("WEB_COVERS_DIR")
    if not covers_dir or asset_type not in ("epub", "m4b"):
        return None
    for ext in ("jpg", "jpeg", "png"):
        p = Path(covers_dir) / asset_type / f"{asset_id}.{ext}"
        if p.is_file():
            return p
    return None


def find_thumb(asset_type: str, asset_id: int) -> Path | None:
    """The downscaled copy, or None if there is not one: thumbnailing is allowed
    to fail without failing the ingest, so an unreadable image or a full disk
    leaves a cover with no thumbnail. util/thumbs.sh fills those in. Callers
    fall back to the original, which makes a missing thumbnail slow, not
    broken."""
    covers_dir = os.environ.get("WEB_COVERS_DIR")
    if not covers_dir or asset_type not in ("epub", "m4b"):
        return None
    p = Path(covers_dir) / asset_type / "thumb" / f"{asset_id}.jpg"
    return p if p.is_file() else None


def ref(asset_type: str, asset_id: int) -> dict | None:
    """What the browser needs to draw a cover, or None if there is not one.

    Browsers keep a cover for a week. The version changes when the file does and
    goes into the URL, so a replaced cover shows at once."""
    path = find_cover(asset_type, asset_id)
    return path and {"type": asset_type, "id": asset_id, "version": version(path)}


def version(path: Path) -> str:
    # A string: nanoseconds do not fit in a JavaScript number.
    return format(path.stat().st_mtime_ns, "x")


def media_type(path: Path) -> str:
    return "image/png" if path.suffix.lower() == ".png" else "image/jpeg"


def discard(asset_type: str, asset_id: int) -> None:
    """Remove the extracted cover for an asset whose row is being deleted.

    An extracted cover can be read from the file again; an uploaded one is
    gone, but so is the asset it was for. Leaving it behind, on the other hand, means a later asset that happens
    to reuse the id would wear the wrong picture."""
    covers_dir = os.environ.get("WEB_COVERS_DIR")
    if not covers_dir or asset_type not in ("epub", "m4b"):
        return
    # Every extension, not just the one find_cover would have picked: a file
    # ingested before save() settled on .jpg can be sitting under another one.
    stale = [Path(covers_dir) / asset_type / f"{asset_id}.{ext}" for ext in ("jpg", "jpeg", "png")]
    stale.append(Path(covers_dir) / asset_type / "thumb" / f"{asset_id}.jpg")
    for p in stale:
        try:
            p.unlink(missing_ok=True)
        except OSError as exc:  # noqa: BLE001 — a stray file is not worth a 500
            log.warning("could not remove cover for %s %s: %s", asset_type, asset_id, exc)


def save(asset_type: str, asset_id: int, data: bytes | None) -> bool:
    """Write an extracted cover and its thumbnail. Always .jpg: whatever the
    source format, this is what find_cover looks for first and what the detail
    card draws. Failure here is logged and swallowed -- a missing cover costs a
    placeholder tile, which is not worth failing an upload over."""
    covers_dir = os.environ.get("WEB_COVERS_DIR")
    if not data or not covers_dir:
        return False
    directory = Path(covers_dir) / asset_type
    try:
        directory.mkdir(parents=True, exist_ok=True)
        (directory / f"{asset_id}.jpg").write_bytes(data)
    except OSError as exc:
        log.warning("could not write cover for %s %s: %s", asset_type, asset_id, exc)
        return False

    # Separately guarded: a cover Pillow cannot decode is still a perfectly good
    # cover for the detail card, and the grid falls back to the original.
    write_thumb(asset_type, asset_id, data)
    return True


def replace(asset_type: str, asset_id: int, data: bytes) -> None:
    """Put an uploaded cover in place of the current one, or raise BadImage.

    Stricter than save(): that one keeps whatever was in the file, because a
    strange cover beats none. Here there may be a good cover to lose, so nothing
    is touched until the upload has been decoded. A JPEG is stored as it came;
    anything else becomes one, since .jpg is what every reader of this tree
    expects."""
    try:
        with Image.open(io.BytesIO(data), formats=UPLOAD_FORMATS) as img:
            img.load()
            sideways = img.getexif().get(0x0112, 1) != 1  # a photo from a phone
            if img.format != "JPEG" or sideways:
                out = io.BytesIO()
                ImageOps.exif_transpose(img).convert("RGB").save(out, "JPEG", quality=92, optimize=True)
                data = out.getvalue()
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as exc:
        raise BadImage("That is not a JPEG, PNG or WebP image.") from exc

    directory = Path(os.environ["WEB_COVERS_DIR"]) / asset_type
    directory.mkdir(parents=True, exist_ok=True)
    # Written beside the old file and then moved over it, so a full disk cannot
    # leave half a cover.
    new = directory / f"{asset_id}.jpg.new"
    try:
        new.write_bytes(data)
        os.replace(new, directory / f"{asset_id}.jpg")
    finally:
        new.unlink(missing_ok=True)
    # With no thumbnail the grid shows the new original; with the old one still
    # there it would go on showing the old cover.
    (directory / "thumb" / f"{asset_id}.jpg").unlink(missing_ok=True)
    write_thumb(asset_type, asset_id, data)


def write_thumb(asset_type: str, asset_id: int, data: bytes) -> bool:
    """Downscale one cover into thumb/{asset_id}.jpg. Used by save(), replace()
    and web.thumbs; returns whether a thumbnail is now on disk."""
    covers_dir = os.environ.get("WEB_COVERS_DIR")
    if not covers_dir:
        return False
    directory = Path(covers_dir) / asset_type / "thumb"
    try:
        with Image.open(io.BytesIO(data)) as img:
            # Covers arrive as palette PNGs and the odd CMYK JPEG; the encoder
            # below takes neither. Alpha is dropped rather than composited: the
            # tile is opaque, so anything transparent would show the tile's own
            # background either way.
            img = img.convert("RGB")
            img.thumbnail((THUMB_EDGE, THUMB_EDGE))
            directory.mkdir(parents=True, exist_ok=True)
            img.save(
                directory / f"{asset_id}.jpg",
                "JPEG",
                quality=THUMB_QUALITY,
                optimize=True,
                progressive=True,
            )
        return True
    except (OSError, ValueError, Image.DecompressionBombError) as exc:
        log.warning("could not thumbnail cover for %s %s: %s", asset_type, asset_id, exc)
        return False
