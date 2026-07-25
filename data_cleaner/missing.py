"""missing.py — detect and report missing values.

WILL DO:
- Count and locate missing values per column (and overall).
- Recognize disguised missings ("", "N/A", "null", "-", whitespace-only) and
  normalize them to a true NaN so counts are honest.
- Report missingness; propose handling strategies (drop / fill / leave) for the
  user to choose. It reports and proposes — it does not decide.

DETERMINISTIC BY DESIGN:
- Counting and locating nulls is exact arithmetic — no AI. Deciding *how* to
  fill is a user/policy choice, not an LLM guess.
"""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

# Placeholder text people type instead of leaving a field genuinely blank.
# Compared case-insensitively, after stripping surrounding whitespace. This
# is an EXACT lookup, not a guess — kept public and small on purpose, so
# what counts as "missing" is visible and auditable rather than hidden
# inside a function, and easy to extend deliberately later if a real file
# turns up another common placeholder.
PLACEHOLDER_TOKENS = frozenset(
    {
        "n/a",
        "na",
        "none",
        "null",
        "nil",
        "nan",
        "-",
    }
)


@dataclass
class MissingReport:
    """Result of scanning a DataFrame for missing values.

    missing_mask : pd.DataFrame
        Same shape, index, and columns as the input. True where a cell
        counts as missing (see find_missing's docstring for what qualifies).
    column_summary : pd.DataFrame
        One row per input column, columns "missing_count" and
        "missing_percent" (0-100, rounded to 2 decimals) — the per-column
        view: how much of each column is missing.
    row_missing_count : pd.Series
        Same index as the input. Number of missing cells in that row (0 if
        none) — the per-row view: how many fields did this specific record
        leave blank.
    row_missing_columns : pd.Series
        Same index as the input. List of column names that are missing in
        that row ([] if none) — which specific fields, not just how many.
    """

    missing_mask: pd.DataFrame
    column_summary: pd.DataFrame
    row_missing_count: pd.Series
    row_missing_columns: pd.Series

    @property
    def total_missing(self) -> int:
        """Total number of missing cells across the whole DataFrame."""
        return int(self.missing_mask.to_numpy().sum())

    @property
    def rows_with_missing(self) -> pd.Index:
        """Index labels of every row that has at least one missing value."""
        return self.row_missing_count[self.row_missing_count > 0].index


def find_missing(df: pd.DataFrame) -> MissingReport:
    """Detect missing values in a DataFrame — detection and reporting only.

    What counts as "missing": not just true nulls (NaN/None/NaT), but also
    values that are missing in every practical sense even though they aren't
    literally null:
      - empty strings ("")
      - whitespace-only strings ("   ")
      - common placeholder text people type instead of leaving a field
        blank, checked case-insensitively after stripping whitespace (see
        PLACEHOLDER_TOKENS — e.g. "N/A", "None", "-", "NULL")

    Why bother with the placeholder text at all, rather than just calling
    `df.isna()`: a raw null count on real-world data lies. Someone who
    typed "N/A" into a spreadsheet cell meant exactly the same thing as
    someone who left it truly blank — but `df.isna()` would count only the
    second person's row as missing. Undercounting missingness this way
    means the diagnosis the user sees is wrong before any cleaning even
    starts.

    Why this is still deterministic, not a judgment call: every string in
    PLACEHOLDER_TOKENS is an exact, case-insensitive match against a fixed,
    visible list — not a guess about what a value "probably" means. A typo
    like "N/A " with a stray extra letter, or a genuinely ambiguous value,
    is left alone rather than swept in by pattern-matching.

    Why nothing is filled in or dropped here: exactly the same reasoning as
    dates.py and duplicates.py. Missing does not tell you WHY a value is
    missing — a blank "cancellation_date" column might correctly mean "not
    cancelled," not an error to fix. Only a human with context on the data
    can decide the right handling (drop the row, fill with a default, leave
    it) — this function's job ends at detecting and reporting missingness,
    never at deciding what to do about it.

    The input DataFrame is never modified: `missing_mask` is a new
    DataFrame built via `.map()`, not an in-place transformation.

    Parameters
    ----------
    df : pd.DataFrame
        The data to scan.

    Returns
    -------
    MissingReport
    """
    missing_mask = df.map(_is_missing_value)

    missing_count = missing_mask.sum(axis=0)
    if len(df) > 0:
        missing_percent = (missing_count / len(df) * 100).round(2)
    else:
        missing_percent = missing_count.astype(float)  # all zero, empty df
    column_summary = pd.DataFrame(
        {
            "missing_count": missing_count,
            "missing_percent": missing_percent,
        }
    )

    row_missing_count = missing_mask.sum(axis=1)
    row_missing_columns = missing_mask.apply(
        lambda row: list(row.index[row]), axis=1
    )

    return MissingReport(
        missing_mask=missing_mask,
        column_summary=column_summary,
        row_missing_count=row_missing_count,
        row_missing_columns=row_missing_columns,
    )


def _is_missing_value(value) -> bool:
    """Return True if a single cell counts as missing (see find_missing)."""
    if pd.isna(value):
        return True
    if isinstance(value, str):
        stripped = value.strip()
        if stripped == "":
            return True
        if stripped.lower() in PLACEHOLDER_TOKENS:
            return True
    return False
