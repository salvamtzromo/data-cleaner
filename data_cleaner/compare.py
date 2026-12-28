"""compare.py — find every cell the cleaning changed (the before/after view).

WHAT IT DOES:
- Compares the data right after header & junk removal ("before") with the
  cleaned file ("after"), cell by cell, matching rows by their index label.
- Returns one row per changed cell: which row, which column, the old value and
  the new one. Example: row 0, `order_date`, "03/04/2026" -> "2026-04-03".

WHY IT IS ITS OWN MODULE:
- It's pure pandas (no Streamlit), so it can be tested on its own, and the UI
  just displays what it returns. Like the rest of the engine, it is exact and
  deterministic: the same two tables always give the same list of changes.

DETAILS THAT MATTER:
- Values are compared as text, and blank / NaN / None all count as "", so a
  cell only shows up when its visible content really changed.
- Rows the user chose to drop as duplicates are not in "after", so they are not
  listed here. The duplicates step and the activity log already cover them.
"""

from __future__ import annotations

import pandas as pd

CHANGE_COLUMNS = ["row", "column", "before", "after"]


def _as_text(frame: pd.DataFrame) -> pd.DataFrame:
    """Every cell as a string, with missing values (NaN/None) as ""."""
    as_object = frame.astype(object)
    return as_object.where(as_object.notna(), "").astype(str)


def cell_changes(before: pd.DataFrame, after: pd.DataFrame) -> pd.DataFrame:
    """One row per changed cell, with columns: row, column, before, after.

    Only rows and columns present in BOTH tables are compared, in the order
    they appear in `after`.
    """
    before_rows = set(before.index)
    rows = [i for i in after.index if i in before_rows]
    cols = [c for c in after.columns if c in before.columns]
    if not rows or not cols:
        return pd.DataFrame(columns=CHANGE_COLUMNS)

    old = _as_text(before.loc[rows, cols])
    new = _as_text(after.loc[rows, cols])
    changed = old.ne(new)

    # Positions of the changed cells, in reading order. Finding them with numpy
    # (instead of looping over every cell) keeps files with 100,000+ rows fast.
    row_pos, col_pos = changed.to_numpy().nonzero()
    records = {
        "row": [rows[i] for i in row_pos],
        "column": [cols[j] for j in col_pos],
        "before": old.to_numpy()[row_pos, col_pos],
        "after": new.to_numpy()[row_pos, col_pos],
    }
    return pd.DataFrame(records, columns=CHANGE_COLUMNS)


def highlight_mask(after: pd.DataFrame, changes: pd.DataFrame) -> pd.DataFrame:
    """True/False table shaped like `after`: True where a cell was changed.

    The UI turns this into green cells, so the before/after view and the
    "what changed" list always agree (both come from `cell_changes`).
    """
    mask = pd.DataFrame(False, index=after.index, columns=after.columns)
    in_view = changes[changes["row"].isin(mask.index) & changes["column"].isin(mask.columns)]
    for row, column in zip(in_view["row"], in_view["column"]):
        mask.at[row, column] = True
    return mask
