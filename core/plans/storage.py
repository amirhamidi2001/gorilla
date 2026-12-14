"""Private file storage for sensitive plan files.

Body photos, blood tests, payment receipts and plan PDFs are stored under
``settings.PRIVATE_MEDIA_ROOT`` - never under ``MEDIA_ROOT`` - and have no public
URL. They are only reachable through access-controlled views (see the views
phase), which stream the file or hand it to nginx via ``X-Accel-Redirect``.
"""

import os
import uuid
from functools import lru_cache

from django.conf import settings
from django.core.files.storage import FileSystemStorage
from django.core.signals import setting_changed
from django.utils import timezone
from django.utils.functional import cached_property


class PrivateStorage(FileSystemStorage):
    """``FileSystemStorage`` rooted at ``settings.PRIVATE_MEDIA_ROOT``.

    The root is read lazily so ``override_settings(PRIVATE_MEDIA_ROOT=...)`` works
    in tests. It deliberately has no ``base_url``: ``url()`` always raises.
    """

    def __init__(self, **kwargs):
        kwargs.setdefault("file_permissions_mode", 0o640)
        kwargs.setdefault("directory_permissions_mode", 0o750)
        super().__init__(**kwargs)
        setting_changed.connect(self._clear_private_cache)

    def _clear_private_cache(self, *, setting, **kwargs):
        if setting == "PRIVATE_MEDIA_ROOT":
            self.__dict__.pop("base_location", None)
            self.__dict__.pop("location", None)

    @cached_property
    def base_location(self):
        return str(settings.PRIVATE_MEDIA_ROOT)

    @cached_property
    def location(self):
        return os.path.abspath(self.base_location)

    @cached_property
    def base_url(self):
        return None

    def url(self, name):
        raise ValueError(
            "Private plan files have no public URL; serve them through the "
            "access-controlled plans file view."
        )


@lru_cache(maxsize=1)
def get_private_storage():
    """Callable used as ``storage=`` on model fields (keeps migrations stable)."""
    return PrivateStorage()


def private_upload_to(instance, filename):
    """Unguessable storage name: ``plans/<model>/<yyyy>/<mm>/<uuid><ext>``.

    The user-supplied file name is never used in the path; the original name is
    kept on the model row where needed.
    """
    ext = os.path.splitext(str(filename))[1].lower()
    if not ext.isalnum() and not (ext.startswith(".") and ext[1:].isalnum()):
        ext = ""
    now = timezone.now()
    model = instance._meta.model_name if instance is not None else "file"
    return f"plans/{model}/{now:%Y}/{now:%m}/{uuid.uuid4().hex}{ext}"
