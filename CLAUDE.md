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
- `.env` and the SQLite `app.db` are never committed. The API key is stored encrypted at rest in the panel.
- Uploaded lists/archives auto-purge after a configurable window (default 30 days); runs/reports are kept.

## Architecture (target)

- `src/bale_message_sender/core/` — reusable logic (recipients, client, campaign, config). Shared by CLI and web.
- `src/bale_message_sender/web/` — FastAPI app, API routes, session auth, in-process worker, SQLite models.
- `frontend/` — React + TypeScript (Vite), JSON API + SSE for live progress/logs.
- `run.py` — CLI entry point; a thin wrapper over `core/`. **Must keep working** as the web layer is built.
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

- Nothing gets lost: warnings and logs are persisted (per-run `run_events` in DB + per-run log file) as well as streamed to the UI.
- Reports and retries are derived from the `run_results` ledger, not re-parsed from logs.
- Reports export `.xlsx` primarily, CSV secondary.
