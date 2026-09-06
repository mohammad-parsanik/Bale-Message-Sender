# bale-message-sender

Bulk messaging to [Bale](https://bale.ai) users via the Safir bot API. Reads a
spreadsheet of phone numbers and sends each one a text message, optionally with
an uploaded file attached.

Built for sending term report cards (کارنامه) to students' parents at
Zharfa Research Center, but nothing in it is specific to that.

## Install

No packaging, no console script, no per-project venv — install the
dependencies into whichever Python you already use and run `run.py` directly:

```bash
uv pip install pandas requests openpyxl python-dotenv   # add pytest ruff mypy pandas-stubs types-requests for dev
cp .env.example .env   # then fill in BALE_API_KEY and BALE_BOT_ID
```

If you keep a shared venv across projects, point `--python` at it, e.g.
`uv pip install ... --python ~/.venv`.

## Use

Sending to real people goes through three steps, in order: dry run, test
numbers, real batch. There's no way to skip straight to the real batch without
also sending to the test numbers first (short of `--skip-test`, which you'd
only use on a rerun you already tested).

### 1. Dry run

The default, and needs no credentials — nothing leaves the machine:

```bash
python run.py --recipients data/list.xlsx --message "سلام"
```

It prints what it would send, plus a warning for every row it had to drop
(blank cells, malformed numbers, duplicates). Read those warnings before you
move on.

### 2. Test numbers

Put your own number(s) in `.env` (see [Configuration](#configuration)), then
send only to those, with the real image/attachment if there is one:

```bash
python run.py --recipients data/list.xlsx --image data/photo.jpg --message-file data/caption.txt --test-only
```

This is a real send — it leaves the machine — but only to `BALE_TEST_NUMBERS`.
Check your phone: does the caption render correctly, right-to-left text and
links included, image not cropped oddly? Rerun step 2 as many times as you
need after editing the message or image; nothing is sent to real recipients
yet.

### 3. Real batch

Once the test message looks right, add `--execute` in place of `--test-only`.
It repeats the test send, then asks you to type the recipient count before
messaging everyone else:

```bash
python run.py --recipients data/list.xlsx --image data/photo.jpg --message-file data/caption.txt --execute
```

### Per-recipient values

Message text may contain `$placeholders` filled from spreadsheet columns:

```bash
python run.py \
  --recipients data/karname.xlsx \
  --phone-column "شماره تماس پدر" \
  --phone-column "شماره تماس مادر" \
  --field-column link \
  --message-file messages/karname.txt \
  --execute
```

where `messages/karname.txt` contains `... [از این نشانی]($link) ...`.

### Images and other attachments

`--attachment path/to/photo.jpg` (alias `--image`) uploads the file once and
sends it to everyone with `--message`/`--message-file` as its caption:

```bash
python run.py \
  --recipients data/list.xlsx \
  --image data/photo.jpg \
  --message "caption text" \
  --execute
```

The same file goes to everyone; per-recipient files aren't supported — send a
per-recipient `$link` instead.

### Test-number sanity check, in more detail

`BALE_TEST_NUMBERS` can hold one number or several, comma-separated — useful
if more than one person should eyeball the message before it goes out:

```bash
# .env
BALE_TEST_NUMBERS=+989371889427, 09120000000, 989350000000
```

Every number listed gets the message when `--test-only` or `--execute` runs
(unless `--skip-test` is passed). Test sends are tracked in their own ledger
(`test_ledger.jsonl`, next to the main one) so they never count against or
collide with the real run's resume state — you can rerun `--test-only` freely.

```bash
# Skip the test batch entirely, e.g. resuming a run you already tested once.
python run.py --recipients data/list.xlsx --image data/photo.jpg --message-file data/caption.txt --execute --skip-test
```

## Options

| Flag | Meaning |
| --- | --- |
| `--recipients` | Spreadsheet to read (required) |
| `--phone-column` | Column of numbers; repeatable. Auto-detected if omitted |
| `--field-column` | Column exposed to the template as `$name`; repeatable |
| `--message` / `--message-file` | Message text, or caption if `--attachment` is set (one required) |
| `--attachment` / `--image` | File or picture to upload and send |
| `--test-only` | Send only to `BALE_TEST_NUMBERS`, then stop |
| `--skip-test` | Skip the test-number sanity send |
| `--limit N` | Only process the first N recipients |
| `--ledger` | Resume ledger path (default `logs/ledger.jsonl`) |
| `--execute` | Actually send; without it, dry run |

## Resuming an interrupted run

Every delivery is appended to `logs/ledger.jsonl`. Rerunning the same command
skips numbers already marked `sent` and retries the rest, so a run that dies at
recipient 1400 of 2000 can be restarted by pressing up-arrow and Enter. Delete
the ledger to force a full resend.

## Phone numbers

Numbers are normalised to `989xxxxxxxxx`. Accepted: `09123456789`,
`+98 912 345 6789`, `۰۹۱۲۳۴۵۶۷۸۹`, `9123456789`, and int/float cells from Excel.

Anything not resolving to a plausible Iranian mobile is dropped with a warning
rather than dialled, so a typo becomes a skipped row instead of a message to a
stranger.

## Configuration

All config is environment-based; see `.env.example`. `.env` is gitignored and
must never be committed.

| Variable | Default | Meaning |
| --- | --- | --- |
| `BALE_API_KEY` | — | Bot API access key (required) |
| `BALE_BOT_ID` | — | Numeric bot id (required) |
| `BALE_BASE_URL` | `https://safir.bale.ai/api/v3` | API root |
| `BALE_SEND_RATE_PER_SEC` | `5` | Outbound rate limit |
| `BALE_MAX_RETRIES` | `3` | Attempts per request |
| `BALE_RETRY_DELAY` | `5` | Base backoff seconds (linear) |
| `BALE_REQUEST_TIMEOUT` | `30` | Per-request timeout, for sending a message |
| `BALE_UPLOAD_TIMEOUT` | `300` | Timeout for uploading an attachment — a whole file, so far longer than the above |
| `BALE_TEST_NUMBERS` | — | Comma-separated numbers messaged first on every `--execute` run |

## Handling recipient data

Recipient lists here contain names, phone numbers and national ID numbers of
minors. Treat them accordingly:

- `data/`, `logs/` and all spreadsheets are gitignored. Keep it that way.
- Logs record phone numbers. Don't paste them into issues or share them.
- Only message people who have opted in to hearing from this bot.

## Development

```bash
pytest          # tests
ruff check .    # lint
ruff format .   # format
mypy            # types
```

## Layout

```
run.py           entry point: python run.py --help
src/bale_message_sender/
  core/          config.py, client.py, recipients.py, campaign.py — shared by the CLI and the web panel
  web/           FastAPI app, auth, SQLite models, routes, retention — see CLAUDE.md
  cli.py         argument parsing, confirmation prompt
frontend/        React + TypeScript panel UI
tests/
```

## Web panel

A browser panel wraps the same `core/` logic as the CLI — the safety flow,
phone normalisation and templating are unchanged, just driven from a browser
instead of the terminal. See [PLAN.md](PLAN.md) for the full design and
[CLAUDE.md](CLAUDE.md) for the conventions it follows.

**Recipients.** Upload one or more spreadsheets and tag each column as a
phone number, a template field (`$name`, usable in the message text), a
per-recipient attachment filename, or ignore it. Files are merged into one
list; standard mode deduplicates phone numbers across every file, with a
warning per row dropped.

**Specialized mode.** Tag any column as an attachment filename and the list
switches to specialized mode: deduplication turns off (the same number can
legitimately repeat, each occurrence with its own file), and Compose lets
you pick that column plus an uploaded `.zip`/`.rar` bundle whose filenames
match its values — one file per recipient, not one shared attachment.
Uploading is validated up front: every filename referenced in the list must
exist in the bundle before a run can be created, so a typo surfaces
immediately instead of failing mid-batch. RAR extraction needs the `unar`
tool (bundled in the Docker image); ZIP works everywhere.

**Compose & send.** Write the message, optionally attach a file (shared, or
per-recipient in specialized mode), then walk the same three-stage safety
flow as the CLI: **dry-run** (no credentials needed, shows a rendered
preview per recipient) → **test send** (to the test numbers configured in
Settings) → **execute**, gated behind typing the exact number of messages
still to send. In specialized mode that is a count of rows, not of distinct
numbers: a number listed twice owes two messages, each with its own fields
and file. Only one real send runs at a time. Progress and every log line are
visible live and kept forever in the database — nothing is lost to a closed
tab or a restart.

**After a run finishes:** download the results as `.xlsx`/`.csv`, download
the full log as `.txt`, or **retry** — tick which Bale error codes to
resend (code 17, "not a Bale user", is unticked by default; everything else
is ticked) and it creates a new run scoped to just those recipients, with
its own dry-run/test/execute cycle. Where a number repeats, only the
occurrence that actually failed is re-sent — a sibling's delivered message
is never sent twice. A **reuse a previous list** panel lets
a new message skip straight to Compose without re-uploading.

**Settings** holds the Bale bot id, API key (encrypted at rest), and the
test-number list — all previously `.env`-only, now editable from the panel
without a restart.

Run it locally without Docker:

```bash
cp .env.example .env   # fill in BALE_SESSION_SECRET, BALE_ENCRYPTION_KEY, BALE_ADMIN_PASSWORD
cd frontend && npm install && npm run build && cd ..
uv pip install --python .venv -e .   # or see pyproject.toml for the web extras
.venv/bin/uvicorn bale_message_sender.web.app:create_app --factory --app-dir src
```

Or with Docker, which builds the frontend and serves everything from one container:

```bash
cp .env.example .env   # fill in BALE_SESSION_SECRET, BALE_ENCRYPTION_KEY, BALE_ADMIN_PASSWORD
docker compose up --build
```

The panel is then at `http://localhost:8000`, backed by a `bale-data` Docker
volume holding the SQLite database, uploads and logs.

### Web panel configuration

All panel-specific settings are environment variables; see `.env.example`
for the full list and generation commands for the secrets. Beyond the
session/encryption secrets and admin bootstrap credentials from Phase 0:

| Variable | Default | Meaning |
| --- | --- | --- |
| `BALE_ASSET_RETENTION_DAYS` | `30` | Days before an uploaded spreadsheet/attachment/bundle is deleted (a background task checks hourly). Lists/runs/results/reports are kept regardless — only the raw uploaded files, which hold the PII, are purged. `0` disables purging. |
| `BALE_COOKIE_SECURE` | `false` | Marks the session cookie Secure (HTTPS-only). Turn on once the panel is served over HTTPS — over plain HTTP it would silently block login. |
| `BALE_DATA_DIR` | `data/web` | Where the database, uploads and logs live. |

The bot id and API key are normally entered on the Settings page after
logging in, and stored (encrypted, for the key) in the database. If
`BALE_BOT_ID`/`BALE_API_KEY` are set in the container's environment, the
panel seeds Settings from them on first boot instead — a convenience for
Docker/Kubernetes deploys so a fresh rollout isn't left unconfigured. Only
whichever field is still unset in the database gets filled in; a value
already set from the Settings page is never overwritten by a restart.

### Kubernetes

The published image is [`mparsanik/bale-message-sender`](https://hub.docker.com/r/mparsanik/bale-message-sender)
on Docker Hub. A single manifest in `k8s/` bundles Deployment, Service,
Ingress and PVC — copy the committed template, fill in real values, and
apply the copy:

```bash
cp k8s/manifest.example.yaml k8s/manifest.local.yaml   # already gitignored
$EDITOR k8s/manifest.local.yaml   # fill in the REPLACE_ME values and the Ingress host
kubectl apply -f k8s/manifest.local.yaml
```

**Never commit `k8s/manifest.local.yaml`** — unlike the Secret-based setup
some clusters use, this manifest inlines `BALE_API_KEY`, `BALE_SESSION_SECRET`,
`BALE_ENCRYPTION_KEY` and `BALE_ADMIN_PASSWORD` directly as env values, so the
filled-in copy holds real credentials. `.gitignore` already excludes it by
name; only `k8s/manifest.example.yaml` (placeholders) is tracked.

Two things are non-negotiable given the SQLite backend (see `CLAUDE.md` →
Architecture):

- **`replicas: 1`, `strategy: Recreate`.** SQLite is single-writer, and the
  app also enforces "one active real run at a time" against Bale's own
  per-bot contact limit. Do not scale this deployment horizontally.
- **The PVC (`bale-data`) is `ReadWriteOnce`,** holding the SQLite database,
  uploads and logs — consistent with only one replica ever mounting it.

`BALE_BOT_ID`/`BALE_API_KEY` in the manifest seed the panel's Settings on
first boot only (`bootstrap_bale_settings`) — the Settings page remains the
source of truth afterwards, so editing them there survives a pod restart.

The Service is `ClusterIP`, fronted by the Ingress in the same manifest
(`ingressClassName: nginx`) — set `spec.rules[0].host` to your actual domain
before applying, and turn `BALE_COOKIE_SECURE` on only once that Ingress is
actually terminating TLS.
