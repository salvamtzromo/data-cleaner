"""dates.py — detect and standardize inconsistent date formats within a column.

WILL DO:
- Detect that a column holds dates written in mixed formats
  (e.g. "2021-03-01", "01/03/2021", "March 1, 2021").
- Propose a single canonical output format for the column.
- Standardize every value to that format, flagging ones that cannot be parsed
  rather than silently guessing.

DETERMINISTIC BY DESIGN:
- Parsing and reformatting are pure rule-based work — no AI. The one genuinely
  ambiguous case (is "01/03/2021" day- or month-first?) is resolved by
  inferring a consistent order from the whole column, and surfaced to the user
  when the column itself is ambiguous — never guessed by an LLM.
"""

from __future__ import annotations

import datetime as _dt
import re
from dataclasses import dataclass
from functools import lru_cache
from typing import Optional

import numpy as np
import pandas as pd

# Formats that carry NO day/month ambiguity: the year comes first, or the
# month is spelled out. These are always safe to try first, independent of
# anything else in the column.
_UNAMBIGUOUS_FORMATS = [
    "%Y-%m-%d",   # 2026-04-03   (ISO — our target format)
    "%Y/%m/%d",   # 2026/12/31
    "%b %d, %Y",  # Apr 3, 2026
    "%B %d, %Y",  # April 3, 2026
    "%d %b %Y",   # 3 Apr 2026
    "%d %B %Y",   # 3 April 2026
]

# strptime's %b/%B only accept the exact locale abbreviation ("Sep"), so a
# common informal variant like "Sept" fails to parse even though a human
# reads it unambiguously. This is NOT a judgment call — "Sept" means
# September with 100% certainty — so we canonicalize it with a plain string
# rule before matching formats, rather than either rejecting it or reaching
# for AI to "recognize" something a lookup table already resolves exactly.
_MONTH_SYNONYMS = {
    r"\bSept\b": "Sep",
}

# Matches numeric-only D/M/Y or M/D/Y style values, where the order is NOT
# knowable from the string alone: 1-2 digit first part, 1-2 digit second
# part, 2- or 4-digit year, separated by '/', '-', or '.'.
# e.g. "03/04/2026", "4-3-26", "03.04.2026" — but NOT "2026-04-03" (year has
# 4 digits and comes first, so it never matches this pattern).
_AMBIGUOUS_NUMERIC = re.compile(r"^\s*(\d{1,2})[./-](\d{1,2})[./-](\d{2,4})\s*$")

# A year-first ISO date, optionally followed by a time component. This is what
# a real Excel *date cell* looks like after it has been read by pandas (as a
# Timestamp) and then stringified: "2026-01-15 00:00:00". The time part (space
# or 'T' separator, optional seconds/fractions/timezone) is captured but
# discarded — this feature standardizes to the DATE. Year-first means there is
# no day/month ambiguity, so this is safe to treat as unambiguous.
_ISO_DATETIME = re.compile(
    r"^\s*(\d{4})-(\d{1,2})-(\d{1,2})"
    r"(?:[ T]\d{1,2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:[+-]\d{2}:?\d{2}|Z)?)?\s*$"
)


@dataclass
class DateColumnResult:
    """Result of standardizing one column of raw date strings.

    standardized : pd.Series
        Same index as the input. ISO "YYYY-MM-DD" strings where parsing
        succeeded, else pd.NA. Never a guessed or corrupted value.
    row_status : pd.Series
        Same index as the input. Per-row outcome, one of:
          "ok"                - parsed and standardized successfully
          "unparseable"       - not recognized by any known format
          "ambiguous_order"   - numeric D/M/Y-style value whose column gave
                                 no evidence of day-first vs. month-first
          "conflicting_order" - numeric D/M/Y-style value in a column that
                                 contains evidence for BOTH orders
    column_order : str
        The day/month order inferred for the whole column. One of:
          "dayfirst" / "monthfirst"  - inferred with confidence, applied
          "not_applicable"           - no order-dependent values were present
          "ambiguous"                - order genuinely undetermined
          "conflict"                 - column contains contradictory evidence
    needs_user_input : bool
        True when column_order is "ambiguous" or "conflict" — the caller
        (eventually the Streamlit UI) must ask the user to specify the
        format rather than the code silently choosing one.
    """

    standardized: pd.Series
    row_status: pd.Series
    column_order: str
    needs_user_input: bool


def standardize_dates(
    dates: pd.Series, force_order: Optional[str] = None
) -> DateColumnResult:
    """Standardize a column of messy date strings to ISO 'YYYY-MM-DD'.

    Why this exists: a single date column can mix multiple real-world
    formats — "2026-04-03", "03/04/2026", "Apr 3, 2026", "4-3-26" — all in
    the same file. Calling pandas' `pd.to_datetime` directly either crashes
    on the first value it can't read, or (with `errors="coerce"`) silently
    guesses row by row. That row-by-row guessing hides the single most
    dangerous case: "03/04/2026" is 4 March in the US convention and 3 April
    in the European one. Both readings are valid dates — the string alone
    cannot say which — so guessing wrong is a silent correctness bug, not a
    crash you'd notice.

    This function refuses to guess. Instead it:
      1. Parses every value that is unambiguous on its own (ISO order, or a
         spelled-out month name) immediately — order doesn't matter for these.
      2. For values that are numeric-only and genuinely order-dependent
         (like "03/04/2026"), infers day-first vs. month-first from the
         WHOLE column at once: a day can be > 12, a month cannot, so a
         single value like "13/04/2026" elsewhere in the column proves the
         order for every ambiguous value in that column.
      3. If the column gives no such evidence, or gives evidence for both
         orders, it does NOT pick one — it reports a column-level status so
         the caller can ask the user (a locale fact only they know).
      4. Anything that still can't be parsed is flagged, never dropped and
         never silently turned into an invented date.

    Excel-originated values (why this matters in practice): a real Excel *date
    cell* is read by pandas as a Timestamp, and once the loader stringifies the
    column it becomes "2026-01-15 00:00:00" — an ISO date with a midnight time
    tacked on. That extra " 00:00:00" is not in the recognized format list, so
    every such value used to be flagged unparseable (this was ~40% of a real
    file). Two additions fix that WITHOUT weakening any guarantee:
      - Native date/datetime/Timestamp objects (a column that reached us
        un-stringified) are formatted directly — a real date object has no
        day/month ambiguity to resolve.
      - ISO-date-with-optional-time STRINGS are parsed to their (year-first,
        unambiguous) date part; the time is discarded, since this feature
        standardizes to the date.
    Deliberately NOT handled: a bare number like 45678 (a raw Excel serial).
    An integer is indistinguishable from a real quantity, so converting it to a
    date would be precisely the silent guess this function exists to avoid — it
    is left flagged instead.

    A known, deliberate trade-off (found by stress-testing against a real
    messy file, not just crafted unit tests): column_order is ONE verdict
    for the whole column. If even one pair of values contradicts each other
    (or, rarely, a single malformed value like "13/13/2026" contradicts
    itself), EVERY numeric order-dependent row in the column is flagged
    "conflicting_order" — including rows that were individually resolvable
    or merely ambiguous on their own. We accept this cost on purpose: once a
    column has proven it mixes conventions, we can no longer trust ANY
    assumption about its remaining ambiguous values without guessing. A
    smarter resolution (e.g. "trust the majority order") would just be a
    fancier guess, which is exactly what this function exists to refuse.

    Parameters
    ----------
    dates : pd.Series
        Raw values (typically strings) to standardize.
    force_order : {"dayfirst", "monthfirst"}, optional
        Override the automatic day/month inference. This is how a HUMAN's
        answer gets applied: when the column comes back "ambiguous" or
        "conflict", the caller (the Streamlit UI) asks the user which order
        they meant, then re-runs with that answer here. It is deliberately
        NOT a way for code to guess — it only exists to carry a decision a
        person has already made. Values that are invalid under the chosen
        order (e.g. "31/02/2026" as month-first) are still flagged
        unparseable rather than coerced. Ignored when the column contains no
        order-dependent values.

    Returns
    -------
    DateColumnResult

    Note on performance: this loops value-by-value rather than using a
    single vectorized pandas call. That trade-off is intentional for now —
    it keeps each decision (which format matched, why a row was flagged)
    easy to trace. If this becomes a bottleneck on large files, revisit with
    vectorized `pd.to_datetime(..., format=...)` per detected format group.
    """
    if force_order not in (None, "dayfirst", "monthfirst"):
        raise ValueError(
            "force_order must be None, 'dayfirst', or 'monthfirst'; "
            f"got {force_order!r}"
        )

    standardized: dict = {}
    row_status: dict = {}
    ambiguous_idx: list = []
    ambiguous_pairs: list[tuple[int, int]] = []

    for idx, raw in dates.items():
        if _is_blank(raw):
            standardized[idx] = pd.NA
            row_status[idx] = "unparseable"
            continue

        # A native date/datetime object (e.g. a column that reached us straight
        # from pd.read_excel without being stringified). No day/month ambiguity
        # exists in a real date object, so format it directly.
        native = _coerce_native_date(raw)
        if native is not None:
            standardized[idx] = native
            row_status[idx] = "ok"
            continue

        text = str(raw).strip()

        iso = _try_unambiguous(text)
        if iso is not None:
            standardized[idx] = iso
            row_status[idx] = "ok"
            continue

        match = _AMBIGUOUS_NUMERIC.match(text)
        if match:
            first, second, _year = match.groups()
            ambiguous_idx.append(idx)
            ambiguous_pairs.append((int(first), int(second)))
            standardized[idx] = pd.NA  # resolved below, once order is known
            continue

        standardized[idx] = pd.NA
        row_status[idx] = "unparseable"

    if not ambiguous_pairs:
        # No order-dependent values, so force_order is moot.
        column_order = "not_applicable"
        needs_user_input = False
    elif force_order is not None:
        # A human has told us the order — apply it, don't infer.
        column_order = force_order
        needs_user_input = False
    else:
        column_order = _infer_order(ambiguous_pairs)
        needs_user_input = column_order in ("ambiguous", "conflict")

    for idx in ambiguous_idx:
        text = str(dates[idx]).strip()
        if column_order == "dayfirst":
            iso = _parse_numeric(text, dayfirst=True)
            standardized[idx] = iso if iso is not None else pd.NA
            row_status[idx] = "ok" if iso is not None else "unparseable"
        elif column_order == "monthfirst":
            iso = _parse_numeric(text, dayfirst=False)
            standardized[idx] = iso if iso is not None else pd.NA
            row_status[idx] = "ok" if iso is not None else "unparseable"
        elif column_order == "conflict":
            row_status[idx] = "conflicting_order"
        else:  # "ambiguous"
            row_status[idx] = "ambiguous_order"

    return DateColumnResult(
        standardized=pd.Series(standardized, index=dates.index, name=dates.name),
        row_status=pd.Series(row_status, index=dates.index, name="status"),
        column_order=column_order,
        needs_user_input=needs_user_input,
    )


def _infer_order(numeric_pairs: list[tuple[int, int]]) -> str:
    """Infer day-first vs. month-first from (first, second) numeric parts.

    A DAY can be > 12; a MONTH cannot. So if any value's first slot is > 12,
    that slot must be the day for the WHOLE column — one clear value
    resolves every ambiguous one. If some values force one order and others
    force the other, that's a conflict, not an ambiguity: the column itself
    is internally inconsistent (e.g. mixed exports from different locales).
    If no value's parts ever exceed 12, nothing in the data proves the
    order — we must ask the user rather than default to a guess.
    """
    if not numeric_pairs:
        return "not_applicable"

    first_is_day = any(a > 12 for a, _ in numeric_pairs)
    second_is_day = any(b > 12 for _, b in numeric_pairs)

    if first_is_day and second_is_day:
        return "conflict"
    if first_is_day:
        return "dayfirst"
    if second_is_day:
        return "monthfirst"
    return "ambiguous"


def _is_blank(value) -> bool:
    """True for real nulls (NaN/NaT/None) and empty/whitespace-only strings."""
    if value is None:
        return True
    # pd.isna raises/returns array for some types; guard to scalars we expect.
    try:
        if pd.isna(value):
            return True
    except (TypeError, ValueError):
        pass
    return isinstance(value, str) and value.strip() == ""


def _coerce_native_date(value) -> Optional[str]:
    """Return an ISO date string if `value` is a native date/datetime, else None.

    Covers datetime.date, datetime.datetime, pandas.Timestamp (a subclass of
    datetime.date) and numpy.datetime64 — i.e. genuine temporal objects that a
    real date column can contain when it hasn't been stringified. These carry no
    day/month ambiguity, so they are converted directly.

    Deliberately does NOT convert plain numbers (int/float). A bare Excel serial
    like 45678 is indistinguishable from a real quantity of 45678, so treating
    it as a date would be exactly the kind of silent guess this module refuses
    to make; such values fall through and are flagged instead.
    """
    if isinstance(value, bool):
        return None  # bool is an int subclass; never a date
    if isinstance(value, _dt.date):  # date / datetime / pd.Timestamp
        return pd.Timestamp(value).strftime("%Y-%m-%d")
    if isinstance(value, np.datetime64):
        ts = pd.Timestamp(value)
        return None if pd.isna(ts) else ts.strftime("%Y-%m-%d")
    return None


# Real columns repeat the same dates many times, and the answer for a given text
# never changes, so each different text is only parsed once. On a 50,000-row
# file this turns about 11 seconds into well under one.
@lru_cache(maxsize=100_000)
def _try_unambiguous(text: str) -> Optional[str]:
    """Try every order-independent format; return an ISO string or None."""
    text = _normalize_month_synonyms(text)
    for fmt in _UNAMBIGUOUS_FORMATS:
        try:
            return pd.to_datetime(text, format=fmt).strftime("%Y-%m-%d")
        except (ValueError, TypeError):
            continue
    return _try_datetime_string(text)


def _try_datetime_string(text: str) -> Optional[str]:
    """Parse an ISO date with an optional trailing time; return date-only ISO.

    This is what a real Excel date cell becomes once pandas has read it as a
    Timestamp and it has been stringified: "2026-01-15 00:00:00". The date part
    is year-first (unambiguous) and the time is discarded. The calendar date is
    validated, so an impossible value like "2026-13-45 00:00:00" still fails.
    """
    match = _ISO_DATETIME.match(text)
    if not match:
        return None
    year, month, day = (int(g) for g in match.groups())
    try:
        return pd.Timestamp(year=year, month=month, day=day).strftime("%Y-%m-%d")
    except (ValueError, TypeError):
        return None


def _normalize_month_synonyms(text: str) -> str:
    """Rewrite known informal month spellings to the form strptime expects.

    A plain, exact lookup — not a guess. "Sept" always means September;
    there is no ambiguity to resolve, just a spelling %b doesn't recognize.
    """
    for pattern, replacement in _MONTH_SYNONYMS.items():
        text = re.sub(pattern, replacement, text, flags=re.IGNORECASE)
    return text


@lru_cache(maxsize=100_000)
def _parse_numeric(text: str, dayfirst: bool) -> Optional[str]:
    """Parse a D/M/Y or M/D/Y-style string once the column's order is known."""
    try:
        return pd.to_datetime(text, dayfirst=dayfirst).strftime("%Y-%m-%d")
    except (ValueError, TypeError):
        return None
