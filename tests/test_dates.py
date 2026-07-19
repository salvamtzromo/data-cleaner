"""Tests for src/data_cleaner/dates.py — date standardization.

Each test targets one of the five outcomes standardize_dates() can produce
for a column: a clearly day-first order, a clearly month-first order, a
genuinely ambiguous order, a conflicting order, and an individually
unparseable value. These map directly to the scenarios explored in
explore.ipynb before this function was written.
"""

import pandas as pd

from data_cleaner.dates import standardize_dates


def test_clearly_dayfirst_column():
    # "13" can only be a day (no 13th month), so this proves day-first
    # for the whole column, including the otherwise-ambiguous rows.
    dates = pd.Series(["13/04/2026", "01/02/2026", "28/06/2026"])
    result = standardize_dates(dates)

    assert result.column_order == "dayfirst"
    assert not result.needs_user_input
    assert list(result.standardized) == ["2026-04-13", "2026-02-01", "2026-06-28"]
    assert list(result.row_status) == ["ok", "ok", "ok"]


def test_clearly_monthfirst_column():
    # "25" in the second slot can only be a day, which forces the first
    # slot to be the month for the whole column.
    dates = pd.Series(["04/25/2026", "02/01/2026", "06/28/2026"])
    result = standardize_dates(dates)

    assert result.column_order == "monthfirst"
    assert not result.needs_user_input
    assert list(result.standardized) == ["2026-04-25", "2026-02-01", "2026-06-28"]
    assert list(result.row_status) == ["ok", "ok", "ok"]


def test_genuinely_ambiguous_column():
    # Neither part of any value ever exceeds 12, so nothing in the column
    # proves the order. The function must refuse to guess.
    dates = pd.Series(["03/04/2026", "01/02/2026"])
    result = standardize_dates(dates)

    assert result.column_order == "ambiguous"
    assert result.needs_user_input is True
    assert list(result.row_status) == ["ambiguous_order", "ambiguous_order"]
    assert result.standardized.isna().all()


def test_conflicting_column():
    # "13" in the first slot forces dayfirst; "25" in the second slot of
    # another row forces monthfirst. The column contradicts itself.
    dates = pd.Series(["13/04/2026", "04/25/2026"])
    result = standardize_dates(dates)

    assert result.column_order == "conflict"
    assert result.needs_user_input is True
    assert list(result.row_status) == ["conflicting_order", "conflicting_order"]
    assert result.standardized.isna().all()


def test_unparseable_values_are_flagged_not_dropped_or_guessed():
    dates = pd.Series(["2026-04-03", "N/A", "Apr 3, 2026", "not a date"])
    result = standardize_dates(dates)

    # No order-dependent values here, so the column itself is fine.
    assert result.column_order == "not_applicable"
    assert not result.needs_user_input

    assert list(result.row_status) == ["ok", "unparseable", "ok", "unparseable"]
    assert list(result.standardized[[0, 2]]) == ["2026-04-03", "2026-04-03"]

    # Critically: the bad rows are still THERE (same length, same index),
    # just flagged — not dropped and not silently coerced into a fake date.
    assert len(result.standardized) == len(dates)
    assert pd.isna(result.standardized[1])
    assert pd.isna(result.standardized[3])


# --- Cases added after stress-testing against data/samples/messy_dates.csv ---
# The crafted tests above each isolate ONE scenario per column. Real files mix
# scenarios in the same column, which surfaces behavior the isolated tests
# can't: a contradiction anywhere sweeps in every ambiguous-style row, and a
# single self-contradictory value is enough to force a conflict alone. Both
# are locked in here so they're documented behavior, not accidental behavior.


def test_conflict_sweeps_in_individually_ambiguous_rows():
    # "13/04/2026" forces dayfirst; "04/25/2026" forces monthfirst — a real
    # conflict. "03/04/2026" is NOT itself contradictory (both parts <= 12,
    # it would just be "ambiguous" on its own) — but once the column proves
    # it mixes conventions, we can no longer trust ANY of its order-dependent
    # values, so it gets swept into "conflicting_order" too.
    dates = pd.Series(["13/04/2026", "04/25/2026", "03/04/2026"])
    result = standardize_dates(dates)

    assert result.column_order == "conflict"
    assert list(result.row_status) == [
        "conflicting_order",
        "conflicting_order",
        "conflicting_order",
    ]


def test_single_self_contradictory_value_forces_conflict():
    # "13/13/2026": the first slot (13) can only be a day, AND the second
    # slot (13) can also only be a day. One malformed value is enough to
    # prove the column contradicts itself — no second row needed.
    dates = pd.Series(["13/13/2026"])
    result = standardize_dates(dates)

    assert result.column_order == "conflict"
    assert result.needs_user_input is True
    assert list(result.row_status) == ["conflicting_order"]


def test_dot_separated_dates_are_treated_as_order_ambiguous():
    # "03.04.2026" carries the exact same day/month ambiguity as slash- or
    # dash-separated values — it must flow through the same column-wide
    # order inference, not be silently rejected as an unrecognized format.
    dates = pd.Series(["13.04.2026", "01.02.2026"])
    result = standardize_dates(dates)

    # "13" in the first slot of the first value proves dayfirst for the column.
    assert result.column_order == "dayfirst"
    assert list(result.standardized) == ["2026-04-13", "2026-02-01"]
    assert list(result.row_status) == ["ok", "ok"]


def test_informal_month_abbreviation_sept_is_recognized():
    # "Sept" is not ambiguous — it means September with certainty — it just
    # isn't the exact abbreviation Python's %b expects ("Sep"). This is a
    # deterministic spelling fix, not a guess.
    dates = pd.Series(["Sept 9, 2026"])
    result = standardize_dates(dates)

    assert list(result.standardized) == ["2026-09-09"]
    assert list(result.row_status) == ["ok"]


def test_calendar_invalid_dates_are_flagged_not_corrupted():
    # These are shaped like valid dates but aren't real calendar dates
    # (month 13; February 30th). They must be flagged, not silently
    # accepted as some nearby "close enough" date.
    dates = pd.Series(["2026-13-45", "2026-02-30"])
    result = standardize_dates(dates)

    assert list(result.row_status) == ["unparseable", "unparseable"]
    assert result.standardized.isna().all()


# --- force_order: applying a human's day-first/month-first decision ---


def test_force_order_resolves_an_ambiguous_column():
    # On its own this column is "ambiguous" (nothing proves the order). A
    # human tells us day-first; force_order must apply that instead of
    # refusing.
    dates = pd.Series(["03/04/2026", "01/02/2026"])

    assert standardize_dates(dates).column_order == "ambiguous"

    result = standardize_dates(dates, force_order="dayfirst")
    assert result.column_order == "dayfirst"
    assert result.needs_user_input is False
    assert list(result.standardized) == ["2026-04-03", "2026-02-01"]

    result_mf = standardize_dates(dates, force_order="monthfirst")
    assert list(result_mf.standardized) == ["2026-03-04", "2026-01-02"]


def test_force_order_still_flags_values_invalid_under_that_order():
    # "31/02/2026" read month-first would be month 31 — impossible. Forcing
    # month-first must flag it unparseable, not coerce it to something.
    dates = pd.Series(["31/02/2026"])
    result = standardize_dates(dates, force_order="monthfirst")

    assert list(result.row_status) == ["unparseable"]
    assert result.standardized.isna().all()


def test_force_order_rejects_invalid_argument():
    dates = pd.Series(["03/04/2026"])
    try:
        standardize_dates(dates, force_order="whatever")
        assert False, "expected ValueError for a bad force_order"
    except ValueError as e:
        assert "force_order" in str(e)
