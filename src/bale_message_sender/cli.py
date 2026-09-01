"""Command line entry point."""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from .core.campaign import Ledger, Message, pending_recipients, run_campaign
from .core.client import BaleClient
from .core.config import ConfigError, Settings, load_settings
from .core.recipients import Recipient, load_recipients


def _setup_logging(log_file: Path) -> None:
    log_file.parent.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=[logging.FileHandler(log_file, encoding="utf-8"), logging.StreamHandler()],
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="run.py",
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
    source.add_argument(
        "--message", help="Message text (the caption, if --attachment/--image is set)"
    )
    source.add_argument("--message-file", type=Path, help="Read message text from a file")

    parser.add_argument(
        "--attachment",
        "--image",
        dest="attachment",
        type=Path,
        help="Picture or file to upload and send with the message as its caption",
    )
    parser.add_argument(
        "--skip-test",
        action="store_true",
        help="Skip the test-number sanity send configured via BALE_TEST_NUMBERS",
    )
    parser.add_argument(
        "--test-only",
        action="store_true",
        help="Send only to BALE_TEST_NUMBERS, then stop (implies --execute)",
    )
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

    execute = args.execute or args.test_only
    text = args.message if args.message else args.message_file.read_text(encoding="utf-8")
    message = Message(text=text, attachment=args.attachment)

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
    # Same helper run_campaign uses, so the count confirmed below is exactly
    # the number of messages that will go out.
    pending = pending_recipients(recipients, ledger)

    log.info(
        "%d recipients loaded, %d pending, mode=%s",
        len(recipients),
        len(pending),
        "EXECUTE" if execute else "dry-run",
    )

    if execute:
        try:
            settings = load_settings()
        except ConfigError as exc:
            log.error("%s", exc)
            return 1
    else:
        # Dry runs must not require credentials.
        settings = Settings(api_key="dry-run", bot_id=0)

    client = BaleClient(settings)

    if execute and settings.test_numbers and not args.skip_test:
        test_recipients = [Recipient(phone=p) for p in settings.test_numbers]
        log.info("sending test batch to %s", ", ".join(settings.test_numbers))
        test_ledger = Ledger(args.ledger.parent / "test_ledger.jsonl", resume=False)
        test_result = run_campaign(client, test_recipients, message, test_ledger, dry_run=False)
        log.info(
            "test batch done: sent=%d failed=%d", test_result.sent, test_result.failed
        )
        if test_result.failed:
            log.error("test send failed; fix the problem before sending to real recipients")
            return 2
        if args.test_only:
            log.info("--test-only: stopping here")
            return 0
        if input("Test message looked right? Type 'yes' to continue: ").strip().lower() != "yes":
            log.info("aborted after test batch")
            return 1
    elif args.test_only:
        log.error("--test-only requires BALE_TEST_NUMBERS to be set in .env")
        return 1

    if execute and not args.test_only:
        print(f"\nAbout to send to {len(pending)} real recipients from bot {settings.bot_id}.")
        print(f"Message preview:\n---\n{text[:500]}\n---")
        if input(f"Type the recipient count ({len(pending)}) to confirm: ").strip() != str(
            len(pending)
        ):
            log.info("aborted at confirmation prompt")
            return 1

    result = run_campaign(client, recipients, message, ledger, dry_run=not execute)

    log.info("done: sent=%d failed=%d skipped=%d", result.sent, result.failed, result.skipped)
    if not execute:
        log.info("this was a DRY RUN — rerun with --execute to send for real")
    return 0 if result.failed == 0 else 2


if __name__ == "__main__":
    sys.exit(main())
