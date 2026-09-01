# CLAUDE.md — Bale Message Sender

Bulk messaging to Bale users via the Safir bot API. Originally a CLI; being extended into a
web panel + Docker deploy. **`PLAN.md` is the plan of record** for that work — read it before
touching the `web/` or `frontend/` layers, and keep it in sync when scope changes.

## Safety-critical — this tool messages real people (minors' parents)

- **Never remove the three-stage flow: dry-run → test numbers → execute.** Real batches must be
  gated behind a test send and an explicit recipient-count confirmation. Do not add a path that
  sends to real recipients without it.
- **Dry runs must never require credentials and must never hit the network.**
- **One active real run at a time** (the bot has a global contact limit — API error `code:21`).
- Bale error codes seen in results: `code:17` = "phone number is not bale user" (do **not** auto-retry),
  `code:21` = "you reached the maximum number of contacts" (retryable). Preserve this distinction in retry logic.

## PII & secrets

- Recipient lists hold names, phone numbers, and national IDs of minors. `data/`, `logs/`, uploads,
  and all spreadsheets are gitignored — keep it that way. Never paste phone numbers into issues, commits, or shared output.
- `.env` and the SQLite `app.db` are never committed. The API key is stored encrypted at rest in the panel
  (`BALE_ENCRYPTION_KEY`); passwords are bcrypt-hashed. Never log a secret value — grep for
  `password|api_key|secret` near any `logger.*` call before adding one.
- The panel's bot id/API key normally come from the Settings page, but `BALE_BOT_ID`/`BALE_API_KEY` in the
  container environment seed them on first boot if the database doesn't have them yet
  (`web/bale_settings.py:bootstrap_bale_settings`) — a convenience for Docker/Kubernetes deploys so the
  panel isn't unconfigured after a fresh rollout. The Settings page is still the source of truth once a
  value exists; a restart never overwrites what was entered there.
- Uploaded spreadsheets/attachments/bundles auto-purge `BALE_ASSET_RETENTION_DAYS` days after upload
  (default 30; a background thread checks hourly, see `web/retention.py`) — they hold the raw PII.
  Lists/runs/results/reports are derived data (already copied into the DB) and are kept regardless;
  purging is purely time-based, not tied to whether a run using the asset has finished.
- The session cookie is Secure only when `BALE_COOKIE_SECURE=true` — turn that on once the panel is
  actually served over HTTPS, it does nothing (and blocks login) over plain HTTP.

## Architecture

- `src/bale_message_sender/core/` — reusable logic (recipients, client, campaign, config). Shared by CLI and web.
- `src/bale_message_sender/web/` — FastAPI app, API routes, session auth, in-process worker (`worker.py`,
  `message_builder.py`), SQLite models, retention (`retention.py`).
- `frontend/` — React + TypeScript (Vite), JSON API. Live progress/logs are 1s client-side polling
  (`GET /runs/{id}` + `/events?since=`), not SSE — see PLAN.md Phase 1 for why.
- `run.py` — CLI entry point; a thin wrapper over `core/`. Both it and the web panel share `core/`
  unchanged — **never break the CLI** to add a web-only feature.
- State lives in SQLite (`app.db`); no external services (no Redis/Celery). See `PLAN.md` for the schema.

## Code style (see also global `~/.claude/CLAUDE.md`)

- Lean, minimal code by default. PEP 8. `ruff` is the source of truth for lint/format.
- Type hints on `src/`-level signatures. Prefer `pathlib`, f-strings, dataclasses/pydantic over raw dicts.
- Persian/RTL text and Persian digits flow through the system — preserve `recipients.normalise_phone`'s handling.

## Environment & commands

- Project has its own venv (`.venv`), managed by `uv`. Run the CLI as `python run.py` (no console script).

```bash
python run.py --help   # CLI (unchanged during the web build)
pytest                 # tests
ruff check . && ruff format .
mypy
```

## Conventions to hold

- Nothing gets lost: warnings and logs are persisted to `run_events` in the DB (not just streamed to the
  UI), and downloadable on demand as a `.txt` per run. Runs/results/events are kept indefinitely — no
  auto-purge; only the raw uploaded assets get a retention window (see PII & secrets above).
- Reports and retries are derived from the `run_results` ledger (including `error_code`/`error_description`,
  parsed once at write time in `web/ledger.py`), not re-parsed from logs.
- Reports export `.xlsx` primarily, CSV secondary, per run at `GET /api/runs/{id}/report.xlsx`/`.csv`.
- A retry creates a **new** run scoped to the failed recipients matching the chosen error codes
  (`Run.parent_run_id` + `retry_error_codes`), rather than mutating the original run. It selects
  them by **position** in the parent's recipient list, not by phone number: specialized-mode lists
  may hold the same number more than once, and only the occurrence that actually failed may be
  re-sent. This relies on `execute` refusing to run a run twice, which keeps a run's real results
  at one row per recipient, in send order.
- **A repeated number owes one message per occurrence**, everywhere: the resume ledger counts sends
  per number rather than flagging them (`Ledger.sent_count`), and the execute confirmation asks for
  the message count, not the distinct-number count. Anything that displays or confirms that number
  must go through `core.campaign.pending_recipients` / `web.message_builder.pending_recipient_count`
  — the panel and the API deriving it separately is exactly what once made the confirmation box
  impossible to satisfy.
