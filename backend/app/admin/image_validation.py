"""Checking an uploaded image before it is sent anywhere.

Nothing here trusts the browser. The declared content type and the file name are
ignored; the decision is made from the bytes themselves:

1. the size is checked before anything is decoded;
2. the magic bytes must be JPEG, PNG or WEBP - SVG is refused (it can carry
   script and would be delivered as an active document);
3. the pixel count is capped, so a small file that expands into gigabytes
   (a decompression bomb) is refused before memory is allocated;
4. the picture is really decoded, so a file with broken pixels is refused here
   rather than at Cloudinary.

The limits are deliberately tight: this is a shop with product photos, not a
print shop.
"""
import io
from dataclasses import dataclass

from PIL import Image, UnidentifiedImageError

# Tightened from Pillow's own default of 89,478,485 pixels. A decompression bomb
# is refused above this, and Pillow raises above twice it.
MAX_IMAGE_PIXELS = 40_000_000

MIN_DIMENSION = 200
MAX_DIMENSION = 6000
MAX_UPLOAD_BYTES = 10 * 1024 * 1024  # 10 MiB

# The formats that are allowed, and the bytes that start them.
_JPEG_MAGIC = b"\xff\xd8\xff"
_PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
_RIFF_MAGIC = b"RIFF"
_WEBP_MAGIC = b"WEBP"

CONTENT_TYPES = {
    "JPEG": "image/jpeg",
    "PNG": "image/png",
    "WEBP": "image/webp",
}

# Cloudinary's own names for the allowed formats.
CLOUDINARY_FORMATS = {
    "JPEG": "jpg",
    "PNG": "png",
    "WEBP": "webp",
}

# SVG is refused in every shape it can arrive in.
_SVG_MARKERS = (b"<svg", b"<!doctype svg", b"<?xml")

# Pillow checks the declared size against this limit and refuses the file
# before it allocates the pixel buffer. Never set to None: that would switch the
# check off.
Image.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS


class ImageRejected(ValueError):
    """The upload is not an acceptable product image. `code` is stable."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class ValidatedImage:
    """What the validation found. Only the detected format is trusted."""

    data: bytes
    content_type: str
    format_name: str
    cloudinary_format: str
    width: int
    height: int


def _looks_like_svg(data: bytes) -> bool:
    """True when the content is SVG (or XML that could become SVG)."""
    head = data[:4096].lstrip().lower()
    if head.startswith(b"<?xml"):
        # An XML declaration may be followed by a comment or a doctype before
        # the root element, so the whole head is searched.
        return b"<svg" in head
    return any(marker in head for marker in _SVG_MARKERS)


def _sniff_format(data: bytes) -> str | None:
    """The format from the magic bytes, or None when it is not an allowed image."""
    if data.startswith(_JPEG_MAGIC):
        return "JPEG"
    if data.startswith(_PNG_MAGIC):
        return "PNG"
    if len(data) >= 12 and data[:4] == _RIFF_MAGIC and data[8:12] == _WEBP_MAGIC:
        return "WEBP"
    return None


def validate_image(data: bytes) -> ValidatedImage:
    """Check the bytes and return what was found, or raise ImageRejected."""
    if not data:
        raise ImageRejected("image_empty", "The file is empty.")

    if len(data) > MAX_UPLOAD_BYTES:
        raise ImageRejected("image_too_large", "The file is larger than 10 MB.")

    if _looks_like_svg(data):
        raise ImageRejected("image_svg_not_allowed", "SVG files are not accepted.")

    format_name = _sniff_format(data)
    if format_name is None:
        raise ImageRejected("image_type_not_allowed", "Only JPEG, PNG and WEBP images are accepted.")

    try:
        with Image.open(io.BytesIO(data)) as image:
            width, height = image.size

            # The pixel cap. Pillow's own check uses the size in the header, so
            # a bomb is refused before the pixels are allocated.
            if width * height > MAX_IMAGE_PIXELS:
                raise ImageRejected("image_too_many_pixels", "The image has too many pixels.")

            if width > MAX_DIMENSION or height > MAX_DIMENSION:
                raise ImageRejected("image_too_large_dimensions", f"The image must be at most {MAX_DIMENSION} pixels on each side.")

            if width < MIN_DIMENSION or height < MIN_DIMENSION:
                raise ImageRejected("image_too_small", f"The image must be at least {MIN_DIMENSION} pixels on each side.")

            # Structural check.
            image.verify()

        # A second open to decode the pixels: a file with valid headers but
        # broken data is refused here.
        with Image.open(io.BytesIO(data)) as image:
            image.load()
            actual_format = (image.format or format_name).upper()
    except ImageRejected:
        raise
    except (
        UnidentifiedImageError,
        OSError,
        ValueError,
        SyntaxError,
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
    ) as exc:
        raise ImageRejected("image_invalid", "The file is not a readable image.") from exc

    if actual_format not in CONTENT_TYPES:
        raise ImageRejected("image_type_not_allowed", "Only JPEG, PNG and WEBP images are accepted.")

    return ValidatedImage(
        data=data,
        content_type=CONTENT_TYPES[actual_format],
        format_name=actual_format,
        cloudinary_format=CLOUDINARY_FORMATS[actual_format],
        width=width,
        height=height,
    )
