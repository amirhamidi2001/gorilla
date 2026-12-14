# Plans: e-mail and scheduled jobs

All commands are idempotent and print a one-line summary; run them from cron (or a
systemd timer) inside the Django container, e.g.:

    */10 * * * *  python manage.py expire_plan_requests      # cancel unpaid requests past their deadline (T4)
    */10 * * * *  python manage.py close_expired_plans       # close DELIVERED requests past valid_until (T10)
    */5  * * * *  python manage.py send_pending_plan_emails  # queue overdue notices, retry failed e-mails
    30 3 * * *    python manage.py purge_plan_attachments    # delete body photos / blood tests of old terminal requests

`sweep_plan_requests` still runs the first two together.

## E-mail
- Rows are stored in `PlanNotification` (HTML + text) and sent right after the DB commit.
  An SMTP error never affects the request; the row becomes `failed` and is retried by
  `send_pending_plan_emails` (max 5 attempts, then left as `failed` for the admin to see).
- Links use `SITE_BASE_URL`; admin recipients come from `PlanSettings.notify_emails`
  (fallback: active superusers). `EMAIL_TIMEOUT` is 10 seconds.
- Templates: `core/templates/plans/email/<event>.html|.txt`.

## Retention
`purge_plan_attachments` deletes files only for CLOSED/CANCELLED requests, measured from the
moment they became terminal, after `PLANS_ATTACHMENT_RETENTION_DAYS` (default 90).
Options: `--days N`, `--dry-run`. Payment receipts and PDFs are not purged.
