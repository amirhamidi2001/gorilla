"""Helpers that render schema.org JSON-LD structured data."""

import json

from django import template
from django.utils.html import strip_tags
from django.utils.safestring import mark_safe

register = template.Library()

SITE_NAME = "فروشگاه اینترنتی مکمل گوریلا"


def _dump(data):
    """Serialise to JSON that is safe inside a <script> element."""
    text = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    text = text.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    return mark_safe(f'<script type="application/ld+json">{text}</script>')


def _abs(request, url):
    return request.build_absolute_uri(url) if url else None


def _author_name(user):
    """Best available display name (the custom User keeps names on its Profile)."""
    try:
        profile = user.user_profile
        name = f"{profile.first_name} {profile.last_name}".strip()
    except Exception:
        name = ""
    return name or str(user)


def _clean(value, limit=300):
    return " ".join(strip_tags(value or "").split())[:limit]


@register.simple_tag(takes_context=True)
def jsonld_site(context):
    """Organization + WebSite (with sitelinks search box) for every page."""
    request = context["request"]
    root = request.build_absolute_uri("/")
    graph = [
        {
            "@type": "Organization",
            "@id": root + "#organization",
            "name": SITE_NAME,
            "alternateName": "Gorilla",
            "url": root,
            "logo": _abs(request, "/static/assets/img/apple-touch-icon.png"),
            "telephone": "+989334746000",
            "sameAs": [
                "https://www.instagram.com/gorillashop",
                "https://t.me/sasan_ghobadi",
            ],
            "address": {
                "@type": "PostalAddress",
                "addressCountry": "IR",
                "addressRegion": "تهران",
                "addressLocality": "پاکدشت",
            },
        },
        {
            "@type": "WebSite",
            "@id": root + "#website",
            "url": root,
            "name": SITE_NAME,
            "inLanguage": "fa-IR",
            "publisher": {"@id": root + "#organization"},
            "potentialAction": {
                "@type": "SearchAction",
                "target": root + "shop/?q={search_term_string}",
                "query-input": "required name=search_term_string",
            },
        },
    ]
    return _dump({"@context": "https://schema.org", "@graph": graph})


@register.simple_tag(takes_context=True)
def jsonld_product(context, product):
    request = context["request"]
    data = {
        "@context": "https://schema.org",
        "@type": "Product",
        "name": product.name,
        "description": _clean(product.breif_description or product.description)
        or product.name,
        "sku": str(product.pk),
        "url": _abs(request, product.get_absolute_url()),
        "offers": {
            "@type": "Offer",
            "url": _abs(request, product.get_absolute_url()),
            "priceCurrency": "IRR",
            "price": str(
                product.get_price() * 10
            ),  # site prices are Toman; schema.org wants Rial
            "availability": (
                "https://schema.org/InStock"
                if product.in_stock and product.available
                else "https://schema.org/OutOfStock"
            ),
            "itemCondition": "https://schema.org/NewCondition",
        },
    }
    if product.image:
        data["image"] = [_abs(request, product.image.url)]
    if product.brand:
        data["brand"] = {"@type": "Brand", "name": product.brand.name}
    return _dump(data)


@register.simple_tag(takes_context=True)
def jsonld_post(context, post):
    request = context["request"]
    when = post.published_at or post.created_at
    data = {
        "@context": "https://schema.org",
        "@type": "BlogPosting",
        "headline": post.title[:110],
        "description": _clean(post.content, 160),
        "url": _abs(request, post.get_absolute_url()),
        "mainEntityOfPage": _abs(request, post.get_absolute_url()),
        "datePublished": when.isoformat(),
        "dateModified": post.updated_at.isoformat(),
        "inLanguage": "fa-IR",
        "author": {
            "@type": "Person",
            "name": _author_name(post.author),
        },
        "publisher": {"@type": "Organization", "name": SITE_NAME},
    }
    if post.image:
        data["image"] = [_abs(request, post.image.url)]
    return _dump(data)
