# Automatic WebP conversion for uploaded images

Every image saved through a model `ImageField` is converted to `.webp` before it
reaches `MEDIA_ROOT`. Accepted inputs (case-insensitive): `.png .jpg .jpeg .bmp
.tif .tiff .gif .heic .heif .webp`.

## How it works

| Piece | File |
|---|---|
| Converter (modes, alpha, EXIF, GIF animation, HEIC, strict decoding) | `core/core/imaging.py` |
| `WebPImageField` (converts in `FieldFile.save()`, cleans up replaced files) | `core/core/fields.py` |
| imagekit backend that doesn't 500 on a missing source file | `core/core/imagekit_backends.py` |
| Backfill for existing uploads | `python manage.py convert_images_to_webp` |

Because the conversion is in the field, **all** upload paths are covered: Django
admin (+ inlines), the custom `/management/` panel, user dashboard, checkout,
the shell, seeders. The original upload is never written to disk.

| Model.field | Notes |
|---|---|
| `shop.Product.image`, `.hologram` | |
| `shop.ProductImage.image` | still 800x800 crop, quality 90 (was JPEG) |
| `shop.Brand.logo` | |
| `blog.Post.image` | `Post.video` is a video `FileField` and is left alone |
| `accounts.Profile.image` | |
| `order.Order.payment_receipt` | quality 90; a replaced receipt is **kept** (payment evidence) |

## Install

```bash
pip install -r requirements.txt        # adds pillow-heif==1.8.1
```

System dependencies: **none** on Linux (x86_64/arm64, glibc and musl), macOS and
Windows - the `pillow-heif` wheels bundle libheif/libde265/x265. Only if pip has
to *compile* it (unusual platforms, e.g. 32-bit ARM) you need
`apt install libheif-dev libde265-dev libx265-dev` (Debian/Ubuntu) or
`apk add libheif-dev` (Alpine). The existing `python:3.10` Docker image needs no change.

## Migrations

```bash
python manage.py migrate
```
Four `AlterField` migrations (accounts 0003, blog 0004, order 0003, shop 0007).
They only record the new field class - no data is read or rewritten. Check on
your database first if you like: `python manage.py sqlmigrate shop 0007`.

## Backfill existing uploads (non-destructive)

```bash
python manage.py convert_images_to_webp --dry-run          # 1. see what would change
python manage.py convert_images_to_webp                    # 2. convert; originals stay
# 3. browse the site, check images
python manage.py convert_images_to_webp --delete-originals # 4. optional: remove old files
```
Options: `--model shop.Product` (repeatable), `--limit N`, `--quality 85`.
Safe to re-run (rows already `.webp` are skipped). Rows whose file is missing are
reported and left unchanged. Uses `update()` so `updated_at` is not touched.
**Back up `media/` and the database before step 4.**

## Settings (all optional, via `.env`)

```
IMAGE_WEBP_QUALITY=85        # 1-100
IMAGE_MAX_DIMENSION=0        # cap on the longest edge in px, 0 = no cap
IMAGE_DELETE_REPLACED=True   # delete the old file when an image is replaced
```

## Manual test plan

1. **Admin, HEIC**: `/admin/shop/product/add/` -> upload `photo.HEIC` as Image, a
   transparent `.PNG` as Hologram, a `.JPG` in the gallery inline -> save. In the
   change page the files are `*.webp`; `ls media/products media/holograms` shows no
   `.heic/.png/.jpg`.
2. **Admin replace**: edit that product, upload a `.bmp` as Image -> old `.webp`
   disappears from `media/products/`, new one is there.
3. **Custom panel**: `/management/products/create/` and `/management/blog/posts/create/`
   with a `.tiff` / `.gif`.
4. **User avatar**: log in -> `/dashboard/settings/` -> upload an iPhone `.HEIC`.
   Avatar shows in the dashboard header and on blog comments.
5. **Checkout receipt**: add to cart -> checkout -> upload a `.png` receipt -> order
   confirmation / admin order page show `.webp`.
6. **Rejections**: upload an `.svg`, a `.pdf`, or a renamed text file -> form error,
   nothing saved.
7. `python manage.py test` (88 tests, includes every format and the flows above).

## Behaviour notes

* EXIF orientation is applied to the pixels; EXIF itself (e.g. GPS) is dropped.
* Transparency is kept (PNG/GIF/palette/LA -> RGBA WebP). Animated GIF -> animated WebP.
* Files that are already real WebP are stored as-is (no re-encode). A PNG renamed
  `.webp` is still converted.
* Truncated/corrupt uploads are rejected. NB: `weasyprint` (PDF invoices) turns on
  Pillow's `LOAD_TRUNCATED_IMAGES` process-wide; the converter overrides that while
  decoding and restores it afterwards.
* Browsers other than Safari can't preview a HEIC locally; the checkout preview
  simply hides itself, the server-side conversion is unaffected.
* Existing imagekit thumbnails regenerate automatically after a backfill (the cache
  key follows the file name). Old thumbnails are removed with `--delete-originals`.
