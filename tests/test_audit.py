"""Tests for src/data_cleaner/audit.py and report.py.

Covers the audit log structure itself, and that report.py renders a report
that accurately reflects the log's recorded contents (log is the single
source of truth for the report).
"""

from data_cleaner.audit import (
    ACTION_DATE,
    ACTION_DUPLICATES,
    ACTION_ENTITY,
    ACTION_HEADER,
    ACTION_MISSING,
    ACTION_RESULT,
    ACTION_SOURCE,
    AuditLog,
)
from data_cleaner.report import build_report


def _populated_log() -> AuditLog:
    """A log with one entry of every action type, as app.py would record."""
    audit = AuditLog()
    audit.record(ACTION_SOURCE, "loaded", filename="messy.csv", rows=12, cols=4)
    audit.record(
        ACTION_HEADER,
        "header set",
        header_row=4,
        metadata_removed=4,
        junk=[[7, "blank separator row"], [8, "summary row (contains a 'total'/'subtotal' keyword)"]],
    )
    audit.record(
        ACTION_MISSING,
        "missing diagnosed",
        total=3,
        rows_with_missing=2,
        columns=[{"name": "email", "count": 3, "percent": 25.0}],
    )
    audit.record(
        ACTION_DUPLICATES,
        "dupes",
        count=2,
        groups=1,
        scope="all columns",
        strategy="first",
        removed=1,
    )
    audit.record(
        ACTION_DATE,
        "date col",
        column="order_date",
        status="standardized",
        order="dayfirst",
        ok=3,
        flagged=1,
    )
    audit.record(
        ACTION_ENTITY,
        "entities",
        column="vendor",
        high_merged=1,
        ambiguous_merged=0,
    )
    audit.record(ACTION_RESULT, "done", rows=4, cols=4)
    return audit


def test_record_appends_structured_entries():
    audit = AuditLog()
    entry = audit.record(ACTION_SOURCE, "loaded X", filename="x.csv", rows=5, cols=2)

    assert len(audit) == 1
    assert entry.action == ACTION_SOURCE
    assert entry.summary == "loaded X"
    assert entry.details == {"filename": "x.csv", "rows": 5, "cols": 2}
    assert entry.timestamp is not None


def test_for_action_and_first_filter_by_type():
    audit = AuditLog()
    audit.record(ACTION_DATE, "a", column="c1")
    audit.record(ACTION_DATE, "b", column="c2")
    audit.record(ACTION_RESULT, "done", rows=1, cols=1)

    assert len(audit.for_action(ACTION_DATE)) == 2
    assert audit.first(ACTION_DATE).details["column"] == "c1"
    assert audit.first(ACTION_MISSING) is None


def test_report_reflects_every_action_in_the_log():
    report = build_report(_populated_log())

    # Source line.
    assert "messy.csv" in report
    assert "12 rows × 4 columns" in report
    # Header / junk.
    assert "Header located on raw row **4**" in report
    assert "Raw row 7: blank separator row" in report
    # Missing.
    assert "Detected **3** missing values" in report
    assert "| email | 3 | 25.0% |" in report
    # Duplicates.
    assert "removed **1** duplicate row(s)" in report
    # Dates.
    assert "### `order_date`" in report
    assert "Order used: **dayfirst**" in report
    assert "could not be parsed" in report  # flagged=1
    # Entities.
    assert "Scanned column `vendor`" in report
    assert "Merged **1** high-confidence group(s)" in report
    # Result.
    assert "Cleaned file: **4 rows × 4 columns**" in report


def test_report_renders_empty_states_when_actions_absent():
    audit = AuditLog()
    audit.record(ACTION_SOURCE, "loaded", filename="x.csv", rows=2, cols=1)
    audit.record(ACTION_RESULT, "done", rows=2, cols=1)

    report = build_report(audit)

    assert "No columns were selected for date standardization." in report
    assert "Not run (no column selected)." in report  # entity section


def test_report_changes_when_the_log_changes():
    # The report is a pure function of the log: change a recorded detail and
    # the rendered report must change to match. This is what "the report
    # reflects the audit log" means concretely.
    base = _populated_log()
    report_before = build_report(base)
    assert "removed **1** duplicate row(s)" in report_before

    # Rebuild with a different duplicate outcome.
    changed = AuditLog()
    for e in base:
        if e.action == ACTION_DUPLICATES:
            changed.record(
                ACTION_DUPLICATES, "dupes", count=2, groups=1,
                scope="all columns", strategy="none", removed=0,
            )
        else:
            changed.record(e.action, e.summary, **e.details)

    report_after = build_report(changed)
    assert "removed **1** duplicate row(s)" not in report_after
    assert "kept all rows" in report_after
