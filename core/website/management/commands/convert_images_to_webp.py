"""Backfill: convert already-uploaded images to WebP.

New uploads are converted automatically by ``core.fields.WebPImageField``; this
command handles files uploaded *before* that change.

Safe by default
---------------
* The original file is NOT touched or deleted (use ``--delete-originals`` once
  you have verified the result).
* The database path is switched to the new ``.webp`` file with a queryset
  ``update()``, so ``save()`` signals and ``auto_now`` fields (``updated_at``)
  are not triggered.
* It is idempotent: rows that already point at ``.webp`` are skipped, so you can
  re-run it, or run it in batches with ``--limit``.
* Rows whose file is missing on disk are reported and left unchanged.

Examples
--------
    python manage.py convert_images_to_webp --dry-run
    python manage.py convert_images_to_webp
    python manage.py convert_images_to_webp --model shop.Product --limit 200
    python manage.py convert_images_to_webp --delete-originals
"""

import os

from django.core.management.base import BaseCommand, CommandError
from django.db import models
from PIL import Image

from core.fields import delete_file_if_unreferenced, iter_file_fields
from core.imaging import ImageConversionError, convert_to_webp


def _is_image_field(field):
    return isinstance(field, models.ImageField)


class Command(BaseCommand):
    help = "Convert already-uploaded non-WebP images to WebP and update the database."

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Report what would change without writing files or touching the database.",
        )
        parser.add_argument(
            "--delete-originals",
            action="store_true",
            help="After a row is switched to .webp, delete the old file (and its "
            "thumbnail cache) if no other row still references it.",
        )
        parser.add_argument(
            "--model",
            action="append",
            default=[],
            metavar="app_label.ModelName",
            help="Limit to one model (repeatable). Default: every model with an ImageField.",
        )
        parser.add_argument(
            "--quality",
            type=int,
            default=None,
            help="WebP quality (default: IMAGE_WEBP_QUALITY).",
        )
        parser.add_argument(
            "--limit",
            type=int,
            default=0,
            help="Stop after converting this many files (0 = no limit).",
        )

    def handle(self, *args, **opts):
        dry = opts["dry_run"]
        wanted = {m.lower() for m in opts["model"]}
        stats = dict(converted=0, skipped_webp=0, missing=0, failed=0, deleted=0)
        done = (
            {}
        )  # old file name -> new file name (rows sharing one file reuse the same .webp)
        limit = opts["limit"]

        targets = [
            (model, field)
            for model, field in iter_file_fields()
            if _is_image_field(field)
            and (not wanted or model._meta.label_lower in wanted)
        ]
        if wanted:
            unknown = wanted - {m._meta.label_lower for m, _ in targets}
            if unknown:
                raise CommandError(
                    f"No image fields found for: {', '.join(sorted(unknown))}"
                )

        self.stdout.write(
            f"{'[DRY RUN] ' if dry else ''}Scanning {len(targets)} image field(s)..."
        )

        for model, field in targets:
            label = f"{model._meta.label}.{field.name}"
            storage = field.storage
            qs = model._default_manager.exclude(**{field.name: ""}).exclude(
                **{f"{field.name}__isnull": True}
            )
            for pk, old in qs.values_list("pk", field.attname).iterator():
                if limit and stats["converted"] >= limit:
                    break
                if not old or old.lower().endswith(".webp"):
                    stats["skipped_webp"] += 1
                    continue

                if old in done:
                    new = done[old]
                else:
                    if not storage.exists(old):
                        stats["missing"] += 1
                        self.stderr.write(f"  MISSING  {label} pk={pk}: {old}")
                        continue
                    if dry:
                        new = os.path.splitext(old)[0] + ".webp"
                    else:
                        try:
                            with storage.open(old, "rb") as fh:
                                converted = convert_to_webp(
                                    fh, name=old, quality=opts["quality"]
                                )
                            new = storage.save(
                                os.path.splitext(old)[0] + ".webp", converted
                            )
                        except (
                            ImageConversionError,
                            OSError,
                            Image.UnidentifiedImageError,
                        ) as exc:
                            stats["failed"] += 1
                            self.stderr.write(
                                f"  FAILED   {label} pk={pk}: {old} ({exc})"
                            )
                            continue
                    done[old] = new

                self.stdout.write(
                    f"  {'WOULD CONVERT' if dry else 'CONVERTED':13} {label} pk={pk}: {old} -> {new}"
                )
                stats["converted"] += 1
                if dry:
                    continue

                model._default_manager.filter(pk=pk).update(**{field.attname: new})

                if opts["delete_originals"] and delete_file_if_unreferenced(
                    storage, old
                ):
                    stats["deleted"] += 1
                    self.stdout.write(f"    deleted original {old}")

        self.stdout.write(
            self.style.SUCCESS(
                f"{'[DRY RUN] ' if dry else ''}Done. converted={stats['converted']} "
                f"already_webp={stats['skipped_webp']} missing={stats['missing']} "
                f"failed={stats['failed']} originals_deleted={stats['deleted']}"
            )
        )
        if stats["missing"] or stats["failed"]:
            self.stdout.write(
                self.style.WARNING("Some rows were not converted - see messages above.")
            )
