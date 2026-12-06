"""``WebPImageField``: an ImageField that always stores ``.webp``.

Drop-in replacement for ``models.ImageField``. Whatever path an image takes into
the database - Django admin, the custom admin panel, user dashboard forms,
checkout, the shell, seeders - it goes through ``FieldFile.save()``, which is
where the conversion happens. The original (e.g. HEIC/PNG/JPEG) bytes are never
written to storage, so no source file can be left orphaned by a new upload.

When an existing image is *replaced*, the previous file (and its imagekit
thumbnail cache) is deleted after the transaction commits - unless it is the
field's default image or is still referenced by another row.
"""

import os

from django.apps import apps
from django.conf import settings
from django.db import models, transaction
from django.db.models.fields.files import ImageFieldFile
from django.db.models.signals import post_save, pre_save

from core.imaging import (
    allowed_extensions,
    convert_to_webp,
    validate_decodable_image,
    validate_image_extension,
)


class WebPImageFieldFile(ImageFieldFile):
    def save(self, name, content, save=True):
        field = self.field
        converted = convert_to_webp(
            content,
            name=name,
            quality=field.quality,
            fit=field.fit,
            max_dimension=field.max_dimension,
        )
        super().save(converted.name, converted, save)

    save.alters_data = True


class WebPImageField(models.ImageField):
    """ImageField that converts every new upload to WebP.

    :param quality: WebP quality 1-100 (default ``settings.IMAGE_WEBP_QUALITY``).
    :param fit: optional ``(width, height)`` to crop/resize every upload to.
    :param max_dimension: optional longest-edge cap in pixels.
    :param delete_replaced: delete the previous file when the image is replaced.
    """

    attr_class = WebPImageFieldFile
    default_validators = [validate_image_extension, validate_decodable_image]

    def __init__(
        self,
        *args,
        quality=None,
        fit=None,
        max_dimension=None,
        delete_replaced=True,
        **kwargs,
    ):
        self.quality = quality
        self.fit = tuple(fit) if fit else None
        self.max_dimension = max_dimension
        self.delete_replaced = delete_replaced
        super().__init__(*args, **kwargs)

    def deconstruct(self):
        name, path, args, kwargs = super().deconstruct()
        if self.quality is not None:
            kwargs["quality"] = self.quality
        if self.fit is not None:
            kwargs["fit"] = self.fit
        if self.max_dimension is not None:
            kwargs["max_dimension"] = self.max_dimension
        if self.delete_replaced is not True:
            kwargs["delete_replaced"] = self.delete_replaced
        return name, path, args, kwargs

    def formfield(self, **kwargs):
        field = super().formfield(**kwargs)
        if field is not None:
            # File-picker hint. Django already sets accept="image/*" on the widget, which
            # does not cover .heic/.heif everywhere, so assign (don't setdefault).
            field.widget.attrs["accept"] = "image/*,.heic,.heif"
        return field

    # -- replaced-file cleanup -------------------------------------------------

    def contribute_to_class(self, cls, name, private_only=False):
        super().contribute_to_class(cls, name, private_only=private_only)
        if not cls._meta.abstract:
            pre_save.connect(
                self._remember_old_file,
                sender=cls,
                weak=False,
                dispatch_uid=f"webp-old-{cls._meta.label}-{name}",
            )
            post_save.connect(
                self._cleanup_old_file,
                sender=cls,
                weak=False,
                dispatch_uid=f"webp-clean-{cls._meta.label}-{name}",
            )

    def _stash_key(self):
        return f"_webp_old_{self.attname}"

    def _remember_old_file(self, sender, instance, **kwargs):
        if not self.delete_replaced or not getattr(
            settings, "IMAGE_DELETE_REPLACED", True
        ):
            return
        current = getattr(instance, self.attname, None)
        # Only a freshly assigned upload (not yet committed) can replace a file.
        if (
            instance.pk is None
            or current is None
            or getattr(current, "_committed", True)
        ):
            return
        old = (
            sender._default_manager.filter(pk=instance.pk)
            .values_list(self.attname, flat=True)
            .first()
        )
        if old:
            instance.__dict__[self._stash_key()] = old

    def _cleanup_old_file(self, sender, instance, **kwargs):
        old = instance.__dict__.pop(self._stash_key(), None)
        new = getattr(instance, self.attname, None)
        new_name = getattr(new, "name", None)
        if not old or old == new_name:
            return
        if old == self.default:  # never remove the shared fallback image
            return
        storage = self.storage
        transaction.on_commit(lambda: delete_file_if_unreferenced(storage, old))


# ------------------------------------------------------------------------------
# Shared helpers (also used by the backfill management command)
# ------------------------------------------------------------------------------


def iter_file_fields():
    """Yield ``(model, field)`` for every ImageField/FileField in the project."""
    for model in apps.get_models():
        for field in model._meta.get_fields():
            if isinstance(field, models.FileField):
                yield model, field


def is_file_referenced(name):
    """True if any row of any model still points at ``name``."""
    for model, field in iter_file_fields():
        if model._default_manager.filter(**{field.name: name}).exists():
            return True
        default = getattr(field, "default", None)
        if default == name:
            return True
    return False


def delete_imagekit_cache(storage, name):
    """Remove django-imagekit's generated thumbnails for source file ``name``."""
    cache_root = getattr(settings, "IMAGEKIT_CACHEFILE_DIR", "CACHE/images")
    folder = os.path.join(cache_root, os.path.splitext(name)[0]).replace("\\", "/")
    try:
        _dirs, files = storage.listdir(folder)
    except (FileNotFoundError, NotADirectoryError, OSError):
        return
    for fname in files:
        try:
            storage.delete(f"{folder}/{fname}")
        except OSError:
            pass


def delete_file_if_unreferenced(storage, name):
    """Delete ``name`` (and its thumbnail cache) unless something still uses it."""
    try:
        if is_file_referenced(name):
            return False
        if storage.exists(name):
            storage.delete(name)
        delete_imagekit_cache(storage, name)
        return True
    except OSError:
        return False


__all__ = [
    "WebPImageField",
    "WebPImageFieldFile",
    "allowed_extensions",
    "delete_file_if_unreferenced",
    "is_file_referenced",
]
