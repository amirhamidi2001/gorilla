# Plan PDFs (WeasyPrint)

Plan PDFs are produced by `plans/pdf.py` from `templates/plans/pdf/version.html`.

## System requirements
- **pango + harfbuzz** (Debian/Ubuntu: `libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz-subset0`).
  Without them `import weasyprint` fails; the app then reports "PDF unavailable" to the
  user and the PDF tests are skipped. The dev Dockerfile installs them.
- **Font**: Vazirmatn (SIL OFL 1.1) is bundled in `core/staticfiles/plans/fonts/`
  (license: `OFL.txt`) and loaded with `@font-face` by absolute file path. No system
  Persian font is needed; `fonts-dejavu-core` is only a Latin fallback.
- Optional: `poppler-utils` (`pdftoppm -r 80 -png file.pdf out`) to inspect a PDF visually.

## Security
- `url_fetcher` serves only `data:` URLs and the two bundled `.ttf` files; any other URL
  (http, https, other `file://` paths such as `/etc/passwd`) raises and aborts rendering.
- No `base_url` is passed, so relative URLs cannot resolve against the site.
- PDFs live in `PRIVATE_MEDIA_ROOT` (never `MEDIA_ROOT`) and are downloaded only through
  `plans:version_pdf` (owner, or staff with `plans.view_planversion`).
- A PDF is generated once per published version and cached in `PlanVersion.pdf_file`.
