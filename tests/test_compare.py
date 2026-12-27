"""Tests for data_cleaner/compare.py — the before/after cell comparison.

Covers: a changed date and a merged name are both found, unchanged cells and
blank-vs-NaN are not reported, dropped duplicate rows are skipped, and the
highlight mask marks exactly the changed cells.
"""

import numpy as np
import pandas as pd

from data_cleaner.compare import cell_changes, highlight_mask


def _before():
    return pd.DataFrame(
        {
            "customer": ["Acme Inc", "ACME", "Beta LLC"],
            "order_date": ["03/04/2026", "2026-04-05", "13/04/2026"],
            "amount": ["100", "", "175"],
        }
    )


def test_finds_changed_dates_and_merged_names():
    after = _before()
    after["order_date"] = ["2026-04-03", "2026-04-05", "2026-04-13"]
    after.loc[1, "customer"] = "Acme Inc"

    changes = cell_changes(_before(), after)

    assert list(changes.columns) == ["row", "column", "before", "after"]
    assert changes.to_dict("records") == [
        {"row": 0, "column": "order_date", "before": "03/04/2026", "after": "2026-04-03"},
        {"row": 1, "column": "customer", "before": "ACME", "after": "Acme Inc"},
        {"row": 2, "column": "order_date", "before": "13/04/2026", "after": "2026-04-13"},
    ]


def test_no_changes_gives_an_empty_table_with_the_right_columns():
    changes = cell_changes(_before(), _before())

    assert changes.empty
    assert list(changes.columns) == ["row", "column", "before", "after"]


def test_blank_and_nan_count_as_the_same_value():
    # A blank cell that becomes NaN (or the reverse) isn't a visible change,
    # so it must not show up as one.
    after = _before()
    after.loc[1, "amount"] = np.nan

    assert cell_changes(_before(), after).empty


def test_rows_dropped_as_duplicates_are_skipped():
    # Row 1 was removed from the cleaned file; only rows still in it compare.
    after = _before().drop(index=1)
    after.loc[2, "order_date"] = "2026-04-13"

    changes = cell_changes(_before(), after)

    assert changes["row"].tolist() == [2]


def test_highlight_mask_marks_exactly_the_changed_cells():
    after = _before()
    after.loc[0, "order_date"] = "2026-04-03"
    mask = highlight_mask(after, cell_changes(_before(), after))

    assert mask.shape == after.shape
    assert mask.to_numpy().sum() == 1
    assert bool(mask.at[0, "order_date"])
