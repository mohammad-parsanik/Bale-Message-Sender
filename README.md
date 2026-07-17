# bale-message-sender

Bulk messaging to [Bale](https://bale.ai) users via the Safir bot API. Reads a
spreadsheet of phone numbers and sends each one a text message, optionally with
an uploaded file attached.

Built for sending term report cards (کارنامه) to students' parents at
Zharfa Research Center, but nothing in it is specific to that.

## Install

```bash
uv pip install -e ".[dev]"
cp .env.example .env   # then fill in BALE_API_KEY and BALE_BOT_ID
```

## Use

Dry run first — this is the default, and it needs no credentials:

```bash
bale-send --recipients data/list.xlsx --message "سلام"
```

It prints what it would send, plus a warning for every row it had to drop
(blank cells, malformed numbers, duplicates). Read those warnings before you
commit to a real run.

When the dry run looks right, add `--execute`:

```bash
bale-send --recipients data/list.xlsx --message "سلام" --execute
```

`--execute` prompts you to type the recipient count before anything is sent.

### Per-recipient values

Message text may contain `$placeholders` filled from spreadsheet columns:

```bash
bale-send \
  --recipients data/karname.xlsx \
  --phone-column "شماره تماس پدر" \
  --phone-column "شماره تماس مادر" \
  --field-column link \
  --message-file messages/karname.txt \
  --execute
```

where `messages/karname.txt` contains `... [از این نشانی]($link) ...`.

### Attachments

`--attachment path/to/file.jpg` uploads the file once and attaches it to every
message. The same file goes to everyone; per-recipient files aren't supported —
send a per-recipient `$link` instead.

## Options

| Flag | Meaning |
| --- | --- |
| `--recipients` | Spreadsheet to read (required) |
| `--phone-column` | Column of numbers; repeatable. Auto-detected if omitted |
| `--field-column` | Column exposed to the template as `$name`; repeatable |
| `--message` / `--message-file` | Message text (one is required) |
| `--attachment` | File to upload and attach |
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
src/bale_message_sender/
  config.py      env-based settings
  client.py      Bale API calls, retries, rate limiting
  recipients.py  spreadsheet loading, phone normalisation, dedup
  campaign.py    templating, resume ledger, batch loop
  cli.py         argument parsing, confirmation prompt
tests/
```
