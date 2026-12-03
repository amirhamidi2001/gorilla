# SEO / performance checklist for gorillagym.ir

Most items are fixed in the code. A few can only be fixed outside the repo —
this file lists them.

## 1. Environment variables (.env on the server)

```
DEBUG=False
DJANGO_ALLOWED_HOSTS=gorillagym.ir,www.gorillagym.ir
CSRF_TRUSTED_ORIGINS=https://gorillagym.ir,https://www.gorillagym.ir

# URL Canonicalization test: redirect www -> non-www from inside Django too
CANONICAL_HOST=gorillagym.ir

# Google Analytics test: your GA4 measurement ID (Admin -> Data streams)
GA_MEASUREMENT_ID=G-XXXXXXXXXX

# Optional: serve /static/ from a CDN pull zone (see section 4)
# STATIC_URL=https://cdn.gorillagym.ir/static/
```

## 2. Web server (nginx)

Use `deploy/nginx.conf`. It enables **HTTP/2**, does the **www -> non-www**
301 redirect, and sets long **Cache-Control** headers on `/static/` and
`/media/` (the "Image Caching" test). The TLS certificate must cover both
`gorillagym.ir` and `www.gorillagym.ir` or the redirect will show a
certificate warning. If you are behind Cloudflare / ArvanCloud, HTTP/2 and
caching are handled by the CDN once the proxy is switched on.

## 3. DNS (SPF + www)

**SPF** — add one TXT record on the apex (`@`) of gorillagym.ir. Pick ONE:

| Situation | TXT value |
|-----------|-----------|
| The site sends mail through Gmail SMTP (current `settings.py`) with a gorillagym.ir address | `v=spf1 include:_spf.google.com ~all` |
| The domain sends no mail at all | `v=spf1 -all` |
| A different provider sends mail | `v=spf1 include:<provider's SPF domain> ~all` |

Only one SPF record may exist per domain. Also add DKIM and DMARC at the same
time (e.g. `_dmarc` TXT = `v=DMARC1; p=none; rua=mailto:you@gorillagym.ir`),
otherwise Gmail/Yahoo may still treat the mail as suspicious.

**www** — make sure `www` has an A/AAAA/CNAME record pointing at the server so
the redirect has something to answer.

## 4. CDN for your own static files (optional but recommended)

Vendor libraries (Bootstrap, jQuery, Swiper, GLightbox, Bootstrap Icons) already
load from jsDelivr with pinned versions + SRI hashes, which satisfies the
"CDN Usage" test. To also serve your own `main.min.css/js` and images from a
CDN, create a pull zone in front of `https://gorillagym.ir/static/` (Cloudflare,
ArvanCloud, bunny.net…) and set `STATIC_URL` to its address.

## 5. Rebuilding minified assets

Edit `main.css`, `main.js`, `validate.js` or `purecounter_vanilla.js`, then run
`scripts/build_assets.sh`, bump the `?v=` in `templates/base.html`, and commit the
generated `*.min.*` files.

## 6. Test-by-test

| Test | Status | Where |
|------|--------|-------|
| Meta description | code | `base.html` (126 chars; per-page overrides) |
| Responsive images | code | imagekit `srcset` specs in `shop/blog/accounts` models, resized static images |
| Image aspect ratio | code | invoice logo no longer squashed; audit found no other distortion |
| Google Analytics | code + **you** | set `GA_MEASUREMENT_ID` |
| CDN usage | code | jsDelivr vendor assets (+ optional `STATIC_URL`) |
| Image caching | **server** | `deploy/nginx.conf` |
| JavaScript minification | code | `*.min.js` + `scripts/build_assets.sh` |
| Render-blocking resources | code | async CSS, removed unused Google Fonts |
| First Contentful Paint | code | inline preloader paints immediately, unused Google Fonts request (~50 font variants) removed |
| URL canonicalization | code + **server** | `CanonicalHostMiddleware` + nginx redirect |
| HTTP/2 | **server** | `deploy/nginx.conf` (or CDN) |
| Structured data | code | JSON-LD: Organization, WebSite, Product, BlogPosting |
| SPF | **DNS** | section 3 |
| ads.txt | code | `/ads.txt` (empty-sellers file) |
