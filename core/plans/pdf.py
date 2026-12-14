"""PDF of a published plan version (WeasyPrint), cached in private storage.

Generated once per published version (published versions are immutable) and stored
in ``PlanVersion.pdf_file`` under ``PRIVATE_MEDIA_ROOT``. The Vazirmatn font (SIL
OFL) is bundled in the static files and loaded by file path; the ``url_fetcher``
refuses everything except ``data:`` URLs and files inside the plans static dir.
"""

import logging
from pathlib import Path
from urllib.parse import unquote, urlparse

from django.contrib.staticfiles import finders
from django.core.files.base import ContentFile
from django.db import transaction
from django.template.loader import render_to_string
from django.utils import timezone

from plans.models import PlanVersion, VersionStatus
from plans.presentation import version_context

logger = logging.getLogger(__name__)

FONT_FILES = {"regular": "plans/fonts/Vazirmatn-Regular.ttf", "bold": "plans/fonts/Vazirmatn-Bold.ttf"}


class PdfUnavailable(Exception):
    """PDF could not be produced (WeasyPrint/pango missing, font missing, ...)."""


def weasyprint_available():
    try:
        import weasyprint  # noqa: F401
    except Exception:  # noqa: BLE001 - OSError when pango is missing
        return False
    return True


def font_paths():
    """``{"regular": Path, "bold": Path}``; raises ``PdfUnavailable`` if not bundled."""
    paths = {}
    for key, rel in FONT_FILES.items():
        found = finders.find(rel)
        if not found:
            raise PdfUnavailable(f"font file {rel} was not found in the static files")
        paths[key] = Path(found).resolve()
    return paths


def _allowed_roots(paths):
    return {p.parent for p in paths.values()}


def make_url_fetcher(paths):
    """A fetcher that serves only the bundled fonts (and ``data:`` URLs)."""
    from weasyprint import default_url_fetcher

    roots = _allowed_roots(paths)

    def fetcher(url, *args, **kwargs):
        if url.startswith("data:"):
            return default_url_fetcher(url, *args, **kwargs)
        parsed = urlparse(url)
        if parsed.scheme == "file":
            target = Path(unquote(parsed.path)).resolve()
            if target.parent in roots and target.suffix.lower() == ".ttf":
                return default_url_fetcher(url, *args, **kwargs)
        raise ValueError("PDF resource blocked: only bundled fonts may be loaded")

    return fetcher


def render_pdf_bytes(version, *, now=None):
    if not weasyprint_available():
        raise PdfUnavailable("WeasyPrint is not available")
    from weasyprint import HTML

    paths = font_paths()
    req = version.request
    html = render_to_string(
        "plans/pdf/version.html",
        {
            "plan_request": req,
            "snapshot": req.profile_snapshot or {},
            "items": list(req.items.all()),
            "generated_at": now or timezone.now(),
            "font_regular": paths["regular"].as_uri(),
            "font_bold": paths["bold"].as_uri(),
            **version_context(version),
        },
    )
    try:
        return HTML(string=html, url_fetcher=make_url_fetcher(paths)).write_pdf()
    except Exception as exc:  # noqa: BLE001
        logger.exception("PDF rendering failed for version %s", version.pk)
        raise PdfUnavailable(str(exc)) from exc


def ensure_pdf(version, *, now=None):
    """Return the published ``version`` with its cached PDF, generating it once."""
    if version.status != VersionStatus.PUBLISHED:
        raise PdfUnavailable("only published versions have a PDF")
    if version.pdf_file and version.pdf_file.storage.exists(version.pdf_file.name):
        return version
    with transaction.atomic():
        locked = PlanVersion.objects.select_for_update().select_related("request").get(pk=version.pk)
        if locked.pdf_file and locked.pdf_file.storage.exists(locked.pdf_file.name):
            return locked
        data = render_pdf_bytes(locked, now=now)
        name = f"plan-{locked.request.request_number or locked.request_id}-v{locked.number}.pdf"
        locked.pdf_file.save(name, ContentFile(data), save=False)
        # The cached PDF is the only column that may change on a published version.
        locked.save(update_fields=["pdf_file"])
    return locked
