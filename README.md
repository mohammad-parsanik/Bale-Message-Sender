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
| `BALE_REQUEST_TIMEOUT` | `30` | Per-request timeout |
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
  web/           FastAPI app, auth, SQLite models, routes (see below)
  cli.py         argument parsing, confirmation prompt
frontend/        React + TypeScript panel UI
tests/
```

## Web panel (in progress)

A browser panel wrapping the same `core/` logic is being built; see
[PLAN.md](PLAN.md) for the full design and build phases, and
[CLAUDE.md](CLAUDE.md) for the conventions it follows. So far: single shared
login, and a Settings page for the Bale API key/bot id and the test-number
list.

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
