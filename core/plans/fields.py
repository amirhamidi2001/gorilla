"""``PrivateUploadField``: a FileField for sensitive uploads.

* Images (PNG, JPEG, HEIC, ...) are converted to ``.webp`` through
  ``core.imaging.convert_to_webp`` (EXIF/GPS is dropped, corrupt files rejected).
* PDF is accepted only when the field/instance allows it (blood tests), is
  identified by its ``%PDF-`` magic bytes - not by the file name - and is stored
  byte-for-byte.
* Anything else is rejected. Every upload is limited to ``MAX_UPLOAD_BYTES``.
* Files go to ``PrivateStorage`` (outside ``MEDIA_ROOT``).
"""

import os

from core.imaging import (
    allowed_extensions,
    convert_to_webp,
    validate_decodable_image,
)
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.db import models
from django.db.models.fields.files import FieldFile

from .storage import get_private_storage, private_upload_to

MAX_UPLOAD_BYTES = 5 * 1024 * 1024  # 5 MB
PDF_MAGIC = b"%PDF-"

MSG_TOO_BIG = "حجم فایل نباید بیشتر از ۵ مگابایت باشد."
MSG_PDF_NOT_ALLOWED = "بارگذاری فایل PDF برای این بخش مجاز نیست."
MSG_BAD_TYPE = "فرمت فایل مجاز نیست. فقط تصویر{pdf} پذیرفته می‌شود."
MSG_BAD_PDF = "فایل PDF معتبر نیست."


def _rewind(f):
    if hasattr(f, "seek"):
        try:
            f.seek(0)
        except (OSError, ValueError):
            pass


def _size_of(f):
    size = getattr(f, "size", None)
    if size is not None:
        return size
    f.seek(0, os.SEEK_END)
    size = f.tell()
    f.seek(0)
    return size


def _sniff_pdf(f):
    _rewind(f)
    head = f.read(len(PDF_MAGIC))
    _rewind(f)
    return head == PDF_MAGIC


def validate_upload(file_obj, *, name=None, allow_pdf=False, max_bytes=MAX_UPLOAD_BYTES):
    """Validate an upload and return ``"pdf"`` or ``"image"``.

    :raises ValidationError: size over the limit, PDF where not allowed, a fake
        PDF, an unsupported extension, or an undecodable image.
    """
    name = name or getattr(file_obj, "name", "") or ""
    if _size_of(file_obj) > max_bytes:
        raise ValidationError(MSG_TOO_BIG, code="file_too_large")

    if _sniff_pdf(file_obj):
        if not allow_pdf:
            raise ValidationError(MSG_PDF_NOT_ALLOWED, code="pdf_not_allowed")
        return "pdf"

    # Not a PDF by content. A ".pdf" name without the magic bytes is a fake.
    ext = os.path.splitext(name)[1].lower()
    if ext == ".pdf":
        raise ValidationError(MSG_BAD_PDF, code="invalid_pdf")
    if ext not in allowed_extensions():
        raise ValidationError(
            MSG_BAD_TYPE.format(pdf=" یا PDF" if allow_pdf else ""),
            code="invalid_extension",
        )
    probe = getattr(file_obj, "file", file_obj)
    validate_decodable_image(_NamedProbe(probe))
    return "image"


class _NamedProbe:
    """Adapter so core.imaging.validate_decodable_image sees a new (uncommitted) file."""

    _committed = False

    def __init__(self, file_obj):
        self.file = file_obj


def process_upload(
    file_obj, *, name=None, allow_pdf=False, max_bytes=MAX_UPLOAD_BYTES, quality=None
):
    """Validate and normalise an upload. Returns ``(ContentFile, kind)``.

    Images come back as WebP; PDFs are returned unchanged.
    """
    name = name or getattr(file_obj, "name", "") or "file"
    kind = validate_upload(
        file_obj, name=name, allow_pdf=allow_pdf, max_bytes=max_bytes
    )
    if kind == "pdf":
        _rewind(file_obj)
        base = os.path.splitext(os.path.basename(str(name)))[0] or "file"
        return ContentFile(file_obj.read(), name=f"{base}.pdf"), "pdf"
    return convert_to_webp(file_obj, name=name, quality=quality), "image"


class PrivateUploadFieldFile(FieldFile):
    def save(self, name, content, save=True):
        field = self.field
        processed, _kind = process_upload(
            content,
            name=name,
            allow_pdf=field.allow_pdf_for(self.instance),
            max_bytes=field.max_bytes,
        )
        super().save(processed.name, processed, save)

    save.alters_data = True


class PrivateUploadField(models.FileField):
    """FileField that stores validated, normalised files in private storage.

    :param allow_pdf: PDFs are accepted.
    :param pdf_allowed_attr: name of an attribute/property/method on the model
        instance deciding per row whether a PDF is acceptable (e.g. only for
        ``kind == "blood_test"``). Falls back to ``allow_pdf`` when absent.
    :param max_bytes: size limit for the uploaded file.
    """

    attr_class = PrivateUploadFieldFile

    def __init__(
        self,
        *args,
        allow_pdf=False,
        pdf_allowed_attr=None,
        max_bytes=MAX_UPLOAD_BYTES,
        **kwargs,
    ):
        self.allow_pdf = allow_pdf
        self.pdf_allowed_attr = pdf_allowed_attr
        self.max_bytes = max_bytes
        kwargs.setdefault("storage", get_private_storage)
        kwargs.setdefault("upload_to", private_upload_to)
        kwargs.setdefault("max_length", 255)
        super().__init__(*args, **kwargs)

    def deconstruct(self):
        name, path, args, kwargs = super().deconstruct()
        if kwargs.get("storage") is get_private_storage:
            del kwargs["storage"]
        if kwargs.get("upload_to") is private_upload_to:
            del kwargs["upload_to"]
        if kwargs.get("max_length") == 255:
            del kwargs["max_length"]
        if self.allow_pdf:
            kwargs["allow_pdf"] = True
        if self.pdf_allowed_attr:
            kwargs["pdf_allowed_attr"] = self.pdf_allowed_attr
        if self.max_bytes != MAX_UPLOAD_BYTES:
            kwargs["max_bytes"] = self.max_bytes
        return name, path, args, kwargs

    def allow_pdf_for(self, instance):
        if self.pdf_allowed_attr and instance is not None:
            value = getattr(instance, self.pdf_allowed_attr, self.allow_pdf)
            return bool(value() if callable(value) else value)
        return self.allow_pdf

    def clean(self, value, model_instance):
        value = super().clean(value, model_instance)
        # Only brand-new uploads are inspected; stored files are left alone.
        if value and not getattr(value, "_committed", True):
            validate_upload(
                value.file,
                name=value.name,
                allow_pdf=self.allow_pdf_for(model_instance),
                max_bytes=self.max_bytes,
            )
        return value

    def formfield(self, **kwargs):
        field = super().formfield(**kwargs)
        if field is not None:
            accept = "image/*,.heic,.heif"
            if self.allow_pdf or self.pdf_allowed_attr:
                accept += ",application/pdf,.pdf"
            field.widget.attrs["accept"] = accept
        return field
