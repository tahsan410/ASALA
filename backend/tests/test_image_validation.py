"""The image checks that run before an upload leaves the server (M5).

No database and no network: these are pure checks on bytes.
"""
import io

import pytest
from PIL import Image

from app.admin.image_validation import (
    MAX_DIMENSION,
    MAX_IMAGE_PIXELS,
    MAX_UPLOAD_BYTES,
    MIN_DIMENSION,
    ImageRejected,
    validate_image,
)


def make_image(fmt: str = "PNG", size: tuple[int, int] = (300, 300), color=(10, 20, 30)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", size, color).save(buffer, format=fmt)
    return buffer.getvalue()


def test_a_real_png_jpeg_and_webp_are_accepted():
    for fmt, expected in (("PNG", "PNG"), ("JPEG", "JPEG"), ("WEBP", "WEBP")):
        result = validate_image(make_image(fmt))
        assert result.format_name == expected
        assert result.width == 300 and result.height == 300
        assert result.content_type in ("image/png", "image/jpeg", "image/webp")


def test_the_detected_format_is_used_not_the_declared_one():
    # The bytes say PNG, whatever the file was called.
    result = validate_image(make_image("PNG"))
    assert result.cloudinary_format == "png"


def test_svg_is_refused_in_every_shape():
    svg = b'<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"></svg>'
    with pytest.raises(ImageRejected) as info:
        validate_image(svg)
    assert info.value.code == "image_svg_not_allowed"


def test_an_xml_file_that_holds_svg_is_refused():
    payload = b'<?xml version="1.0"?>\n<svg xmlns="http://www.w3.org/2000/svg"></svg>'
    with pytest.raises(ImageRejected) as info:
        validate_image(payload)
    assert info.value.code == "image_svg_not_allowed"


def test_a_text_file_named_png_is_refused():
    # The name and the content type are never trusted: only the bytes count.
    with pytest.raises(ImageRejected) as info:
        validate_image(b"this is really not a png")
    assert info.value.code == "image_type_not_allowed"


def test_an_empty_file_is_refused():
    with pytest.raises(ImageRejected) as info:
        validate_image(b"")
    assert info.value.code == "image_empty"


def test_a_file_over_the_size_limit_is_refused():
    with pytest.raises(ImageRejected) as info:
        validate_image(b"\xff\xd8\xff" + b"\x00" * (MAX_UPLOAD_BYTES + 1))
    assert info.value.code == "image_too_large"


def test_a_too_small_image_is_refused():
    with pytest.raises(ImageRejected) as info:
        validate_image(make_image("PNG", (MIN_DIMENSION - 1, MIN_DIMENSION)))
    assert info.value.code == "image_too_small"


def test_a_too_large_image_is_refused():
    with pytest.raises(ImageRejected) as info:
        validate_image(make_image("PNG", (MAX_DIMENSION + 1, MAX_DIMENSION + 1)))
    assert info.value.code == "image_too_large_dimensions"


def test_a_decompression_bomb_is_refused_before_it_is_decoded():
    # 9000 x 9000 = 81 megapixels, over the 40 megapixel cap.
    payload = make_image("PNG", (9000, 9000))
    with pytest.raises(ImageRejected) as info:
        validate_image(payload)
    assert info.value.code in ("image_too_many_pixels", "image_invalid")


def test_the_pixel_cap_is_tighter_than_pillows_own_limit():
    # The limit must never be switched off (None would do that).
    assert Image.MAX_IMAGE_PIXELS == MAX_IMAGE_PIXELS
    assert MAX_IMAGE_PIXELS < 89_478_485
    assert Image.MAX_IMAGE_PIXELS is not None


def test_a_file_with_broken_pixels_is_refused():
    payload = bytearray(make_image("PNG"))
    # Damage the compressed data, keeping the header intact.
    for index in range(120, min(len(payload), 400)):
        payload[index] = 0
    with pytest.raises(ImageRejected):
        validate_image(bytes(payload))


def test_the_rejection_message_never_contains_the_content():
    payload = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'
    with pytest.raises(ImageRejected) as info:
        validate_image(payload)
    assert "script" not in info.value.message
    assert "<" not in info.value.message
