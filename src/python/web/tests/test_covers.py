"""Thumbnailing: the grid draws a 140px tile, the originals are 1200x1920.

Real files on a tmp_path rather than fakes -- the whole point of the code under
test is what ends up on disk and how big it is, and Pillow is the only thing
that can answer that.
"""

import io

import pytest
from PIL import Image

from web import covers


@pytest.fixture(autouse=True)
def covers_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("WEB_COVERS_DIR", str(tmp_path))
    return tmp_path


def jpeg(width=1200, height=1920, mode="RGB") -> bytes:
    buf = io.BytesIO()
    Image.new(mode, (width, height), "navy").save(buf, "JPEG")
    return buf.getvalue()


def test_save_writes_the_original_and_a_thumbnail(covers_dir):
    assert covers.save("epub", 7, jpeg()) is True

    original = covers_dir / "epub" / "7.jpg"
    thumb = covers_dir / "epub" / "thumb" / "7.jpg"
    assert original.is_file() and thumb.is_file()

    with Image.open(original) as img:
        assert img.size == (1200, 1920)  # untouched
    with Image.open(thumb) as img:
        assert max(img.size) == covers.THUMB_EDGE
        assert img.size == (250, 400)  # aspect ratio preserved
    assert thumb.stat().st_size < original.stat().st_size


def test_m4b_gets_one_too(covers_dir):
    # Both asset types run through the same save(); this is the guard against a
    # future change that special-cases epub and quietly leaves audiobooks out.
    assert covers.save("m4b", 3, jpeg()) is True
    assert (covers_dir / "m4b" / "thumb" / "3.jpg").is_file()
    assert covers.find_thumb("m4b", 3) is not None


def test_a_palette_png_is_converted_rather_than_rejected(covers_dir):
    buf = io.BytesIO()
    Image.new("P", (600, 900)).save(buf, "PNG")
    assert covers.write_thumb("epub", 11, buf.getvalue()) is True
    with Image.open(covers_dir / "epub" / "thumb" / "11.jpg") as img:
        assert img.mode == "RGB"


def test_a_cover_smaller_than_the_thumbnail_is_not_upscaled(covers_dir):
    covers.save("epub", 12, jpeg(200, 300))
    with Image.open(covers_dir / "epub" / "thumb" / "12.jpg") as img:
        assert img.size == (200, 300)


def test_an_undecodable_cover_still_saves_the_original(covers_dir):
    # A cover Pillow chokes on is still a fine cover for the detail card, and
    # the grid route falls back to the original -- so this must not fail the
    # ingest that is calling it.
    assert covers.save("epub", 9, b"this is not an image") is True
    assert (covers_dir / "epub" / "9.jpg").is_file()
    assert covers.find_thumb("epub", 9) is None


def test_discard_takes_the_thumbnail_with_it(covers_dir):
    # A leftover thumbnail would be worn by whatever asset next reuses the id.
    covers.save("epub", 4, jpeg())
    covers.discard("epub", 4)
    assert covers.find_cover("epub", 4) is None
    assert covers.find_thumb("epub", 4) is None
    assert not (covers_dir / "epub" / "thumb" / "4.jpg").exists()


def test_a_cover_with_no_thumbnail_is_still_found(covers_dir):
    # What the /covers/{type}/thumb/{id} fallback stands on: the two lookups are
    # independent, so a cover whose thumbnail was never written still resolves.
    (covers_dir / "epub").mkdir(parents=True)
    (covers_dir / "epub" / "5.jpg").write_bytes(jpeg())
    assert covers.find_thumb("epub", 5) is None
    assert covers.find_cover("epub", 5) is not None


def image(fmt, size=(600, 900), mode="RGB", **options) -> bytes:
    buf = io.BytesIO()
    Image.new(mode, size, "red" if mode != "P" else 0).save(buf, fmt, **options)
    return buf.getvalue()


def test_replace_swaps_the_cover_the_thumbnail_and_the_version(covers_dir):
    covers.save("epub", 7, jpeg())
    before = covers.ref("epub", 7)
    new = image("JPEG")
    covers.replace("epub", 7, new)
    assert (covers_dir / "epub" / "7.jpg").read_bytes() == new  # a JPEG stays as it came
    with Image.open(covers.find_thumb("epub", 7)) as img:
        assert img.getpixel((5, 5))[0] > 200  # red, where the old one was navy
    assert covers.ref("epub", 7)["version"] != before["version"]
    assert [p.name for p in (covers_dir / "epub").iterdir() if p.is_file()] == ["7.jpg"]


@pytest.mark.parametrize("fmt, mode", [("PNG", "RGBA"), ("PNG", "P"), ("WEBP", "RGB")])
def test_replace_turns_other_formats_into_jpeg(covers_dir, fmt, mode):
    covers.replace("m4b", 3, image(fmt, mode=mode))
    with Image.open(covers_dir / "m4b" / "3.jpg") as img:
        assert (img.format, img.size) == ("JPEG", (600, 900))
    assert covers.find_thumb("m4b", 3) is not None


def test_replace_beats_an_old_cover_with_another_extension(covers_dir):
    (covers_dir / "epub").mkdir()
    (covers_dir / "epub" / "8.png").write_bytes(image("PNG"))
    covers.replace("epub", 8, jpeg())
    assert covers.find_cover("epub", 8).name == "8.jpg"


def test_replace_turns_a_phone_photo_upright(covers_dir):
    exif = Image.Exif()
    exif[0x0112] = 6  # stored sideways
    covers.replace("epub", 6, image("JPEG", size=(900, 600), exif=exif))
    with Image.open(covers_dir / "epub" / "6.jpg") as img:
        assert img.size == (600, 900)


@pytest.mark.parametrize("data", [
    b"", b"<svg xmlns='http://www.w3.org/2000/svg'/>", image("GIF"), jpeg()[:2000],
])
def test_a_bad_upload_leaves_the_old_cover_alone(covers_dir, data):
    covers.save("epub", 7, jpeg())
    before = covers.ref("epub", 7)
    with pytest.raises(covers.BadImage):
        covers.replace("epub", 7, data)
    assert covers.ref("epub", 7) == before
    assert covers.find_thumb("epub", 7) is not None


def test_no_cover_has_no_ref():
    assert covers.ref("epub", 99) is None


def test_the_first_cover_is_kept_and_comes_back(covers_dir):
    first = jpeg()
    covers.save("epub", 7, first)
    before = covers.ref("epub", 7)
    assert before["has_original"] is False
    covers.replace("epub", 7, image("JPEG"))
    covers.replace("epub", 7, image("PNG"))  # the first stays the original
    assert covers.ref("epub", 7)["has_original"] is True
    assert covers.find_original("epub", 7).read_bytes() == first

    assert covers.restore("epub", 7) is True
    assert covers.find_cover("epub", 7).read_bytes() == first
    assert covers.ref("epub", 7) == before
    with Image.open(covers.find_thumb("epub", 7)) as img:
        assert img.getpixel((5, 5))[2] > 100  # navy again, not red
    assert covers.restore("epub", 7) is False


def test_an_old_png_cover_survives_the_round_trip(covers_dir):
    (covers_dir / "epub").mkdir()
    png = image("PNG")
    (covers_dir / "epub" / "8.png").write_bytes(png)
    covers.replace("epub", 8, jpeg())
    assert covers.find_original("epub", 8).name == "8.png"
    covers.restore("epub", 8)
    assert covers.find_cover("epub", 8).read_bytes() == png


def test_a_first_cover_has_no_original(covers_dir):
    covers.replace("epub", 5, jpeg())
    assert covers.ref("epub", 5)["has_original"] is False
    assert covers.restore("epub", 5) is False


def test_discard_takes_the_original_with_it(covers_dir):
    covers.save("epub", 4, jpeg())
    covers.replace("epub", 4, image("JPEG"))
    covers.discard("epub", 4)
    assert [p for p in covers_dir.rglob("*") if p.is_file()] == []


def test_a_missing_thumbnail_is_made_when_asked_for(covers_dir):
    covers.save("epub", 7, jpeg())
    covers.find_thumb("epub", 7).unlink()
    with Image.open(covers.find_or_make_thumb("epub", 7)) as img:
        assert img.size == (250, 400)
    assert covers.find_or_make_thumb("epub", 99) is None
    covers.save("epub", 9, b"this is not an image")
    assert covers.find_or_make_thumb("epub", 9) is None  # the caller serves the cover
