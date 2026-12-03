"""Middleware for the website app."""

from django.conf import settings
from django.http import HttpResponsePermanentRedirect


class CanonicalHostMiddleware:
    """Redirect every request to the host named in ``settings.CANONICAL_HOST``.

    Keeps ``https://www.example.com/`` and ``https://example.com/`` from being
    treated as two different websites. Disabled when CANONICAL_HOST is empty
    (the default), so local development is unaffected.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        canonical = getattr(settings, "CANONICAL_HOST", "")
        if canonical and request.method in ("GET", "HEAD"):
            host = request.get_host().split(":")[0].lower()
            if host != canonical.lower():
                scheme = "https" if request.is_secure() else "http"
                return HttpResponsePermanentRedirect(
                    f"{scheme}://{canonical}{request.get_full_path()}"
                )
        return self.get_response(request)
