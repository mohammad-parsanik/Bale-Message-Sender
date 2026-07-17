"""Command line entry point."""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from .campaign import Ledger, Message, run_campaign
from .client import BaleClient
from .config import ConfigError, load_settings
from .recipients import load_recipients


def _setup_logging(log_file: Path) -> None:
    log_file.parent.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=[logging.FileHandler(log_file, encoding="utf-8"), logging.StreamHandler()],
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="bale-send",
        description="Send a message to a list of Bale users by phone number.",
    )
    parser.add_argument("--recipients", type=Path, required=True, help="Spreadsheet of numbers")
    parser.add_argument(
        "--phone-column",
        action="append",
        dest="phone_columns",
        help="Column holding phone numbers; repeat for several. Auto-detected if omitted.",
    )
    parser.add_argument(
        "--field-column",
        action="append",
        dest="field_columns",
        help="Column exposed to the message template as $name; repeat for several.",
    )

    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--message", help="Message text; may contain $placeholders")
    source.add_argument("--message-file", type=Path, help="Read message text from a file")

    parser.add_argument("--attachment", type=Path, help="File to upload and attach")
    parser.add_argument(
        "--ledger",
        type=Path,
        default=Path("logs/ledger.jsonl"),
        help="Resume ledger. Reruns skip numbers already marked sent.",
    )
    parser.add_argument("--log-file", type=Path, default=Path("logs/bale_message_sender.log"))
    parser.add_argument("--limit", type=int, help="Only process the first N recipients")
    parser.add_argument(
        "--execute",
        action="store_true",
        help="Actually send. Without this the run is a dry run.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    _setup_logging(args.log_file)
    log = logging.getLogger("bale_message_sender")

    text = args.message if args.message else args.message_file.read_text(encoding="utf-8")

    try:
        recipients, warnings = load_recipients(
            args.recipients, args.phone_columns, args.field_columns
        )
    except (ValueError, FileNotFoundError) as exc:
        log.error("%s", exc)
        return 1

    for warning in warnings:
        log.warning("%s", warning)
    if warnings:
        log.warning("%d rows dropped or deduplicated; see warnings above", len(warnings))

    if args.limit:
        recipients = recipients[: args.limit]

    if not recipients:
        log.error("no valid recipients found")
        return 1

    args.ledger.parent.mkdir(parents=True, exist_ok=True)
    ledger = Ledger(args.ledger)
    pending = [r for r in recipients if r.phone not in ledger]

    log.info(
        "%d recipients loaded, %d pending, mode=%s",
        len(recipients),
        len(pending),
        "EXECUTE" if args.execute else "dry-run",
    )

    settings = None
    if args.execute:
        try:
            settings = load_settings()
        except ConfigError as exc:
            log.error("%s", exc)
            return 1

        print(f"\nAbout to send to {len(pending)} real recipients from bot {settings.bot_id}.")
        print(f"Message preview:\n---\n{text[:500]}\n---")
        if input(f"Type the recipient count ({len(pending)}) to confirm: ").strip() != str(
            len(pending)
        ):
            log.info("aborted at confirmation prompt")
            return 1
    else:
        # Dry runs must not require credentials.
        from .config import Settings

        settings = Settings(api_key="dry-run", bot_id=0)

    client = BaleClient(settings)
    message = Message(text=text, attachment=args.attachment)
    result = run_campaign(client, recipients, message, ledger, dry_run=not args.execute)

    log.info("done: sent=%d failed=%d skipped=%d", result.sent, result.failed, result.skipped)
    if not args.execute:
        log.info("this was a DRY RUN — rerun with --execute to send for real")
    return 0 if result.failed == 0 else 2


if __name__ == "__main__":
    sys.exit(main())
