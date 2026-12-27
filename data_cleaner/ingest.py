"""ingest.py — find the real header row and strip junk BEFORE cleaning.

WHY THIS EXISTS:
Real-world spreadsheets rarely start with the header on row 1. They open with
title/metadata rows — a company name, a report title, "Period: April 2026" —
and they sprinkle SUBTOTAL/TOTAL and blank separator rows *inside* the data.
If we blindly treat row 1 as the header (what pandas does by default), every
downstream step is poisoned: column names become "ACME Corporation", the date
column is never found, and the missing/duplicate reports describe garbage.

So this module runs FIRST, before dates/duplicates/missing. It answers two
questions deterministically:
    1. Which row is the actual header?
    2. Which rows inside the data are junk (summaries, blank separators)?

DETERMINISTIC BY DESIGN (and honest about its limits):
- Header detection is a structural heuristic, not a guess about meaning. It
  reasons about the SHAPE of each row (how many cells are filled, whether they
  are text or numbers, whether they are short and distinct) — see
  find_header_row for the full rule and its limitations.
- When the structure is genuinely ambiguous, it does NOT pick a header
  silently. It reports needs_user_input=True so the UI can ask the user to
  confirm or choose the header row — the same "don't guess, ask" principle we
  use for ambiguous date columns.
- Junk-row removal is conservative on purpose: it only drops rows it can
  justify structurally (fully blank, or a sparse row containing a
  total/subtotal keyword). A real record that merely has some missing values
  is NEVER dropped here — that's missing.py's job to report, not ours to
  delete.
"""

from __future__ import annotations

import csv
import io
from collections import Counter
from dataclasses import dataclass, field
from typing import Optional

import pandas as pd

# Only look for the header near the top of the file — headers don't hide 200
# rows down. Bounds the work and avoids picking a coincidental full row from
# deep in the data.
MAX_HEADER_SCAN = 30

# Words that mark a summary/aggregate row rather than a real record. Matched
# case-insensitively, and ONLY used to drop a row that is also structurally
# sparse (see _classify_junk) — so a genuine full record that happens to
# contain one of these words is never removed.
JUNK_KEYWORDS = ("total", "subtotal", "grand total", "sum", "totals")


@dataclass
class IngestResult:
    """Outcome of locating the header and stripping junk.

    data : pd.DataFrame or None
        The clean data region: real header applied as column names, metadata
        rows above removed, junk rows within removed, index reset to 0..N-1.
        None when needs_user_input is True (we refused to guess a header).
    header_row : int or None
        Index (in the raw, header-less frame) of the row used as the header.
    needs_user_input : bool
        True when the header could not be confidently detected. The caller
        must ask the user to pick the header row, then call ingest() again
        with header_row set.
    dropped_metadata : list[int]
        Raw row indices discarded as title/metadata (everything above the
        header).
    dropped_junk : list[tuple[int, str]]
        (raw row index, human-readable reason) for each junk row removed from
        within the data region.
    message : str
        Plain-English explanation of what was decided — shown in the UI/report.
    """

    data: Optional[pd.DataFrame]
    header_row: Optional[int]
    needs_user_input: bool
    dropped_metadata: list = field(default_factory=list)
    dropped_junk: list = field(default_factory=list)
    message: str = ""


def list_sheets(data: bytes, filename: str) -> list[str]:
    """Names of the sheets (tabs) in an Excel file, in workbook order.

    CSV files have no sheets, so they return an empty list. The app uses this
    to let the user pick which tab to clean, instead of always taking the
    first one (a workbook often keeps one table per tab, e.g. one per team).
    """
    if filename.lower().endswith(".csv"):
        return []
    return list(pd.ExcelFile(io.BytesIO(data)).sheet_names)


def read_raw(data: bytes, filename: str, sheet_name: Optional[str] = None) -> pd.DataFrame:
    """Read an uploaded file into a header-LESS string DataFrame.

    Crucially this does NOT assume any header (unlike pd.read_csv's default).
    Every row is data at this stage; find_header_row decides which one is the
    header afterward.

    CSVs are parsed with the stdlib csv module and padded to a rectangular
    grid, rather than pd.read_csv. That's deliberate: files with title rows
    are usually *ragged* (a lone "ACME Corporation" line has 1 field while the
    data rows have 4), and pd.read_csv raises "Error tokenizing data" on that.
    Parsing rows ourselves and padding short ones to the widest row sidesteps
    that failure entirely.
    """
    if filename.lower().endswith(".csv"):
        text = data.decode("utf-8-sig")  # utf-8-sig strips a BOM if present
        rows = list(csv.reader(io.StringIO(text)))
        width = max((len(r) for r in rows), default=0)
        padded = [r + [""] * (width - len(r)) for r in rows]
        return pd.DataFrame(padded, dtype="object")
    # Excel is already a rectangular grid, so header=None is enough.
    # sheet_name=None means "the first sheet" (pandas' own default is 0).
    return pd.read_excel(
        io.BytesIO(data), sheet_name=0 if sheet_name is None else sheet_name,
        header=None, dtype=str, keep_default_na=False,
    )


def find_header_row(raw: pd.DataFrame) -> tuple[Optional[int], str]:
    """Locate the header row by reasoning about each row's STRUCTURE.

    The intuition, made precise:

    A real header row looks structurally different from both the title rows
    above it and the data rows below it:
      - vs. title/metadata rows: a header is FULL — it fills every data column
        — whereas title rows ("ACME Corporation", "Period: April 2026") fill
        only one or two cells and leave the rest blank.
      - vs. data rows: a header is all TEXT labels ("order_id", "amount"),
        whereas data rows almost always contain at least one number
        (an amount, an id, a numeric date part). A header is also DISTINCT
        (no repeated column names).

    The algorithm:
      1. Compute each row's "filled" count (non-blank cells). Take the most
         common non-zero filled count as the data's true width W — the width
         shared by the header and the bulk of the data rows.
      2. Scan the top MAX_HEADER_SCAN rows for the FIRST row that is
         simultaneously: full (filled == W), at least 2 columns wide, entirely
         non-numeric, and entirely distinct, with at least one non-empty row
         below it. That row is the header; everything above it is metadata.

    Returns (header_row_index, message). header_row_index is None when no row
    meets the bar — the caller must then ask the user rather than guess.

    LIMITATIONS (stated honestly):
      - A header-less file whose first data row is all text (no numeric cell)
        will be mistaken for a header. Structure alone can't distinguish
        "labels" from "text data" in that case.
      - Single-column files can't be resolved this way: a lone title cell and
        a lone header cell are structurally identical, so it returns None and
        defers to the user.
      - It assumes the header shares the data's width. An exotic layout (e.g.
        a header narrower than the data) will fall through to needs_user_input
        rather than be mis-detected — which is the safe direction to fail.
    """
    n = len(raw)
    if n == 0:
        return None, "The file appears to be empty."

    filled_counts = [_row_filled(raw.iloc[i]) for i in range(n)]
    width_votes = Counter(f for f in filled_counts if f > 0)
    if not width_votes:
        return None, "Every row is blank — there is no data to work with."

    # Most common non-zero width; ties broken toward the wider width.
    width = max(width_votes.items(), key=lambda kv: (kv[1], kv[0]))[0]

    for i in range(min(n, MAX_HEADER_SCAN)):
        filled, values, numeric = _row_features(raw.iloc[i])
        if (
            filled == width
            and width >= 2
            and numeric == 0
            and _all_distinct(values)
            and _has_data_below(raw, i)
        ):
            return i, (
                f"Detected the header on row {i} "
                f"({width} columns of distinct text labels), with "
                f"{i} metadata row(s) above it."
            )

    return None, (
        "Could not confidently identify a header row: no row near the top is "
        "a full row of distinct, non-numeric labels. Please pick the header "
        "row yourself."
    )


def ingest(raw: pd.DataFrame, header_row: Optional[int] = None) -> IngestResult:
    """Apply header detection + junk removal to a header-less raw frame.

    If header_row is None, the header is auto-detected; if detection is not
    confident, returns needs_user_input=True with data=None. If header_row is
    given (the user picked it), that choice is trusted and applied directly —
    this is how the "ask the user" path feeds a confirmed answer back in.

    See the module docstring for the guiding principles and find_header_row /
    _classify_junk for the exact rules.
    """
    if header_row is None:
        detected, message = find_header_row(raw)
        if detected is None:
            return IngestResult(
                data=None,
                header_row=None,
                needs_user_input=True,
                message=message,
            )
        header_row = detected
    else:
        message = f"Header row set to row {header_row} by the user."

    # The header's own filled count is the width used to judge junk below it.
    width = _row_filled(raw.iloc[header_row])
    header_values = [str(v).strip() for v in raw.iloc[header_row].tolist()]
    columns = _make_unique_columns(header_values)

    dropped_metadata = list(range(header_row))

    kept_indices: list = []
    dropped_junk: list = []
    for idx in raw.index[header_row + 1:]:
        reason = _classify_junk(raw.loc[idx], width)
        if reason:
            dropped_junk.append((int(idx), reason))
        else:
            kept_indices.append(idx)

    data = raw.loc[kept_indices].copy()
    data.columns = columns
    data = data.reset_index(drop=True)

    n_junk = len(dropped_junk)
    message += (
        f" Kept {len(data)} data row(s); removed {len(dropped_metadata)} "
        f"metadata row(s) and {n_junk} junk row(s)."
    )

    return IngestResult(
        data=data,
        header_row=header_row,
        needs_user_input=False,
        dropped_metadata=dropped_metadata,
        dropped_junk=dropped_junk,
        message=message,
    )


# --------------------------------------------------------------------------- #
# Row-level helpers
# --------------------------------------------------------------------------- #

def _is_blank(value) -> bool:
    """Structurally empty: true null or a string that is empty/whitespace.

    Deliberately STRICTER than missing.py's notion of missing: placeholders
    like "N/A" count as missing for reporting, but a real data row may legibly
    contain "N/A" in a field, and we must not delete that row as junk. Junk
    detection is about structural emptiness, not semantic missingness.
    """
    if pd.isna(value):
        return True
    return isinstance(value, str) and value.strip() == ""


def _is_numeric(value) -> bool:
    """True if the (non-blank) value reads as a number, tolerating $, , and %."""
    s = str(value).strip()
    if s == "":
        return False
    s = s.replace(",", "").lstrip("$€£").rstrip("%").strip()
    try:
        float(s)
        return True
    except ValueError:
        return False


def _row_filled(row) -> int:
    """Number of non-blank cells in a row."""
    return sum(1 for v in row.tolist() if not _is_blank(v))


def _row_features(row) -> tuple[int, list, int]:
    """Return (filled_count, list_of_nonblank_values, numeric_value_count)."""
    values = [str(v).strip() for v in row.tolist() if not _is_blank(v)]
    numeric = sum(1 for v in values if _is_numeric(v))
    return len(values), values, numeric


def _all_distinct(values: list) -> bool:
    """True if the values are unique (case-insensitive) — headers shouldn't repeat."""
    lowered = [v.lower() for v in values]
    return len(set(lowered)) == len(lowered)


def _has_data_below(raw: pd.DataFrame, i: int) -> bool:
    """True if at least one non-blank row exists after index position i."""
    return any(_row_filled(raw.iloc[j]) > 0 for j in range(i + 1, len(raw)))


def _classify_junk(row, width: int) -> Optional[str]:
    """Return a reason string if the row is junk, else None.

    Two conservative rules only:
      - A fully blank row is a separator → junk.
      - A row that is sparse (fewer filled cells than the data width) AND
        contains a total/subtotal-style keyword is a summary row → junk.
    Everything else — including sparse rows WITHOUT a summary keyword — is kept,
    because a thin row is more likely a real record with missing values than
    junk, and deleting real data silently is exactly what we refuse to do.
    """
    filled, values, _ = _row_features(row)
    if filled == 0:
        return "blank separator row"
    if filled < width:
        joined = " ".join(values).lower()
        if any(kw in joined for kw in JUNK_KEYWORDS):
            return "summary row (contains a 'total'/'subtotal' keyword)"
    return None


def _make_unique_columns(header_values: list) -> list:
    """Turn raw header cells into safe, unique column names.

    Blank header cells (from trailing padding) become 'Unnamed_i'; duplicate
    names get a numeric suffix. This prevents empty/duplicate labels from
    breaking name-based access downstream.
    """
    seen: dict = {}
    columns: list = []
    for i, value in enumerate(header_values):
        name = value if value else f"Unnamed_{i}"
        if name in seen:
            seen[name] += 1
            name = f"{name}_{seen[name]}"
        else:
            seen[name] = 0
        columns.append(name)
    return columns
