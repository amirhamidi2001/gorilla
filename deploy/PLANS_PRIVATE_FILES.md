# Plans: private file serving and deployment

Sensitive plan files (body photos, blood tests, payment receipts, plan PDFs) are stored in
`PRIVATE_MEDIA_ROOT` (`core/private_media/`), **never** in `MEDIA_ROOT`, and have no public URL.
They are reachable only through Django views under `/plans/files/...`:

| URL | Who |
|-----|-----|
| `/plans/files/<request>/attachments/<id>/` | owner, or staff with `plans.view_planrequestattachment` |
| `/plans/files/<request>/receipts/<id>/` | owner, or staff with `plans.view_paymentreceipt` or `plans.verify_payment` |
| `/plans/files/<request>/versions/<n>/pdf/` | owner, or staff with `plans.view_planversion` (published versions only) |

Anonymous users are redirected to login; other customers (and staff without the permission) get 404.

## How a file is served
- `DEBUG=True` (development): Django streams the file (`FileResponse`).
- `DEBUG=False` (production): Django checks access, then answers with `X-Accel-Redirect:
  <PLANS_X_ACCEL_PREFIX>/<file name>` and an empty body; nginx sends the file from the
  `internal` location. `PLANS_X_ACCEL_PREFIX` defaults to `/protected`; set it to an empty
  value to make Django stream files in production too (works, but uses a worker per download).
- Every response carries `Cache-Control: private, no-store` and `X-Content-Type-Options: nosniff`.

## Required steps on the server
`deploy.sh` is not part of this repository, so these are the requirements, not commands
for your script. Adapt them to however you deploy:

1. **Create the directory** `core/private_media/` (in the container/host path that the Django
   process uses as `BASE_DIR/private_media`). It is git-ignored. It must be writable by the
   user running gunicorn and **readable by the nginx user** (e.g. a shared group,
   directories `0750`, files `0640` - the app already creates them with these modes).
2. **Persist it.** With Docker, mount it as a volume (like `postgres_data`) so it survives
   container rebuilds; `docker-compose.yml` currently has no such volume.
3. **nginx**: deploy the `location /protected/ { internal; alias .../private_media/; }` block
   from `deploy/nginx.conf`. The `alias` must be the real path of `PRIVATE_MEDIA_ROOT` as
   seen by **nginx** (adjust `/srv/gorilla/core/private_media/` if your layout differs) and
   must end with `/`. Then `nginx -t && systemctl reload nginx`.
4. **Environment**: leave `PLANS_X_ACCEL_PREFIX` unset (default `/protected`) or set it to the
   same prefix as the nginx location. `DEBUG` must be `False`.
5. **Do not** add any other `location` or `alias` that exposes `private_media/`, and keep
   `PRIVATE_MEDIA_ROOT` outside `MEDIA_ROOT`.
6. **Backups**: include `private_media/` in backups (receipts are the proof of payment).
7. **Verify after deploy** (use a real request you own):
   - `curl -I https://<host>/protected/plans/...` returns 404 (the location is internal);
   - an anonymous `curl -I https://<host>/plans/files/1/attachments/1/` redirects to login;
   - the owner's browser shows the image/PDF (a 200 with the right content type proves the
     `alias` path is correct; a 404 from nginx there means the alias is wrong).
8. Scheduled jobs (including attachment retention) are listed in `deploy/PLANS_JOBS.md`.
