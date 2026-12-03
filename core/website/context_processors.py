"""Template context shared by every page."""

from django.conf import settings


def site_settings(request):
    return {
        "GA_MEASUREMENT_ID": getattr(settings, "GA_MEASUREMENT_ID", ""),
        "SITE_NAME": "فروشگاه اینترنتی مکمل گوریلا",
    }
