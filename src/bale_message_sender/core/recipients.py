"""Loading and normalising recipient lists from spreadsheets."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd

logger = logging.getLogger(__name__)

# Iranian mobile numbers in international form: 98 + 9xxxxxxxxx (12 digits total).
_VALID = re.compile(r"^989\d{9}$")


@dataclass
class Recipient:
    phone: str
    #: Free-form per-recipient values available to message templates (e.g. link).
    fields: dict[str, str] = field(default_factory=dict)


def normalise_phone(raw: object) -> str | None:
    """Coerce a spreadsheet cell into a canonical 989xxxxxxxxx number.

    Returns None for blanks, placeholders and anything that is not a plausible
    Iranian mobile number. Excel hands us these as floats, ints, or strings
    with spaces, dashes and Persian digits, so all of that is handled here.
    """
    if raw is None or (isinstance(raw, float) and pd.isna(raw)):
        return None

    # A numeric cell arrives as float; str(float) would give "9.89e+11", so go
    # via int. Fractional values are not phone numbers.
    if isinstance(raw, float):
        if raw != int(raw):
            return None
        text = str(int(raw))
    else:
        text = str(raw).strip()

    if not text or text.lower() in {"nan", "none", "0"}:
        return None

    # Persian/Arabic-Indic digits -> ASCII.
    text = text.translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789"))
    digits = re.sub(r"\D", "", text)

    if digits.startswith("00"):
        digits = digits[2:]
    if digits.startswith("09"):
        digits = "98" + digits[1:]
    elif digits.startswith("9") and len(digits) == 10:
        digits = "98" + digits

    return digits if _VALID.match(digits) else None


def load_recipients(
    path: Path,
    phone_columns: list[str] | None = None,
    field_columns: list[str] | None = None,
    dedupe: bool = True,
) -> tuple[list[Recipient], list[str]]:
    """Read a spreadsheet into recipients.

    Every value in ``phone_columns`` becomes its own recipient, carrying the
    row's ``field_columns`` along for templating. Returns the recipients plus a
    list of human-readable warnings about rows that were dropped.

    ``dedupe=False`` keeps every occurrence of a phone number instead of
    skipping repeats — for specialized-mode sends, where the same number can
    legitimately appear more than once, each with its own per-recipient file.
    """
    df = pd.read_excel(path, dtype=object)
    warnings: list[str] = []

    if phone_columns is None:
        phone_columns = [c for c in df.columns if _looks_like_phone_column(str(c))]
        if not phone_columns:
            raise ValueError(
                f"No phone columns found in {path.name}. Columns are: {list(df.columns)}. "
                "Pass --phone-column explicitly."
            )
        logger.info("auto-detected phone columns: %s", phone_columns)

    missing = [c for c in phone_columns + (field_columns or []) if c not in df.columns]
    if missing:
        raise ValueError(f"Columns not in {path.name}: {missing}. Available: {list(df.columns)}")

    seen: set[str] = set()
    recipients: list[Recipient] = []

    for index, row in df.iterrows():
        row_fields = {c: str(row[c]) for c in (field_columns or []) if not pd.isna(row[c])}
        for column in phone_columns:
            phone = normalise_phone(row[column])
            if phone is None:
                if not pd.isna(row[column]):
                    warnings.append(f"row {index + 2}, {column}: unusable value {row[column]!r}")
                continue
            if dedupe:
                if phone in seen:
                    warnings.append(f"row {index + 2}, {column}: duplicate {phone}, skipped")
                    continue
                seen.add(phone)
            recipients.append(Recipient(phone=phone, fields=row_fields))

    return recipients, warnings


def _looks_like_phone_column(name: str) -> bool:
    lowered = name.lower()
    if any(token in lowered for token in ("phone", "mobile", "tel")):
        return True
    return any(token in name for token in ("شماره تماس", "شماره همراه", "موبایل"))
