# Plan: Bale Message Sender → Web Panel + Docker

Status: **approved 2026-07-22.** Plan of record for the frontend + containerized deploy.
Update this file as decisions change; it is the single source of truth for scope.

## Confirmed decisions

| Area | Decision |
| --- | --- |
| Frontend | React SPA (TypeScript, Vite) talking to a JSON API + SSE |
| Backend | FastAPI (uvicorn), Python — wraps the existing `core/` logic |
| Jobs & state | In-process background worker (thread), **one active run at a time**; SQLite for all state |
| Auth | Single shared login (username + hashed password, server-side session cookie, logout) |
| Archives | ZIP-first (native), RAR optional via bundled `unar`/`unrar` in the image |
| Deploy | Single Docker container, multi-stage build, persistent volume |

### Assumed defaults (confirmed)

1. Single bot / one API key at a time (no multi-bot).
2. Specialized-mode duplicates: **keep both** rows (dedup is off by design in this mode).
3. Test numbers in specialized mode receive the **first real row's** rendered payload.
4. Reports download as **`.xlsx`** primarily, CSV secondary.
5. PII retention: uploaded lists/archives auto-purge after a configurable window (default 30 days); runs/reports kept.
6. No scheduling of future sends — send is on-demand.

## Architecture

```
Docker container (single, multi-stage build)
  React SPA (built static)  ──HTTP/JSON + SSE──▶  FastAPI (uvicorn)
                                                    ├─ auth (session cookie, single shared login)
                                                    ├─ REST API (settings, uploads, lists, runs, reports)
                                                    ├─ SSE (live progress + logs per run)
                                                    └─ in-process worker (background thread, 1 active run)
                                                          └─ reuses core/: recipients, client, campaign
  Persistent volume:  app.db (SQLite)  ·  uploads/  ·  logs/
```

### Repo restructure (lift existing code, don't rewrite)

```
src/bale_message_sender/
  core/          moved: recipients.py, client.py, campaign.py, config.py
  web/           new:   FastAPI app, api routes, auth, worker, db models
frontend/        new:   React + TypeScript (Vite)
run.py           CLI stays as a thin wrapper over core/ (must not regress)
Dockerfile, docker-compose.yml
```

The CLI keeps working throughout — the web layer wraps the same `core/`, so the existing
send path is never broken while the panel is built.

## What carries over from today's code

- `recipients.py` — Excel load, phone normalization (Persian digits, `09…`/`+98…` → `989…`),
  multi-phone-column, dedup + per-row warnings. Reusable almost as-is.
- `campaign.py` — `Message` with `$placeholder` templating via `Template.safe_substitute`.
  The specialized text/link feature is largely this already. `Ledger` (resume) concept moves into SQLite.
- `client.py` — throttled, retrying Bale client. **Change needed:** add a filename→`file_id`
  upload cache so per-recipient files upload once and are reused (today it uploads one file for everyone).
- The ledger already carries structured errors: `code:17` = "phone number is not bale user"
  (don't retry), `code:21` = "you reached the maximum number of contacts" (retry). Retry-by-error maps onto these.

## Data model (SQLite)

- `settings` — key/value: `bot_id`, `api_key` (encrypted at rest), `base_url`, `send_rate`, `retries`, `retry_delay`, `timeout`.
- `test_numbers` — panel-managed test list (replaces `BALE_TEST_NUMBERS`).
- `users` — `username`, `password_hash` (one row for the shared login).
- `lists` — saved resolved recipient set: `name`, `mode` (standard/specialized), `column_spec` (JSON), `created_at`. Powers "reuse last list."
- `list_rows` — `list_id`, `phone`, `fields` (JSON: text/link/image/file column values), `source`.
- `runs` — `list_id`, `mode`, `message` (JSON: text, shared-attachment ref, per-column mapping), `status` (draft→dry_run→testing→running→paused→done/failed), timestamps, `parent_run_id` (retries).
- `run_results` — the ledger, per run: `run_id`, `phone`, `status` (sent/failed/skipped), `error_code`, `error_desc`, `message_id`, `file_used`, `at`. Makes retry-by-error and reports pure SQL.
- `run_events` — persisted log stream: `run_id`, `ts`, `level`, `message`. Nothing is lost: every warning/log written here **and** to a per-run file **and** pushed to SSE.
- `assets` — uploaded files (excels, shared image, archives, extracted files): `kind`, `original_name`, `stored_path`.

## Feature → design mapping

- **Multi-excel upload + dedup.** Upload N excels → map each file's columns → merge into one list.
  Standard: dedup across all (existing logic). Specialized: dedup skipped; duplicate numbers kept, warned.
- **Column typing after each upload.** Backend returns columns + sample values; user tags each:
  `phone` (repeatable), `text`, `link`, `image`, `file`, `ignore`. `text`/`link` → `$columnname` placeholders.
  `image`/`file` hold filenames resolved against an archive.
- **Compose box.** Message text with a `$column` placeholder picker, a shared image/file attachment, links (URLs are text, substitutable via `$link`).
- **Specialized (mail-merge) mode.**
  - Each `image`/`file` column → one uploaded ZIP/RAR bundle (auto-matched by name, e.g. `کارنامه` column → `کارنامه.zip`; overridable). Multiple file columns → multiple bundles.
  - **Pre-flight validation:** every referenced filename must exist in its bundle; missing files reported, run blocked until fixed.
  - Filename→`file_id` upload cache (client change above).
  - **Per-recipient preview:** render first few rows fully (text + resolved file) before executing.
- **Test numbers in the panel.** Managed in Settings (DB). Same sanity flow on execute. Specialized mode → first real row's rendered payload.
- **Retry by error type.** From a finished run, report breaks down by `error_code`; user ticks codes to retry → child run over just those numbers with the same message. Default: `17` off, `21` on.
- **Report per run.** Totals + error-code breakdown + failed-number list with reasons; download `.xlsx`/CSV. From `run_results`.
- **Reuse last list.** Pick a saved `list` for a new message without re-uploading.
- **Live progress + logs.** SSE per run streams progress + every log line; reconnect replays from `run_events`.
- **API key + auth.** API key in Settings (encrypted). Single shared login, hashed password, session cookie.

## Safety flow (preserved, first-class in UI)

Every run walks **Dry-run → Test numbers → Execute**, as explicit steps, with the recipient-count
confirmation before the real batch. One active run at a time (a running send holds a lock) to avoid
two campaigns fighting the bot's contact limit.

## Docker

Multi-stage: (1) Node builds the React bundle → (2) Python slim installs deps via `uv`, copies built
static assets, includes `unar`/`unrar` for RAR, runs `uvicorn`. Non-root user, healthcheck,
secret/session+encryption key via env, volume for `app.db` + `uploads/` + `logs/`. `docker-compose.yml` for one-command run.

## Build phases

- **Phase 0** — ✅ done. Scaffold: restructure into `core/`, FastAPI app, SQLite + migrations, settings, single-login auth, Docker skeleton. CLI still works.
- **Phase 1** — ✅ done. Standard mode end-to-end in UI: multi-excel upload, column mapping, merge+dedup, compose (text + shared image), dry-run→test→execute, live progress, results, report.
  - Live progress uses 1s client-side polling of `GET /runs/{id}` + `GET /runs/{id}/events?since=` rather than SSE — same persisted-events guarantee, simpler and more robust behind proxies/tests. Revisit only if polling proves too coarse.
  - "Report" here is the in-UI results view (counts + failed list); a downloadable file is still Phase 3 ("downloadable reports").
  - Reuse-last-list is still Phase 3 — deliberately not stubbed in Phase 1's UI.
- **Phase 2** — ✅ done. Specialized mode: per-column types, ZIP/RAR bundles, filename→file_id cache, pre-flight validation, per-recipient preview.
  - Column types simplified to one "attachment" type rather than separate image/file — Bale's `send_message` only ever takes one `file_id`, no type distinction, so splitting them would be a fake distinction with no behavioral difference.
  - One attachment column per run, by construction (Bale sends one file per message). A list can register several attachment columns from upload; Compose picks exactly one plus its matching bundle. Multiple attachment columns → separate runs, not a multi-file message.
  - `core.campaign.Message` gained `attachment_resolver` (per-recipient) alongside the existing fixed `attachment`, and its upload cache moved from a single `_file_id` to a path-keyed `_file_ids` dict — a strict generalization, existing CLI/standard-mode behavior and tests unchanged (verified: same 6 core tests pass unmodified).
  - The upload cache is scoped per network operation (one dry-run/test/execute call), not across a run's whole lifecycle — test-send and execute build fresh `Message` instances, so a file shared by two recipients uploads once per call, not once ever. Confirmed by test.
  - RAR support (`unar`, bundled since Phase 0's Dockerfile) is structurally verified — binary present in the image, code path exercised for the "not installed" error locally — but not exercised against a real `.rar` fixture; no `rar`-creation tool was available to generate one. ZIP is fully tested (unit + browser + Docker) and remains the documented primary format.
- **Phase 3** — ✅ done. Retry-by-error, reuse-last-list, downloadable reports, log retention.
  - Retry scopes a *new* run to the failed phones matching chosen error codes, rather than mutating/resending the original run — `runs.parent_run_id` + `retry_error_codes` filter `message_builder.load_run_recipients`, so a retry gets its own full dry-run→test→execute cycle and its own report, chained back to its parent for context. No new `list_rows` are created; the retry just reads a subset of the original list.
  - Error codes/descriptions are parsed once, at write time, from the `BaleError` message text (`web.ledger.parse_bale_error`) and stored on `run_results` (`error_code`, `error_description`) — makes the error-summary endpoint a plain SQL group-by instead of re-parsing on every read. Only the 400-with-`error_data` shape carries a code; network/other failures correctly get `(None, None)`, shown in the UI as "unknown error" with retry disabled (nothing to scope a retry to).
  - Default retry selection: code 17 ("not a Bale user") unchecked, everything else checked — confirmed in a real browser run against a stub Bale server that returns both codes.
  - "Log retention" landed as: runs/results/events are kept indefinitely (no auto-purge — that's deliberate, not an oversight) plus a downloadable `.txt` log and `.xlsx`/`.csv` report per run, so a run's record can be archived outside the panel too. Uploaded-asset purging (the actual PII retention concern) is still Phase 4.
  - Verified: 15 new backend tests (error parsing/grouping, retry scoping and validation, report/log downloads and their auth) plus the full suite (55 passed, ruff clean); a real browser walkthrough against a local stub Bale API — real execute producing one success and two distinct failure codes, error-summary grouping, default checkbox state, and a retry correctly scoped to exactly the selected code's one recipient; and a Docker rebuild confirming the new endpoints are routed and auth-gated.
- **Phase 4** — ✅ done. Hardening: PII retention/cleanup, secret handling, docs, tests.
  - Asset retention (the actual PII purge, deferred from Phase 3): `WebConfig.asset_retention_days`
    (`BALE_ASSET_RETENTION_DAYS`, default 30) plus `web/retention.py` — a daemon thread runs
    `purge_expired_assets` once at startup and then hourly, deleting `Asset` rows whose `created_at`
    is past the window along with their underlying file (excel/attachment) or directory (bundle).
    Purely time-based, independent of whether a run referencing the asset has finished — the default
    window is far longer than any normal campaign, and lists/runs/results already hold their own copy
    of everything they need (phone numbers and fields in `list_rows`, results in `run_results`), so a
    purged asset doesn't break anything already sent or reported. `0` disables purging entirely.
  - Secret hardening: audited for accidental secret logging (none found — `grep` for
    `password|api_key|secret` near every `logger.*` call in `web/`); added `BALE_COOKIE_SECURE`
    (`WebConfig.cookie_secure`, off by default) so the session cookie can be marked Secure once the
    panel is behind HTTPS, without breaking the plain-HTTP default `docker compose up` path.
  - Docs: README's web-panel section rewritten to cover every shipped feature (specialized mode,
    retry, reports, reuse-list, settings) instead of the Phase 0/1 stub; CLAUDE.md's PII/secrets and
    architecture sections updated from aspirational/"(target)" wording to describe what's actually
    built (polling not SSE, retention thread, retry-as-new-run); `.env.example` documents the two new
    variables.
  - Verified: 5 new tests (purge removes only expired assets across all three asset kinds, disabled
    at `retention_days=0`, the background thread actually purges on a short interval end-to-end, and
    the cookie's `Secure` attribute reflects the config flag) plus the full suite (60 passed, ruff
    clean); a Docker rebuild confirming the retention thread starts cleanly alongside the app.
