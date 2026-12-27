"""Tests for src/data_cleaner/ingest.py — header detection + junk removal.

The headline case mirrors data/samples/complicated_test_data.csv: title rows
above the real header, blank separator rows, and SUBTOTAL/TOTAL summary rows
mixed into the data. We assert the detected header matches the real one and
every junk row is excluded — while real records (including ones with missing
values) are preserved.
"""

import io
from pathlib import Path

import pandas as pd

from data_cleaner.ingest import find_header_row, ingest, list_sheets, read_raw

SAMPLE = Path(__file__).resolve().parents[1] / "data" / "samples" / "complicated_test_data.csv"


def test_read_raw_handles_ragged_title_rows():
    # The title rows have 1 field while the data rows have 4 — pd.read_csv
    # would raise "Error tokenizing data". read_raw must pad to a rectangle.
    raw = read_raw(SAMPLE.read_bytes(), "complicated_test_data.csv")
    assert raw.shape[1] == 4  # widened to the data width
    assert len(raw) == 12  # every physical line preserved, none dropped yet


def test_detects_correct_header_and_strips_all_junk():
    raw = read_raw(SAMPLE.read_bytes(), "complicated_test_data.csv")
    result = ingest(raw)

    assert result.needs_user_input is False
    # Header is the 5th line -> index 4 in the 0-based header-less frame.
    assert result.header_row == 4
    assert list(result.data.columns) == [
        "order_id",
        "customer",
        "order_date",
        "amount",
    ]

    # Only the four genuine records survive: 1001, 1002, 1003, 1004.
    assert list(result.data["order_id"]) == ["1001", "1002", "1003", "1004"]
    assert len(result.data) == 4

    # No junk leaked into the data.
    joined = result.data.astype(str).agg(" ".join, axis=1).str.lower()
    assert not joined.str.contains("total").any()

    # The three metadata rows + the blank line above the header were dropped.
    assert result.dropped_metadata == [0, 1, 2, 3]

    # The junk rows within the data: blank separator (7), SUBTOTAL (8), TOTAL (11).
    junk_indices = sorted(idx for idx, _ in result.dropped_junk)
    assert junk_indices == [7, 8, 11]


def test_detected_header_feeds_downstream_cleaning():
    # Prove the whole point: after ingest, the date column is real and usable.
    from data_cleaner.dates import standardize_dates

    raw = read_raw(SAMPLE.read_bytes(), "complicated_test_data.csv")
    data = ingest(raw).data
    # "order_date" now exists as a real column (it wouldn't if row 1 were the
    # header). It contains a mix incl. "13/04/2026" which forces day-first.
    result = standardize_dates(data["order_date"])
    assert result.column_order == "dayfirst"


def test_clean_file_with_header_on_row_one_is_unchanged():
    # A normal file: header already on the first row, no metadata, no junk.
    # ingest must be a no-op on structure (backward compatible).
    df = pd.DataFrame(
        [
            ["row_id", "date", "note"],
            ["1", "2026-01-15", "clean"],
            ["2", "", "missing date but a REAL row"],
        ]
    )
    result = ingest(df)

    assert result.header_row == 0
    assert result.dropped_metadata == []
    assert result.dropped_junk == []
    # The row with a blank date is a real record and must be KEPT, not dropped.
    assert len(result.data) == 2
    assert list(result.data.columns) == ["row_id", "date", "note"]


def test_full_row_containing_total_keyword_is_not_dropped():
    # A complete record whose text happens to contain "Total" must survive —
    # the keyword rule only fires on structurally SPARSE rows.
    df = pd.DataFrame(
        [
            ["product", "vendor", "price"],
            ["Router", "Total Wireless", "50"],  # full row, contains "Total"
            ["Cable", "Acme", "5"],
        ]
    )
    result = ingest(df)

    assert result.dropped_junk == []
    assert len(result.data) == 2
    assert "Total Wireless" in list(result.data["vendor"])


def test_ambiguous_header_asks_the_user_instead_of_guessing():
    # First full row is all numeric -> looks like data, not labels. There is
    # no confident header, so ingest must defer to the user, not guess.
    df = pd.DataFrame([["1", "2", "3"], ["4", "5", "6"]])
    result = ingest(df)

    assert result.needs_user_input is True
    assert result.data is None
    assert result.header_row is None


def test_user_supplied_header_row_is_trusted():
    # When the user picks the header explicitly, ingest applies it directly.
    df = pd.DataFrame([["1", "2", "3"], ["4", "5", "6"]])
    result = ingest(df, header_row=0)

    assert result.needs_user_input is False
    assert result.header_row == 0
    assert list(result.data.columns) == ["1", "2", "3"]
    assert len(result.data) == 1


def test_find_header_row_reports_none_when_unresolvable():
    df = pd.DataFrame([["10", "20"], ["30", "40"]])
    idx, message = find_header_row(df)
    assert idx is None
    assert "header" in message.lower()


# --- Excel files with several sheets (tabs) ---------------------------------


def _two_sheet_workbook() -> bytes:
    """An .xlsx with two tabs holding different tables, like one tab per team."""
    buffer = io.BytesIO()
    with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
        pd.DataFrame({"name": ["Ana", "Ben"], "grad_year": ["2019", "2020"]}).to_excel(
            writer, sheet_name="Soccer", index=False)
        pd.DataFrame({"name": ["Cam", "Dee", "Eli"], "grad_year": ["2021", "2022", "2023"]}).to_excel(
            writer, sheet_name="Tennis", index=False)
    return buffer.getvalue()


def test_list_sheets_returns_every_tab_in_order():
    assert list_sheets(_two_sheet_workbook(), "teams.xlsx") == ["Soccer", "Tennis"]


def test_list_sheets_is_empty_for_a_csv():
    assert list_sheets(SAMPLE.read_bytes(), "complicated_test_data.csv") == []


def test_read_raw_reads_the_chosen_sheet():
    raw = read_raw(_two_sheet_workbook(), "teams.xlsx", sheet_name="Tennis")
    # Header row + 3 players, all read as text with no header assumed yet.
    assert raw.shape == (4, 2)
    assert raw.iloc[1, 0] == "Cam"


def test_read_raw_without_a_sheet_reads_the_first_one():
    raw = read_raw(_two_sheet_workbook(), "teams.xlsx")
    assert raw.iloc[1, 0] == "Ana"
