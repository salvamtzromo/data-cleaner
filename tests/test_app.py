"""Tests for app.py — the Streamlit UI layer.

Uses Streamlit's AppTest harness to actually run the app (not just import
it), simulate user interactions, and inspect what gets rendered. Kept small
and focused on regressions found by hand — this is not a full UI test suite.
"""

from pathlib import Path

from streamlit.testing.v1 import AppTest

APP_PATH = Path(__file__).resolve().parents[1] / "app.py"


def _select_date_column(at: AppTest, column: str) -> AppTest:
    date_ms = next(
        m for m in at.multiselect if m.label.startswith("Which columns hold dates")
    )
    date_ms.set_value([column])
    at.run()
    return at


def test_unparseable_date_value_is_reported_even_when_column_order_is_clean():
    # Regression test: a date column whose order is unambiguous ("clean")
    # can still contain a value that fails to parse for an unrelated reason
    # (here, "Apr 15 2026" — no comma, doesn't match any recognized format).
    # The downloadable report used to have a separate, buggier formatting
    # branch for "clean" columns that never looked at the flagged count at
    # all, so this value silently vanished from the report even though the
    # live on-screen text reported it correctly. This test locks in the fix:
    # the report must ALWAYS mention flagged values, regardless of whether
    # the column's day/month order needed a human decision.
    csv_data = (
        b"name,signup_date\n"
        b"Alice,2026-01-15\n"
        b"Bob,Apr 15 2026\n"
        b"Dave,2026-02-20\n"
    )

    at = AppTest.from_file(str(APP_PATH), default_timeout=60)
    at.run()
    at.get("file_uploader")[0].upload("signups.csv", csv_data, "text/csv")
    at.run()
    _select_date_column(at, "signup_date")

    assert not at.exception

    # Live on-screen line must mention the flagged value.
    live_line = next(w.value for w in at.markdown if w.value.startswith("Standardized"))
    assert "1" in live_line and "could not be parsed" in live_line

    # The downloadable report must ALSO mention it — this is the part that
    # was silently broken.
    report = next(m.value for m in at.markdown if "Data-cleaning report" in m.value)
    date_section = report.split("## Date standardization")[1].split("## Result")[0]
    assert "1" in date_section
    assert "could not be parsed" in date_section
    assert "signup_date" in date_section


def test_clean_column_with_no_flagged_values_still_reports_ok_count():
    # The counterpart case: when everything in a clean-order column parses
    # successfully, the report should say so plainly, with no phantom
    # "0 could not be parsed" noise and no missing count either.
    csv_data = b"name,signup_date\nAlice,2026-01-15\nDave,2026-02-20\n"

    at = AppTest.from_file(str(APP_PATH), default_timeout=60)
    at.run()
    at.get("file_uploader")[0].upload("signups.csv", csv_data, "text/csv")
    at.run()
    _select_date_column(at, "signup_date")

    assert not at.exception
    report = next(m.value for m in at.markdown if "Data-cleaning report" in m.value)
    date_section = report.split("## Date standardization")[1].split("## Result")[0]
    assert "Standardized **2** value(s)" in date_section
    assert "could not be parsed" not in date_section


def test_entity_matching_merges_confirmed_group_into_cleaned_output():
    # End-to-end: pick a vendor column, confirm the high-confidence Acme
    # group merge, and verify the CLEANED output (step 6) applied it while
    # leaving distinct/unrelated values alone.
    csv_data = (
        b'name,vendor\n'
        b'A,Acme Inc\n'
        b'B,ACME\n'
        b'C,"Acme, Inc."\n'
        b'D,Acme Consulting\n'
        b'E,Globex\n'
    )

    at = AppTest.from_file(str(APP_PATH), default_timeout=60)
    at.run()
    at.get("file_uploader")[0].upload("vendors.csv", csv_data, "text/csv")
    at.run()

    next(s for s in at.selectbox if s.label.startswith("Column to scan")).set_value(
        "vendor"
    )
    at.run()
    at.checkbox(key="entity_merge_high_vendor_0").set_value(True)
    at.run()
    assert not at.exception

    canonical = at.selectbox(key="entity_canon_vendor_0").value
    # Two 6-... err 5-row vendor frames exist (raw preview + cleaned); the
    # cleaned one is rendered last.
    vendor_frames = [
        d.value
        for d in at.dataframe
        if "vendor" in [str(c) for c in d.value.columns] and len(d.value) == 5
    ]
    cleaned_vendor = list(vendor_frames[-1]["vendor"])
    # Acme Inc / ACME / Acme, Inc. -> all merged to the chosen canonical.
    assert cleaned_vendor[0] == cleaned_vendor[1] == cleaned_vendor[2] == canonical
    # "Acme Consulting" (distinctive word) stays separate; "Globex" untouched.
    assert cleaned_vendor[3] == "Acme Consulting"
    assert cleaned_vendor[4] == "Globex"

    report = next(m.value for m in at.markdown if "Data-cleaning report" in m.value)
    entity_section = report.split("## Fuzzy entity matching")[1].split("## Result")[0]
    assert "Merged **1** high-confidence group(s)" in entity_section
    assert "user-confirmed" in entity_section
