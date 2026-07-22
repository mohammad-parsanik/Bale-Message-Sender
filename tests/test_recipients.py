import pandas as pd
import pytest

from bale_message_sender.core.recipients import load_recipients, normalise_phone


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("989123456789", "989123456789"),
        (989123456789, "989123456789"),
        ("09123456789", "989123456789"),
        ("9123456789", "989123456789"),
        ("0098912 345 6789", "989123456789"),
        ("+98-912-345-6789", "989123456789"),
        ("۰۹۱۲۳۴۵۶۷۸۹", "989123456789"),
    ],
)
def test_normalise_accepts_real_numbers(raw, expected):
    assert normalise_phone(raw) == expected


@pytest.mark.parametrize(
    "raw",
    [
        None,
        float("nan"),
        "",
        "nan",
        0,  # the old code's fillna(0) placeholder
        "0",
        "12345",
        "981234567890123",
        989123456789.5,  # fractional: not a phone number
        "98812345678",  # landline, not a 9xx mobile
    ],
)
def test_normalise_rejects_junk(raw):
    assert normalise_phone(raw) is None


def test_normalise_handles_numeric_cells_without_scientific_notation():
    assert normalise_phone(989123456789.0) == "989123456789"


def test_load_deduplicates_and_warns(tmp_path):
    path = tmp_path / "list.xlsx"
    pd.DataFrame(
        {
            "phone1": ["989123456789", "989123456789", None],
            "phone2": ["09121112233", "0", "989350000000"],
            "link": ["a", "b", "c"],
        }
    ).to_excel(path, index=False)

    recipients, warnings = load_recipients(path, ["phone1", "phone2"], ["link"])

    assert [r.phone for r in recipients] == [
        "989123456789",
        "989121112233",
        "989350000000",
    ]
    assert recipients[0].fields["link"] == "a"
    assert any("duplicate" in w for w in warnings)


def test_load_with_dedupe_false_keeps_repeated_numbers(tmp_path):
    path = tmp_path / "list.xlsx"
    pd.DataFrame(
        {
            "phone1": ["989123456789", "989123456789"],
            "file": ["a.jpg", "b.jpg"],
        }
    ).to_excel(path, index=False)

    recipients, warnings = load_recipients(path, ["phone1"], ["file"], dedupe=False)

    assert [r.phone for r in recipients] == ["989123456789", "989123456789"]
    assert [r.fields["file"] for r in recipients] == ["a.jpg", "b.jpg"]
    assert not any("duplicate" in w for w in warnings)


def test_load_rejects_unknown_column(tmp_path):
    path = tmp_path / "list.xlsx"
    pd.DataFrame({"phone1": ["989123456789"]}).to_excel(path, index=False)

    with pytest.raises(ValueError, match="Columns not in"):
        load_recipients(path, ["nope"])
