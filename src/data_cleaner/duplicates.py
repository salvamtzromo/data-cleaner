"""duplicates.py — detect exact duplicate rows.

WILL DO:
- Find rows that are exact duplicates (optionally scoped to a subset of key
  columns).
- Report which rows duplicate which, and propose which copy to keep.
- Remove duplicates only after user approval.

DETERMINISTIC BY DESIGN:
- "Exact duplicate" is an exact equality check — pure code, fully reproducible.
- Fuzzy "these two rows are probably the same entity" is a different, harder
  problem and lives in entity_matching.py, not here. Keep the exact and the
  fuzzy notions of "duplicate" strictly separate.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Sequence

import pandas as pd


@dataclass
class DuplicateResult:
    """Result of scanning a DataFrame for exact duplicate rows.

    is_duplicate : pd.Series
        Same index as the input. True for every row that has at least one
        exact match elsewhere (after normalization) — including the FIRST
        occurrence, not just later copies. Nothing is designated "the
        original" by this function; that's a decision for the user.
    group_id : pd.Series
        Same index as the input. Rows that duplicate each other share the
        same integer id; rows with no duplicate get pd.NA. This is what lets
        you say "rows 4, 9, and 15 are all copies of each other" rather than
        just "these rows are duplicated" with no sense of which go together.
    groups : list[list]
        The same grouping as group_id, as a list of row-index-label lists,
        one list per duplicate set — convenient for iterating in code or a
        UI without re-deriving groups from group_id.
    subset : list[str] or None
        The columns that were compared. None means every column (full-row
        duplicates).
    """

    is_duplicate: pd.Series
    group_id: pd.Series
    groups: list
    subset: Optional[list]

    @property
    def duplicate_count(self) -> int:
        """Number of rows flagged as part of some duplicate group."""
        return int(self.is_duplicate.sum())


def find_duplicates(
    df: pd.DataFrame, subset: Optional[Sequence[str]] = None
) -> DuplicateResult:
    """Find exact duplicate rows in a DataFrame, without deleting anything.

    Two modes, controlled by `subset`:
      - subset=None (default): a row is a duplicate only if EVERY column
        matches another row — a full-row duplicate.
      - subset=["col_a", "col_b"]: a row is a duplicate if just those
        columns match another row, even if the rest of the row differs.
        Useful for "same person entered twice" checks like ["email"] or
        ["name", "email"].

    Normalization (comparison-only): before comparing, string values are
    stripped of surrounding whitespace and lowercased — but ONLY inside this
    function's internal comparison copy. The DataFrame you pass in is never
    modified, and the values reported back (via the original df, indexed by
    is_duplicate/group_id) are exactly what you gave us.

    Why normalize at all: "John Smith", "john smith", and " John Smith "
    are, for duplicate-detection purposes, the same value — the differences
    are formatting noise (a trailing space from a copy-paste, inconsistent
    casing from two different data-entry sources), not information that
    distinguishes one real-world record from another. Treating them as
    different rows would under-count duplicates for a reason that has
    nothing to do with the data being genuinely different.

    This is still an EXACT match after normalization, not a fuzzy one:
    "John Smith" and "John Smyth" are left alone here — recognizing that
    those are probably the same person despite the typo is a judgment call,
    and that harder, genuinely fuzzy problem belongs in entity_matching.py,
    not here. This function only removes formatting noise; it never guesses
    at meaning.

    Why nothing is deleted automatically: two identical rows are not always
    an error. They could be two separate, legitimate transactions that
    happen to have identical fields (e.g. two $5 coffee purchases on the
    same card on the same day). Only a human looking at the row in context
    can judge whether a "duplicate" is a data-entry error or a real
    coincidence — auto-deleting would risk silently destroying real data,
    which is exactly what our human-approved principle exists to prevent.
    This function's job ends at detecting and reporting; removal is a
    separate, explicit, user-approved step.

    Parameters
    ----------
    df : pd.DataFrame
        The data to scan.
    subset : sequence of str, optional
        Column names to compare. If omitted, every column is compared.

    Returns
    -------
    DuplicateResult
    """
    columns = list(subset) if subset is not None else list(df.columns)

    missing = [c for c in columns if c not in df.columns]
    if missing:
        raise KeyError(f"subset column(s) not found in DataFrame: {missing}")

    normalized = pd.DataFrame(
        {col: _normalize_for_comparison(df[col]) for col in columns},
        index=df.index,
    )

    # keep=False marks EVERY row that has at least one match elsewhere,
    # including the first occurrence — we don't decide which copy is "the
    # original" here, we just report who has copies.
    is_duplicate = normalized.duplicated(keep=False)
    is_duplicate.name = "is_duplicate"

    group_id = pd.Series(pd.array([pd.NA] * len(df), dtype="Int64"), index=df.index)
    groups: list = []

    if is_duplicate.any():
        duplicated_rows = normalized.loc[is_duplicate]
        # dropna=False matters here: without it, pandas silently drops any
        # group whose key contains NaN — which would hide rows that are
        # duplicates of each other specifically BECAUSE they share the same
        # missing value in a compared column.
        for _, group_df in duplicated_rows.groupby(columns, dropna=False):
            idx_list = list(group_df.index)
            groups.append(idx_list)
            group_id.loc[idx_list] = len(groups)

    return DuplicateResult(
        is_duplicate=is_duplicate,
        group_id=group_id,
        groups=groups,
        subset=list(subset) if subset is not None else None,
    )


def _normalize_for_comparison(series: pd.Series) -> pd.Series:
    """Strip + lowercase string values for comparison; leave everything else.

    Only touches values that are actual `str` instances, so real missing
    values (NaN/None) and non-string columns (numbers, dates already
    standardized elsewhere) pass through untouched.
    """
    return series.map(lambda v: v.strip().lower() if isinstance(v, str) else v)
