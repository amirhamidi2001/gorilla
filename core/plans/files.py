"""Streaming of private plan files.

Files live in ``PRIVATE_MEDIA_ROOT`` and have no public URL. Views check access
first (owner, or staff with the matching permission) and then call
``private_file_response()``, which streams the file with ``FileResponse`` when
``DEBUG`` is on (development) and hands it to nginx via ``X-Accel-Redirect`` otherwise
(production). The internal nginx location is ``PLANS_X_ACCEL_PREFIX`` (default
``/protected``, see ``deploy/nginx.conf``); an empty prefix forces streaming by Django.
"""

import mimetypes

from django.conf import settings
from django.http import FileResponse, Http404, HttpResponse


def _content_type(name):
    guessed, _enc = mimetypes.guess_type(name)
    if guessed:
        return guessed
    return "application/octet-stream"


def private_file_response(fieldfile, *, filename, download=False):
    """Response for a stored private file; 404 when the file is gone (e.g. purged)."""
    if not fieldfile or not fieldfile.name:
        raise Http404
    storage = fieldfile.storage
    if not storage.exists(fieldfile.name):
        raise Http404
    content_type = _content_type(fieldfile.name)
    disposition = "attachment" if download else "inline"

    prefix = getattr(settings, "PLANS_X_ACCEL_PREFIX", "")
    if prefix and not settings.DEBUG:
        response = HttpResponse(content_type=content_type)
        response["X-Accel-Redirect"] = f"{prefix.rstrip('/')}/{fieldfile.name.lstrip('/')}"
    else:
        response = FileResponse(storage.open(fieldfile.name, "rb"), content_type=content_type)
    response["Content-Disposition"] = f'{disposition}; filename="{filename}"'
    # Sensitive: never cached by browsers or proxies, never content-sniffed.
    response["Cache-Control"] = "private, no-store"
    response["X-Content-Type-Options"] = "nosniff"
    return response
