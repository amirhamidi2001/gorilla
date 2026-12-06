"""Convert uploaded raster images to WebP.

Everything that turns an upload into a ``.webp`` lives here so that the model
field (``core.fields.WebPImageField``), the backfill management command and the
tests all share one implementation.

Supported inputs: PNG, JPEG, BMP, TIFF, GIF (animated GIFs stay animated),
HEIC/HEIF (via ``pillow-heif``) and WebP (passed through untouched).

Requires: Pillow (with WebP support) and pillow-heif.
"""

import io
import os
import threading
from contextlib import contextmanager

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from PIL import Image, ImageFile, ImageOps, ImageSequence

# --- HEIC / HEIF support -------------------------------------------------------
# Registering the opener makes Image.open() understand .heic/.heif, which also
# lets Django's own forms.ImageField validate such uploads.
try:
    from pillow_heif import register_heif_opener

    register_heif_opener()
    HEIF_AVAILABLE = True
except ImportError:  # pragma: no cover - pillow-heif is listed in requirements.txt
    HEIF_AVAILABLE = False

DEFAULT_ALLOWED_EXTENSIONS = (
    ".png",
    ".jpg",
    ".jpeg",
    ".bmp",
    ".tif",
    ".tiff",
    ".gif",
    ".heic",
    ".heif",
    ".webp",
)

# libwebp cannot encode an image whose width or height exceeds this.
WEBP_MAX_DIMENSION = 16383

_HIGH_BIT_DEPTH_MODES = ("I;16", "I;16L", "I;16B", "I;16N", "I")


class ImageConversionError(ValidationError):
    """Raised when an uploaded file cannot be decoded or converted."""


_strict_lock = threading.Lock()


@contextmanager
def strict_decoding():
    """Make Pillow raise on truncated/corrupt files while the block runs.

    WeasyPrint (used for the PDF invoices) switches on
    ``ImageFile.LOAD_TRUNCATED_IMAGES`` for the whole process at import time.
    Left alone, a half-uploaded photo would then be accepted and stored as a
    partially grey image. The previous value is restored afterwards so
    WeasyPrint keeps its own behaviour.
    """
    with _strict_lock:
        previous = ImageFile.LOAD_TRUNCATED_IMAGES
        ImageFile.LOAD_TRUNCATED_IMAGES = False
        try:
            yield
        finally:
            ImageFile.LOAD_TRUNCATED_IMAGES = previous


def allowed_extensions():
    configured = getattr(settings, "IMAGE_ALLOWED_EXTENSIONS", None)
    return tuple(e.lower() for e in (configured or DEFAULT_ALLOWED_EXTENSIONS))


def webp_name(name):
    """Return ``name`` with its extension replaced by lower-case ``.webp``."""
    base = os.path.basename(str(name))
    return os.path.splitext(base)[0] + ".webp"


def _rewind(file_obj):
    if hasattr(file_obj, "seek"):
        try:
            file_obj.seek(0)
        except (OSError, ValueError):
            pass


def _normalize_mode(im):
    """Return an image in a mode WebP can encode without surprises."""
    mode = im.mode
    if mode in _HIGH_BIT_DEPTH_MODES:
        # 16-bit grayscale (e.g. scientific / scanner TIFFs): scale down to 8-bit.
        return im.point(lambda p: p * (1 / 256)).convert("L")
    if mode == "P":
        return im.convert("RGBA" if "transparency" in im.info else "RGB")
    if mode in ("LA", "La", "PA", "RGBa"):
        return im.convert("RGBA")
    if mode in ("1", "L", "RGB", "RGBA"):
        return im
    return im.convert("RGB")  # CMYK, YCbCr, LAB, HSV, F ...


def _encode(im, *, quality, **extra):
    params = {"format": "WEBP", "quality": quality, "method": 4, **extra}
    icc = im.info.get("icc_profile")
    if icc:
        params["icc_profile"] = icc
    buffer = io.BytesIO()
    im.save(buffer, **params)
    return buffer.getvalue()


def _convert(file_obj, out_name, quality, fit, limit):
    src = Image.open(file_obj)
    fmt = src.format
    too_big = max(src.size) > limit
    animated = (
        fmt in ("GIF", "PNG")
        and getattr(src, "is_animated", False)
        and not fit
        and not too_big
    )

    # Already WebP and nothing to resize: keep the original bytes.
    if fmt == "WEBP" and not fit and not too_big:
        _rewind(file_obj)
        return ContentFile(file_obj.read(), name=out_name)

    if animated:
        durations, loop = [], src.info.get("loop", 0)
        for frame in ImageSequence.Iterator(src):
            durations.append(frame.info.get("duration", 100))
        src.seek(0)
        data = _encode(
            src, quality=quality, save_all=True, duration=durations, loop=loop
        )
        return ContentFile(data, name=out_name)

    src.seek(0)
    src.load()
    im = ImageOps.exif_transpose(src)
    im = _normalize_mode(im)
    if fit:
        im = ImageOps.fit(im, fit, Image.LANCZOS)
    if max(im.size) > limit:
        im.thumbnail((limit, limit), Image.LANCZOS)
    return ContentFile(_encode(im, quality=quality), name=out_name)


def convert_to_webp(file_obj, name=None, *, quality=None, fit=None, max_dimension=None):
    """Convert an uploaded image to WebP and return it as a ``ContentFile``.

    * EXIF orientation is applied to the pixels; the EXIF block itself (which may
      hold GPS coordinates) is not copied into the output.
    * Transparency (RGBA / LA / palette) is preserved.
    * Files that are already WebP are passed through byte-for-byte - they are
      never re-encoded - unless ``fit`` / ``max_dimension`` require resizing.
    * Animated GIFs / APNGs become animated WebP (frame timings and loop kept).
    * Truncated or corrupt files are rejected (see ``strict_decoding``).

    :param fit: optional ``(width, height)``; crop-and-resize to exactly that size
        (same behaviour as imagekit's ``ResizeToFill``).
    :param max_dimension: optional longest-edge cap in pixels.
    :raises ImageConversionError: if the data is not a decodable image.
    """
    name = name or getattr(file_obj, "name", None) or "image"
    out_name = webp_name(name)
    quality = quality or getattr(settings, "IMAGE_WEBP_QUALITY", 85)
    max_dimension = max_dimension or getattr(settings, "IMAGE_MAX_DIMENSION", None)
    limit = min(max_dimension or WEBP_MAX_DIMENSION, WEBP_MAX_DIMENSION)

    _rewind(file_obj)
    try:
        with strict_decoding():
            return _convert(file_obj, out_name, quality, fit, limit)
    except ImageConversionError:
        raise
    except Exception as exc:  # corrupt / truncated / unsupported / decompression bomb
        raise ImageConversionError(
            "فایل ارسال‌شده یک تصویر معتبر نیست یا قابل پردازش نیست.",
            code="invalid_image",
        ) from exc
    finally:
        _rewind(file_obj)


# --- validators ----------------------------------------------------------------


def validate_image_extension(value):
    """Allow only the configured input extensions (case-insensitive)."""
    if getattr(value, "_committed", False):
        return  # existing stored file, not a new upload
    ext = os.path.splitext(getattr(value, "name", "") or "")[1].lower()
    if ext not in allowed_extensions():
        raise ValidationError(
            "فرمت تصویر مجاز نیست. فرمت‌های مجاز: %(allowed)s",
            code="invalid_extension",
            params={"allowed": ", ".join(allowed_extensions())},
        )


def validate_decodable_image(value):
    """Reject truncated/corrupt uploads at form-validation time (not at save)."""
    if getattr(value, "_committed", False):
        return
    file_obj = getattr(value, "file", value)
    _rewind(file_obj)
    try:
        with strict_decoding(), Image.open(file_obj) as im:
            im.load()
    except Exception as exc:
        raise ValidationError(
            "فایل ارسال‌شده یک تصویر معتبر نیست یا قابل پردازش نیست.",
            code="invalid_image",
        ) from exc
    finally:
        _rewind(file_obj)
