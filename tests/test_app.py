"""Tests for app.py — the Streamlit UI layer.

Uses Streamlit's AppTest harness to actually run the app (not just import
it), simulate user interactions, and inspect what gets rendered. Kept small
and focused on regressions found by hand — this is not a full UI test suite.

The app uses sidebar navigation (one section shown at a time), so these tests
navigate via the sidebar buttons (`nav_<step>`) before interacting with a
section's widgets. The cleaned file / audit log / report are rebuilt every
rerun from the persistent decision store and stashed in session_state, so most
assertions read `session_state["cleaned" | "audit_log" | "report_md"]` rather
than depending on which section happens to be visible.
"""

import io
from pathlib import Path

import pandas as pd
from streamlit.testing.v1 import AppTest

APP_PATH = Path(__file__).resolve().parents[1] / "app.py"
XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _upload(at: AppTest, name: str, data: bytes) -> AppTest:
    at.run()
    at.get("file_uploader")[0].upload(name, data, "text/csv")
    at.run()
    return at


def _goto(at: AppTest, step: str) -> AppTest:
    """Click a sidebar navigation button and rerun."""
    at.button(key=f"nav_{step}").click()
    at.run()
    return at


def _report(at: AppTest) -> str:
    return at.session_state["report_md"]


def test_unparseable_date_value_is_reported_even_when_column_order_is_clean():
    # Regression test: a date column whose order is unambiguous ("clean")
    # can still contain a value that fails to parse for an unrelated reason
    # (here, "Apr 15 2026" — no comma, doesn't match any recognized format).
    # The report must ALWAYS mention flagged values, regardless of whether the
    # column's day/month order needed a human decision.
    csv_data = (
        b"name,signup_date\n"
        b"Alice,2026-01-15\n"
        b"Bob,Apr 15 2026\n"
        b"Dave,2026-02-20\n"
    )

    at = AppTest.from_file(str(APP_PATH), default_timeout=60)
    _upload(at, "signups.csv", csv_data)
    # "signup_date" is auto-detected as a date column, so it is already
    # standardized; the Dates section shows the on-screen feedback.
    _goto(at, "dates")
    assert not at.exception

    # Live on-screen feedback must mention the flagged value.
    live = [s.value for s in at.success if s.value.startswith("Standardized")]
    assert any("1" in m and "could not be parsed" in m for m in live)

    # The downloadable report must ALSO mention it — the part that was broken.
    date_section = _report(at).split("## Dates")[1].split("## Result")[0]
    assert "1" in date_section
    assert "could not be parsed" in date_section
    assert "signup_date" in date_section


def test_clean_column_with_no_flagged_values_still_reports_ok_count():
    # Counterpart: when everything in a clean-order column parses, the report
    # should say so plainly, with no phantom "could not be parsed" noise.
    csv_data = b"name,signup_date\nAlice,2026-01-15\nDave,2026-02-20\n"

    at = AppTest.from_file(str(APP_PATH), default_timeout=60)
    _upload(at, "signups.csv", csv_data)
    _goto(at, "dates")

    assert not at.exception
    date_section = _report(at).split("## Dates")[1].split("## Result")[0]
    assert "Standardized **2** value(s)" in date_section
    assert "could not be parsed" not in date_section


def test_entity_matching_merges_confirmed_group_into_cleaned_output():
    # End-to-end: pick a vendor column, confirm the high-confidence Acme group
    # merge, and verify the CLEANED output applied it while leaving
    # distinct/unrelated values alone.
    csv_data = (
        b'name,vendor\n'
        b'A,Acme Inc\n'
        b'B,ACME\n'
        b'C,"Acme, Inc."\n'
        b'D,Acme Consulting\n'
        b'E,Globex\n'
    )

    at = AppTest.from_file(str(APP_PATH), default_timeout=60)
    _upload(at, "vendors.csv", csv_data)
    _goto(at, "entity")
    at.multiselect(key="w_entity_cols").set_value(["vendor"])
    at.run()
    canonical = at.selectbox(key="w_entity_high_canon_vendor_0").value
    at.checkbox(key="w_entity_high_merge_vendor_0").set_value(True)
    at.run()
    assert not at.exception

    cleaned_vendor = list(at.session_state["cleaned"]["vendor"])
    # Acme Inc / ACME / Acme, Inc. -> all merged to the chosen canonical.
    assert cleaned_vendor[0] == cleaned_vendor[1] == cleaned_vendor[2] == canonical
    # "Acme Consulting" (distinctive word) stays separate; "Globex" untouched.
    assert cleaned_vendor[3] == "Acme Consulting"
    assert cleaned_vendor[4] == "Globex"

    entity_section = _report(at).split("## Name spellings")[1].split("## Result")[0]
    assert "**1** clear match(es)" in entity_section
    assert "user-confirmed" in entity_section


def test_each_user_action_produces_an_audit_log_entry():
    # Drive a date-order choice, a duplicate strategy, and an entity merge
    # across different sidebar sections, then inspect the audit log to confirm
    # every action type was recorded — and that decisions persist across
    # navigation into the final aggregated result.
    from data_cleaner.audit import (
        ACTION_DATE,
        ACTION_DUPLICATES,
        ACTION_ENTITY,
        ACTION_HEADER,
        ACTION_MISSING,
        ACTION_RESULT,
        ACTION_SOURCE,
    )

    # Title rows -> header auto-detected below them; ambiguous date + a
    # duplicate + a mergeable vendor group, all in one file.
    csv_data = (
        b"Some Company\n"
        b"Q1 Report\n"
        b"\n"
        b"vendor,signup_date\n"
        b"Acme Inc,03/04/2026\n"
        b"ACME,01/02/2026\n"
        b"Acme Inc,03/04/2026\n"
    )

    at = AppTest.from_file(str(APP_PATH), default_timeout=60)
    _upload(at, "data.csv", csv_data)

    # Dates: signup_date is ambiguous -> choose day-first.
    _goto(at, "dates")
    at.radio(key="w_date_order_signup_date").set_value(
        "Day-first — 03/04 = 3 April (DD/MM/YYYY)"
    )
    at.run()

    # Duplicates: the repeated Acme Inc row -> keep first.
    _goto(at, "duplicates")
    at.radio(key="w_dup_strategy_label").set_value("Keep the first row of each group")
    at.run()

    # Entity: merge the Acme high-confidence group on the vendor column.
    _goto(at, "entity")
    at.multiselect(key="w_entity_cols").set_value(["vendor"])
    at.run()
    at.checkbox(key="w_entity_high_merge_vendor_0").set_value(True)
    at.run()
    assert not at.exception

    audit = at.session_state["audit_log"]
    recorded_actions = {e.action for e in audit}
    for action in (
        ACTION_SOURCE,
        ACTION_HEADER,
        ACTION_MISSING,
        ACTION_DUPLICATES,
        ACTION_DATE,
        ACTION_ENTITY,
        ACTION_RESULT,
    ):
        assert action in recorded_actions, f"missing {action} entry"

    # Spot-check the recorded content matches the decisions made — and that
    # decisions made on earlier sections survived navigating away.
    assert audit.first(ACTION_HEADER).details["header_row"] == 3
    assert audit.first(ACTION_DATE).details["order"] == "dayfirst"
    assert audit.first(ACTION_DUPLICATES).details["strategy"] == "first"
    assert audit.first(ACTION_DUPLICATES).details["removed"] == 1
    assert audit.first(ACTION_ENTITY).details["high_merged"] == 1

    # The Activity log section renders when navigated to.
    _goto(at, "log")
    assert any("Activity log" in t.value for t in at.title)


def test_entity_merge_on_one_column_survives_reviewing_a_second_column():
    # The bug this fixes: switching which column you review used to wipe merge
    # decisions on the first column. Now decisions are stored per column.
    csv_data = (
        b"vendor,category\n"
        b"Acme Inc,Retail\n"
        b"ACME,retail\n"
        b'"Acme, Inc.",RETAIL\n'
        b"Globex,Wholesale\n"
    )

    at = AppTest.from_file(str(APP_PATH), default_timeout=60)
    _upload(at, "two.csv", csv_data)
    _goto(at, "entity")
    at.multiselect(key="w_entity_cols").set_value(["vendor", "category"])
    at.run()

    # Merge the Acme group on 'vendor'.
    at.checkbox(key="w_entity_high_merge_vendor_0").set_value(True)
    at.run()
    # Then merge the Retail group on 'category' — the second column reviewed.
    at.checkbox(key="w_entity_high_merge_category_0").set_value(True)
    at.run()
    assert not at.exception

    # The FIRST column's decision must still be present after working the second.
    decisions = at.session_state["dec"]["entity_high_merge"]
    assert decisions.get("vendor", {}).get(0) is True
    assert decisions.get("category", {}).get(0) is True

    # And the cleaned output reflects merges from BOTH columns at once.
    cleaned = at.session_state["cleaned"]
    vendor = list(cleaned["vendor"])
    category = list(cleaned["category"])
    assert vendor[0] == vendor[1] == vendor[2]  # Acme variants merged
    assert category[0] == category[1] == category[2]  # Retail variants merged
    assert vendor[3] == "Globex" and category[3] == "Wholesale"  # untouched

    # The report records BOTH columns (one entry each).
    entity_section = _report(at).split("## Name spellings")[1].split("## Result")[0]
    assert "`vendor`" in entity_section
    assert "`category`" in entity_section


def test_audit_records_one_entity_entry_per_reviewed_column():
    from data_cleaner.audit import ACTION_ENTITY

    csv_data = (
        b"vendor,category\n"
        b"Acme Inc,Retail\n"
        b"ACME,retail\n"
        b"Globex,Wholesale\n"
    )

    at = AppTest.from_file(str(APP_PATH), default_timeout=60)
    _upload(at, "two.csv", csv_data)
    _goto(at, "entity")
    at.multiselect(key="w_entity_cols").set_value(["vendor", "category"])
    at.run()
    at.checkbox(key="w_entity_high_merge_vendor_0").set_value(True)
    at.run()
    assert not at.exception

    entity_entries = at.session_state["audit_log"].for_action(ACTION_ENTITY)
    # One entry per selected column, keyed by column name.
    by_col = {e.details["column"]: e.details for e in entity_entries}
    assert set(by_col) == {"vendor", "category"}
    assert by_col["vendor"]["high_merged"] == 1     # confirmed
    assert by_col["category"]["high_merged"] == 0   # selected but not merged


# --- Date order reset (a column's day/month choice was previously permanent) ---

_TWO_AMBIGUOUS_DATES_CSV = (
    b"name,date_a,date_b\n"
    b"A,03/04/2026,01/02/2026\n"
    b"B,01/02/2026,03/04/2026\n"
)


def test_date_order_can_be_reset_and_rechosen():
    at = AppTest.from_file(str(APP_PATH), default_timeout=60)
    _upload(at, "two_dates.csv", _TWO_AMBIGUOUS_DATES_CSV)
    _goto(at, "dates")
    at.multiselect(key="w_date_cols").set_value(["date_a"])
    at.run()

    # First decision: day-first.
    at.radio(key="w_date_order_date_a").set_value(
        "Day-first — 03/04 = 3 April (DD/MM/YYYY)"
    )
    at.run()
    assert not at.exception
    assert at.session_state["dec"]["date_order"]["date_a"].startswith("Day-first")
    cleaned = at.session_state["cleaned"]
    assert list(cleaned["date_a"]) == ["2026-04-03", "2026-02-01"]  # day-first result

    # The reset control must be present now that an order was chosen...
    reset_btn = at.button(key="reset_date_order_date_a")
    assert reset_btn is not None
    reset_btn.click()
    at.run()

    # ...and clicking it must bring back the undecided radio, not a
    # pre-filled one, with the decision gone from the store.
    assert "date_a" not in at.session_state["dec"]["date_order"]
    radio = at.radio(key="w_date_order_date_a")
    assert radio.value == "Not yet decided"

    # Second decision: month-first — the OPPOSITE of the first choice.
    radio.set_value("Month-first — 03/04 = March 4 (MM/DD/YYYY)")
    at.run()
    assert not at.exception

    # The cleaned output must reflect the NEW choice, not the original one.
    cleaned = at.session_state["cleaned"]
    assert list(cleaned["date_a"]) == ["2026-03-04", "2026-01-02"]  # month-first result


def test_resetting_one_column_does_not_disturb_another_column_or_another_section():
    at = AppTest.from_file(str(APP_PATH), default_timeout=60)
    _upload(at, "two_dates.csv", _TWO_AMBIGUOUS_DATES_CSV)

    # Set an unrelated decision in another section first. (dup_scope is
    # unconditional, unlike the dup_strategy_label radio which only appears
    # once duplicates are actually found — this CSV has none.)
    _goto(at, "duplicates")
    at.segmented_control(key="w_dup_scope").set_value("A subset of columns")
    at.run()

    # Decide both date columns, with DIFFERENT orders.
    _goto(at, "dates")
    at.multiselect(key="w_date_cols").set_value(["date_a", "date_b"])
    at.run()
    at.radio(key="w_date_order_date_a").set_value(
        "Day-first — 03/04 = 3 April (DD/MM/YYYY)"
    )
    at.run()
    at.radio(key="w_date_order_date_b").set_value(
        "Month-first — 03/04 = March 4 (MM/DD/YYYY)"
    )
    at.run()
    date_b_choice_before = at.session_state["dec"]["date_order"]["date_b"]
    dup_choice_before = at.session_state["dec"]["dup_scope"]

    # Reset ONLY date_a.
    at.button(key="reset_date_order_date_a").click()
    at.run()
    assert not at.exception

    # date_a is back to undecided...
    assert "date_a" not in at.session_state["dec"]["date_order"]
    # ...but date_b's decision and the unrelated duplicates decision are BOTH
    # completely untouched.
    assert at.session_state["dec"]["date_order"]["date_b"] == date_b_choice_before
    assert at.session_state["dec"]["dup_scope"] == dup_choice_before
    cleaned = at.session_state["cleaned"]
    assert list(cleaned["date_b"]) == ["2026-01-02", "2026-03-04"]  # still month-first


def test_removing_a_date_column_clears_its_decision_so_readding_starts_fresh():
    at = AppTest.from_file(str(APP_PATH), default_timeout=60)
    _upload(at, "two_dates.csv", _TWO_AMBIGUOUS_DATES_CSV)
    _goto(at, "dates")
    at.multiselect(key="w_date_cols").set_value(["date_a"])
    at.run()
    at.radio(key="w_date_order_date_a").set_value(
        "Day-first — 03/04 = 3 April (DD/MM/YYYY)"
    )
    at.run()
    assert "date_a" in at.session_state["dec"]["date_order"]

    # Remove date_a from the multiselect entirely (not a reset click).
    at.multiselect(key="w_date_cols").set_value([])
    at.run()
    assert not at.exception
    assert "date_a" not in at.session_state["dec"]["date_order"]
    assert f"w_date_order_date_a" not in at.session_state

    # Re-add it: it must start fresh (pending), not silently reuse day-first.
    at.multiselect(key="w_date_cols").set_value(["date_a"])
    at.run()
    from data_cleaner.audit import ACTION_DATE

    date_a_entry = next(
        e for e in at.session_state["audit_log"].for_action(ACTION_DATE)
        if e.details["column"] == "date_a"
    )
    assert date_a_entry.details["status"] == "pending"
    assert at.radio(key="w_date_order_date_a").value == "Not yet decided"


def test_sample_data_button_loads_the_demo_file_and_runs_every_step():
    # Visitors to the live app rarely have a messy file handy. One click must
    # load the bundled sample and run the same pipeline as a real upload.
    at = AppTest.from_file(str(APP_PATH), default_timeout=60)
    at.run()
    at.button(key="load_sample").click()
    at.run()

    assert not at.exception
    assert at.session_state["file_name"] == "demo_sales.csv"
    # Header row found, 3 junk rows (blank + SUBTOTAL + TOTAL) dropped.
    assert len(at.session_state["cleaned"]) == 12
    assert "demo_sales.csv" in _report(at)


def test_excel_with_two_sheets_lets_you_pick_which_one_to_clean():
    # Workbooks often keep one table per tab (one per team, per month...).
    # The app must not silently clean only the first tab: it offers a picker,
    # and choosing another tab cleans that tab instead.
    buffer = io.BytesIO()
    with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
        pd.DataFrame({"name": ["Ana Ruiz", "Ben Cole"], "grad_year": ["2019", "2020"]}).to_excel(
            writer, sheet_name="Soccer", index=False)
        pd.DataFrame({"name": ["Cam Diaz", "Dee Park", "Eli Ford"],
                      "grad_year": ["2021", "2022", "2023"]}).to_excel(
            writer, sheet_name="Tennis", index=False)

    at = AppTest.from_file(str(APP_PATH), default_timeout=60)
    at.run()
    at.get("file_uploader")[0].upload("teams.xlsx", buffer.getvalue(), XLSX_MIME)
    at.run()
    assert not at.exception
    assert at.session_state["cleaned"]["name"].tolist() == ["Ana Ruiz", "Ben Cole"]

    at.selectbox(key="sheet_choice").select("Tennis").run()

    assert not at.exception
    assert at.session_state["cleaned"]["name"].tolist() == ["Cam Diaz", "Dee Park", "Eli Ford"]
    assert "(sheet: Tennis)" in _report(at)


def test_app_recovers_when_the_server_still_has_old_package_code_in_memory(monkeypatch):
    # After a deploy, Streamlit runs the new app.py while Python may still hold
    # the previous data_cleaner modules. That crashed the live app with
    # "cannot import name 'list_sheets'". Recreate an outdated module and check
    # that the app reloads the package instead of crashing.
    import sys

    import data_cleaner
    from data_cleaner import ingest as ingest_module

    monkeypatch.setattr(data_cleaner, "_source_stamp", "from an older deploy", raising=False)
    monkeypatch.delattr(ingest_module, "list_sheets")
    before = {n: m for n, m in sys.modules.items() if n.split(".")[0] == "data_cleaner"}
    try:
        at = AppTest.from_file(str(APP_PATH), default_timeout=60)
        at.run()
        assert not at.exception
    finally:
        sys.modules.update(before)


def _sample(at: AppTest) -> AppTest:
    at.run()
    at.button(key="load_sample").click()
    at.run()
    return at


def test_choosing_to_keep_duplicates_counts_as_a_decision():
    # "Keep every copy" used to look the same as "not decided yet", so the step
    # asked for input forever.
    at = _sample(AppTest.from_file(str(APP_PATH), default_timeout=60))
    _goto(at, "duplicates")
    assert at.radio(key="w_dup_strategy_label").value is None
    assert "needs you" in at.button(key="nav_duplicates").label

    at.radio(key="w_dup_strategy_label").set_value("Do not remove — report only")
    at.run()
    assert not at.exception
    assert "all kept" in at.button(key="nav_duplicates").label
    assert len(at.session_state["cleaned"]) == 12


def test_name_step_suggests_the_right_column_and_combines_every_group():
    at = _sample(AppTest.from_file(str(APP_PATH), default_timeout=60))
    _goto(at, "entity")
    suggested = [b.key for b in at.button if str(b.key).startswith("suggest_")]
    assert suggested == ["suggest_customer"]  # not IDs, dates, regions or amounts

    at.button(key="suggest_customer").click()
    at.run()
    at.button(key="merge_all_customer").click()
    at.run()
    assert not at.exception
    customers = set(at.session_state["cleaned"]["customer"])
    assert len(customers) == 6  # Acme, Beta, Gamma, Delta Ltd, Echo, Delta Logistics
    assert {"Delta Ltd", "Delta Logistics"} <= customers  # the unsure pair stays apart


def test_changes_are_listed_with_the_row_numbers_of_the_uploaded_file():
    at = _sample(AppTest.from_file(str(APP_PATH), default_timeout=60))
    _goto(at, "result")
    assert not at.exception
    listed = next(d.value for d in at.dataframe if "Before" in d.value.columns)
    first = listed.iloc[0]
    # Order 1001 is on row 6 of demo_sales.csv, below the titles and header.
    assert (first["Row"], first["Before"], first["After"]) == (6, "03/04/2026", "2026-04-03")
