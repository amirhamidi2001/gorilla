# Plans module (training / nutrition / supplement-drug plans): handover

Branch `feature/plans-module`. App `plans` (namespace `plans`, prefix `/plans/`); admin screens live
in `admin_panel` (`views/plans.py`, `plan_editor.py`, `plan_library.py`, `plan_settings.py`).
Companion documents: `PLANS_JOBS.md` (cron + e-mail), `PLANS_PRIVATE_FILES.md` (private files +
nginx), `PLANS_PDF.md` (WeasyPrint).

## 1. How it works
A customer picks one or more plan types, fills a health/fitness profile (+ optional photos and
blood tests), accepts the terms, and pays by card-to-card transfer. The admin verifies the receipt,
writes the plan(s) in the editor, and delivers. The customer gets a web view + PDF, one free
revision, and four weeks of validity. Price and commercial terms are copied onto the request and
frozen when payment instructions are issued.

## 2. Models (`plans/models/`)
| Group | Models |
|-------|--------|
| Configuration | `PlanSettings` (singleton, pk=1), `PlanPrice` (one row per plan type), `PlanHoliday` |
| Customer data | `ClientProfile` (health data), `PlanRequestAttachment` (body photos, blood tests; per request) |
| Request | `PlanRequest`, `PlanRequestItem`, `PaymentReceipt`, `PlanStatusLog`, `PlanNotification` (e-mail outbox) |
| Delivered content | `PlanVersion`; `TrainingPlan`, `TrainingDay`, `TrainingDayExercise`; `NutritionPlan`, `NutritionDay`, `NutritionMeal`; `SupplementPlan`, `SupplementLine` |
| Library | `ExerciseCategory`, `Exercise` |

One migration (`plans/0001_initial`); no migration was added to any existing app.
`request_number` = `PLN{yymmdd}{pk:05d}`. Published versions are immutable (only the cached
`pdf_file` may be set later). Drug lines can never link to a shop product.

## 3. Statuses and transitions
`submitted → awaiting_payment → awaiting_verification → in_progress → delivered ⇄ revision_requested → closed`,
or `cancelled` (with `refund_state` none / pending / completed).

| | Transition | Who |
|--|-----------|-----|
| T1 | submitted → awaiting_payment | customer (needs active item, complete profile, accepted terms, free capacity) |
| T2 | submitted → cancelled | customer / system |
| T3 | awaiting_payment → awaiting_verification | customer uploads receipt before the deadline |
| T4 | awaiting_payment → cancelled | customer / system (deadline expiry) |
| T5 | awaiting_verification → in_progress | admin, `verify_payment` (creates draft v1, sets `due_at`) |
| T6 | awaiting_verification → awaiting_payment | admin, `verify_payment`, reason required |
| T7 / T9 | in_progress / revision_requested → delivered | admin; completeness check; T9 keeps `valid_until` |
| T8 | delivered → revision_requested | customer, within validity, free revision left |
| T10 | delivered → closed | system after `valid_until` (never during a revision) or admin |
| T11 | awaiting_verification / in_progress / revision_requested → cancelled | admin, `cancel_request`, reason required |
| T12 | delivered → cancelled | superuser, reason required |

`mark_refunded` (permission `refund_request`, reference required) is not a transition. Every status
change goes through `plans.services.state_machine.transition()` (row lock, idempotent) and writes a
`PlanStatusLog` row; superuser `force` is logged with `is_forced=True` and keeps `refund_state` consistent.
Capacity (default 10) counts awaiting_payment (deadline not expired) + awaiting_verification +
in_progress + revision_requested and is checked only at T1.

## 4. Configuration
Edited by the admin in the panel (`/management/plans/prices/`, `/management/plans/settings/`, `/management/plans/holidays/`):
prices (seeded as **0 and inactive**), validity weeks, free revisions, SLA business days, revision
SLA, max concurrent, payment window hours, **card number + holder**, **notify e-mails**, working weekdays
(default Saturday–Wednesday), holidays.

Environment / `settings.py`:
| Name | Default | Purpose |
|------|---------|---------|
| `SITE_BASE_URL` | `https://$CANONICAL_HOST` or `http://localhost:8000` | links in e-mails |
| `PLANS_ATTACHMENT_RETENTION_DAYS` | 90 | purge of photos/blood tests after a request is terminal |
| `PLANS_X_ACCEL_PREFIX` | `/protected` | internal nginx location (used only when `DEBUG=False`) |
| `PRIVATE_MEDIA_ROOT` | `core/private_media/` | sensitive files, outside `MEDIA_ROOT` |
| `EMAIL_TIMEOUT` | 10 | SMTP timeout (fixed in settings) |
The global `TIME_ZONE` is untouched; business days use `Asia/Tehran` internally.

## 5. Permissions
Custom: `verify_payment`, `cancel_request`, `refund_request`, `force_status`, `manage_library`,
`view_clientprofile` (+ default view/change). `PLAN_PERMS` is part of the **Admin** role; the
**Viewer** role gets only the non-sensitive view permissions (no health data, photos, blood tests,
receipts or e-mail bodies). `force_status` is intentionally in no role: superuser only.
**After deploying, run `python manage.py setup_admin_roles`** so existing roles receive the new permissions.

## 6. Scheduled jobs (see `PLANS_JOBS.md`)
`expire_plan_requests`, `close_expired_plans`, `send_pending_plan_emails`, `purge_plan_attachments`
(and `sweep_plan_requests` = the first two). All idempotent. Without cron, unpaid requests stay
`awaiting_payment` forever (they stop counting toward capacity after their deadline, but are never
cancelled), delivered plans are never closed, failed e-mails are not retried and old attachments are not purged.

## 7. Infrastructure requirements
- **nginx**: `location /protected/ { internal; alias <PRIVATE_MEDIA_ROOT>/; }` (in `deploy/nginx.conf`).
  Without it, files return 404 in production. Details and a verification checklist: `PLANS_PRIVATE_FILES.md`.
- **Private directory** `core/private_media/`: writable by gunicorn, readable by nginx, persisted
  (Docker volume - `docker-compose.yml` has none today) and backed up.
- **Docker/system**: pango + harfbuzz for WeasyPrint (dev Dockerfile updated; the production image
  needs the same). The Vazirmatn font is bundled (`staticfiles/plans/fonts/`, OFL license).
- `deploy.sh` is not in the repository; add: `migrate`, `collectstatic`, `setup_admin_roles`,
  optionally `seed_plans` (creates the 3 price rows at 0/inactive and a sample exercise library;
  safe to re-run), cron entries, nginx reload.

## 8. Go-live checklist
1. Deploy code, `migrate`, `collectstatic`, `setup_admin_roles`, `seed_plans`.
2. Admin panel: set **prices and activate** each plan type, **card number and holder**, **notify e-mails**,
   terms, and the **holiday calendar** (Iranian holidays are manual).
3. Set `SITE_BASE_URL`, SMTP credentials, `DEBUG=False`; deploy the nginx block; create `private_media/`.
4. Install the four cron jobs.
5. Smoke test with a real request end to end: submit → pay → verify → deliver → PDF → revision → refund path;
   confirm `curl -I /protected/...` is 404 and anonymous `/plans/files/...` redirects to login.

## 9. Verification performed (Phase 12)
- Full suite: **794 tests, OK, 0 skipped** (PostgreSQL 16, WeasyPrint 67 with pango present).
- `makemigrations --check`: no changes. `check --deploy` with `DEBUG=False`: only `security.W009`
  (the short throw-away `SECRET_KEY` of the sandbox `.env`; production must use a long random key).
- Heuristic audit: no `plans` reference in `order/`, `cart/`, `shop/`, `accounts/models.py`,
  `core/fields.py`, `core/imaging.py`; `PlanRequest.status` is written only in `state_machine.py`;
  `plans` never calls `log_admin_action`.

## 10. Open risks (not fixed here)
1. **Duplicate, hard-coded card number in `order/views.py`** (`"bank_card_number": ...`, line ~80).
   The shop checkout shows a literal number, the plans module reads `PlanSettings`. Two sources of
   truth: changing the card in the plans admin does not change the shop and vice versa, and a card
   number is committed in git. `order/` is protected in this task. Recommended follow-up: make the
   shop read the same setting (or its own setting) and remove the literal.
2. **Existing `Order` receipts are publicly served.** `Order.payment_receipt` uses
   `upload_to="payment_receipts/%Y/%m/%d/"` under `MEDIA_ROOT`, and nginx serves `/media/` without
   authentication (and Django does too in development). Anyone who learns a URL can open a customer's
   payment receipt. The plans module does not have this problem (private storage + access-checked views).
   Recommended follow-up: move order receipts to private storage with a data migration, or at least restrict
   `/media/payment_receipts/` in nginx and serve through a view.
3. **Legal review of drug content.** The admin (a non-physician coach) can prescribe `kind=drug` lines.
   Safeguards are only technical (admin-only authoring, never sold in the shop, fixed warnings, under-18
   flag, mandatory medical-conditions answer, status log). Whether this is lawful, and what disclaimers and
   consent text are required, needs legal sign-off before launch.
4. **Health data retention.** Only attachments are purged automatically. `ClientProfile`, the profile
   snapshot, receipts and PDFs are kept indefinitely; there is no customer-facing deletion/export flow.
   Decide the policy (and privacy-policy text) before launch.
5. **Refunds are manual.** The module records `refund_state` and a reference; money is returned by hand.
6. **Not verifiable in the sandbox:** real SMTP delivery, nginx `X-Accel-Redirect` behaviour, the production
   image build (apt package names for pango on the real base image), and the cron installation.
7. **Operational:** seeded prices are 0 and inactive, so the feature is invisible/unusable until configured;
   holidays must be maintained by hand; there is no rate limiting on uploads beyond size/count limits.
8. Tests require PostgreSQL (some use row locks / constraints); they will not run on SQLite.
