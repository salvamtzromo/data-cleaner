"""app.py — Streamlit UI for the data-cleaning pipeline.

STRUCTURE (visual/organizational — the cleaning logic lives in data_cleaner/):
- A sidebar lists the steps in three groups (your file, check for problems,
  finish). Each step is a button with a status icon and what was found there
  ("2 repeated"), so you can see at a glance what still needs you and jump
  straight to it. Steps that can't run yet are disabled.
- Only the selected step renders in the main area. Colors mean one thing
  everywhere: red was removed, green was written by the cleaning.

HOW STATE FLOWS (important, because navigation resets widget values):
- Streamlit clears a widget's value when its section isn't rendered. So every
  DECISION is mirrored into a persistent store, `st.session_state.dec`, via each
  widget's on_change callback. Widgets are seeded back from that store when their
  section is shown again.
- `compute()` runs every rerun and rebuilds the ENTIRE pipeline (detections +
  cleaned file + audit log + report) purely from `dec` + the uploaded data. It
  never reads widgets. This is what makes the result, audit log, and report an
  exact reflection of the decisions currently in effect, regardless of which
  section you're viewing. The audit trail and report content are unchanged from
  before — only the presentation is reorganized.

RUN LOCALLY:
    source .venv/bin/activate
    streamlit run app.py
"""

from __future__ import annotations

import hashlib
import io
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import pandas as pd
import streamlit as st


def _reload_updated_package() -> None:
    """Forget the loaded data_cleaner modules if their files changed on disk.

    Streamlit re-reads app.py on every run, but Python keeps imported modules
    in memory. After a deploy, the server can end up running the NEW app.py
    against the OLD data_cleaner, which crashes with an ImportError until
    someone reboots the app. Comparing the files' timestamps with the ones seen
    when the package was loaded lets the app pick up the new code by itself.
    """
    package = Path(__file__).resolve().parent / "data_cleaner"
    stamp = tuple(sorted((f.name, f.stat().st_mtime_ns) for f in package.glob("*.py")))
    loaded = sys.modules.get("data_cleaner")
    if loaded is not None and getattr(loaded, "_source_stamp", None) != stamp:
        for name in [m for m in sys.modules if m.split(".")[0] == "data_cleaner"]:
            sys.modules.pop(name, None)
    import data_cleaner
    data_cleaner._source_stamp = stamp


_reload_updated_package()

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
from data_cleaner.compare import cell_changes, highlight_mask
from data_cleaner.dates import standardize_dates
from data_cleaner.duplicates import find_duplicates
from data_cleaner.entity_matching import (
    AI_LIKELY_DIFFERENT,
    AI_LIKELY_SAME,
    apply_merges,
    find_entity_matches,
    make_anthropic_assessor,
)
from data_cleaner.ingest import ingest, list_sheets, read_raw
from data_cleaner.missing import find_missing
from data_cleaner.report import build_report
from data_cleaner.ui import (
    CELL_MISSING,
    CELL_NEW,
    CELL_REMOVED,
    CSS,
    chips,
    example_sheet,
    plural,
    row_math,
)

# --- Small constants -------------------------------------------------------- #
_UNDECIDED = "Not yet decided"
_ORDER_LABELS = {
    "Day-first — 03/04 = 3 April (DD/MM/YYYY)": "dayfirst",
    "Month-first — 03/04 = March 4 (MM/DD/YYYY)": "monthfirst",
}
_DATE_NAME_HINTS = ("date", "day", "dob", "time", "_at", "created", "updated")
# Tables on screen show at most this many rows (the download has every row).
MAX_PREVIEW_ROWS = 500

# What to do with repeated rows. The keys are what the decision store and the
# tests use; the values are what the person reads.
DUP_CHOICES = {
    "Do not remove — report only": "Keep every copy",
    "Keep the first row of each group": "Keep the first copy and remove the rest",
    "Keep the last row of each group": "Keep the last copy and remove the rest",
}
DATE_CHOICES = {
    _UNDECIDED: "Not sure yet",
    "Day-first — 03/04 = 3 April (DD/MM/YYYY)": "April 3 (day first)",
    "Month-first — 03/04 = March 4 (MM/DD/YYYY)": "March 4 (month first)",
}

# Step identifiers, in order.
STEP_UPLOAD = "upload"
STEP_HEADER = "header"
STEP_MISSING = "missing"
STEP_DUPES = "duplicates"
STEP_DATES = "dates"
STEP_ENTITY = "entity"
STEP_RESULT = "result"
STEP_LOG = "log"

# Short names: sidebar buttons and the Back / Next buttons.
STEP_LABELS = {
    STEP_UPLOAD: "Upload",
    STEP_HEADER: "Extra rows",
    STEP_MISSING: "Missing values",
    STEP_DUPES: "Duplicates",
    STEP_DATES: "Dates",
    STEP_ENTITY: "Name spellings",
    STEP_RESULT: "Clean file",
    STEP_LOG: "Activity log",
}
STEP_ORDER = list(STEP_LABELS.keys())

# Page title, and one sentence that says what the step is for.
STEP_INTRO = {
    STEP_UPLOAD: ("Your file", "This is the sheet exactly as it came in, before any cleaning."),
    STEP_HEADER: ("Extra rows",
                  "Reports often have titles above the table, and blank or total rows inside it. "
                  "Those aren't data, so they are taken out."),
    STEP_MISSING: ("Missing values",
                   "Empty cells, and stand-ins for empty like N/A, none or a dash. They are only "
                   "pointed out. Nothing is filled in or deleted."),
    STEP_DUPES: ("Duplicates",
                 "Rows that appear more than once. Extra spaces and capital letters are ignored "
                 "when comparing. You choose what happens to the copies."),
    STEP_DATES: ("Dates",
                 "Every date is written the same way: year, month, day (2026-04-03)."),
    STEP_ENTITY: ("Name spellings",
                  "The same name is often typed several ways, like Acme Inc, ACME and Acme, Inc. "
                  "Pick a column and choose which spellings to combine. This step is optional."),
    STEP_RESULT: ("Your clean file", "Check the result, then download it."),
    STEP_LOG: ("Activity log",
               "Everything that was done to your file, in order. The report is written from this list."),
}
# The sidebar groups the steps into the three things a person actually does.
STEP_GROUPS = [
    ("Your file", [STEP_UPLOAD]),
    ("Check for problems", [STEP_HEADER, STEP_MISSING, STEP_DUPES, STEP_DATES, STEP_ENTITY]),
    ("Finish", [STEP_RESULT, STEP_LOG]),
]

# A small, deliberately messy file that ships with the app, so a visitor with
# no messy file of their own can still see every step do something: title rows,
# blank and total rows, two missing values, an exact and a near duplicate,
# mixed date formats, and company names written several ways.
SAMPLE_PATH = Path(__file__).resolve().parent / "data" / "samples" / "demo_sales.csv"

STATUS_LOCKED = "locked"
STATUS_TODO = "todo"            # available, nothing done yet / optional
STATUS_ATTENTION = "attention"  # a decision is waiting for the user
STATUS_DONE = "done"

STATUS_ICON = {
    STATUS_LOCKED: ":material/radio_button_unchecked:",
    STATUS_TODO: ":material/radio_button_unchecked:",
    STATUS_ATTENTION: ":material/error:",
    STATUS_DONE: ":material/check_circle:",
}
# The last two steps are places to go, not problems to solve.
FINISH_ICON = {STEP_RESULT: ":material/table_view:", STEP_LOG: ":material/list_alt:"}
STATUS_COLOR = {STATUS_ATTENTION: "orange", STATUS_DONE: "green"}


# --------------------------------------------------------------------------- #
# Cached / pure helpers
# --------------------------------------------------------------------------- #

@st.cache_data(show_spinner=False)
def read_raw_cached(data: bytes, filename: str, sheet_name: Optional[str] = None) -> pd.DataFrame:
    """Read uploaded bytes into the header-less raw grid (see ingest.read_raw)."""
    return read_raw(data, filename, sheet_name)


@st.cache_data(show_spinner=False)
def list_sheets_cached(data: bytes, filename: str) -> list:
    """Sheet (tab) names of an Excel upload; [] for a CSV."""
    return list_sheets(data, filename)


# The app reruns from top to bottom on every click. These three checks are the
# slow ones on a big file and their answer only depends on the data, so keep it
# between clicks. `max_entries` stops old files from piling up in memory.
@st.cache_data(show_spinner="Reading your file...", max_entries=12)
def ingest_cached(raw: pd.DataFrame, header_row: Optional[int] = None):
    return ingest(raw, header_row=header_row)


@st.cache_data(show_spinner="Looking for missing values...", max_entries=12)
def find_missing_cached(df: pd.DataFrame):
    return find_missing(df)


@st.cache_data(show_spinner="Reading the dates...", max_entries=40)
def standardize_dates_cached(column: pd.Series, force_order: Optional[str] = None):
    return standardize_dates(column, force_order=force_order)


@st.cache_data(show_spinner=False)
def count_spelling_groups(values: tuple) -> int:
    """How many names in a column look like they are spelled more than one way."""
    return len(find_entity_matches(pd.Series(values)).high_confidence_groups)


def suggest_name_columns(df: pd.DataFrame, skip: list) -> list:
    """Columns worth checking for name spellings, as (column, number of names).

    Only text columns with a manageable number of different values are scanned:
    IDs, amounts and dates can't hold two spellings of the same name.
    """
    found = []
    for col in df.columns:
        if col in skip:
            continue
        values = tuple(sorted({str(v) for v in df[col].dropna() if str(v).strip()}))
        if not 2 <= len(values) <= 500 or not all(any(ch.isalpha() for ch in v) for v in values):
            continue
        n = count_spelling_groups(values)
        if n:
            found.append((col, n))
    return found


def file_identity(data: bytes, filename: str) -> str:
    """Stable identity for an upload, so a new file resets prior decisions."""
    return f"{filename}:{hashlib.md5(data).hexdigest()}"


def suggest_date_columns(df: pd.DataFrame) -> list:
    return [c for c in df.columns if any(h in str(c).lower() for h in _DATE_NAME_HINTS)]


def to_csv_bytes(df: pd.DataFrame) -> bytes:
    return df.to_csv(index=False).encode("utf-8")


def to_excel_bytes(df: pd.DataFrame) -> bytes:
    buffer = io.BytesIO()
    with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
        df.to_excel(writer, index=False)
    return buffer.getvalue()


def resolve_anthropic_api_key() -> Optional[str]:
    """Anthropic key from st.secrets first, then the OS environment."""
    try:
        key = st.secrets.get("ANTHROPIC_API_KEY")
        if key:
            return key
    except Exception:
        pass
    return os.environ.get("ANTHROPIC_API_KEY")


def default_decisions() -> dict:
    """Every user decision lives here so it survives section navigation."""
    return {
        "active_step": STEP_UPLOAD,
        "dup_scope": "Full row (all columns)",
        "dup_subset": [],
        "dup_strategy_label": None,  # None = not decided yet (nothing is removed)
        "date_cols": None,  # seeded from the data the first time it's known
        "date_order": {},   # column -> order label
        # Entity matching now supports MULTIPLE columns, like dates. Merge
        # decisions are stored per column so switching which column you review
        # never discards decisions on another. Each dict is keyed
        # {column_name: {group_or_pair_index: value}}.
        "entity_cols": [],           # columns selected for entity matching
        "entity_high_merge": {},     # {column: {group index -> bool}}
        "entity_high_canon": {},     # {column: {group index -> canonical value}}
        "entity_amb_merge": {},      # {column: {pair index -> bool}}
        "entity_amb_canon": {},      # {column: {pair index -> canonical value}}
        "use_ai": False,
    }


def sync(store_key: str):
    """on_change callback: mirror a widget's value into the decision store."""
    st.session_state.dec[store_key] = st.session_state[f"w_{store_key}"]


def sync_map(store_key: str, subkey):
    """on_change callback for per-item widgets (keyed by column/group index)."""
    st.session_state.dec[store_key][subkey] = st.session_state[f"w_{store_key}_{subkey}"]


def sync_date_cols():
    """Multiselect on_change for date columns.

    Also purges the stored order decision (and its widget state) for any
    column that was just REMOVED from the selection — otherwise the decision
    lingers in dec["date_order"] and silently resurfaces, unasked, the moment
    the user re-adds that column later. Columns that remain selected are left
    completely untouched.
    """
    new_cols = st.session_state["w_date_cols"]
    old_cols = st.session_state.dec["date_cols"] or []
    st.session_state.dec["date_cols"] = new_cols
    for col in set(old_cols) - set(new_cols):
        st.session_state.dec["date_order"].pop(col, None)
        st.session_state.pop(f"w_date_order_{col}", None)


def reset_date_order(col: str):
    """Undo a chosen day/month order for one column, reverting it to pending.

    Deletes BOTH the stored decision and the radio widget's own session_state
    entry. Deleting only the decision isn't enough: Streamlit widgets keep
    their last value in session_state across reruns regardless of dec, so the
    radio would keep showing the old choice instead of resetting to "Not yet
    decided". Only this column's entries are touched — dup/entity decisions
    and every other date column's order are untouched, same isolation
    already used for entity-matching decisions.
    """
    st.session_state.dec["date_order"].pop(col, None)
    st.session_state.pop(f"w_date_order_{col}", None)


def sync_entity_item(store_key: str, col: str, index: int):
    """on_change for a per-column entity widget, keyed {column: {index: value}}.

    Writing under the column's own sub-dict is what keeps decisions on one
    column independent of every other column the user reviews.
    """
    wk = f"w_{store_key}_{col}_{index}"
    st.session_state.dec[store_key].setdefault(col, {})[index] = st.session_state[wk]


def sync_amb_merge(col: str, j: int):
    """The per-column ambiguous 'Merge them / Keep separate' radio -> bool."""
    wk = f"w_entity_amb_merge_ui_{col}_{j}"
    st.session_state.dec["entity_amb_merge"].setdefault(col, {})[j] = (
        st.session_state[wk] == "Merge them"
    )


# --------------------------------------------------------------------------- #
# The pipeline: rebuild everything from decisions + data (no widgets read here)
# --------------------------------------------------------------------------- #

@dataclass
class Pipeline:
    missing_report: object
    dup_result: object
    dup_scope_label: str
    dup_drop_idx: list
    dup_removed: int
    dup_strategy: str
    date_results: list  # list of dicts: column, status, order, ok, flagged, applied
    entity_matches_by_col: dict  # column -> EntityMatchResult (for the selected cols)
    entity_columns: list         # selected columns actually present in the data
    cleaned: pd.DataFrame
    audit: AuditLog
    report: str


def compute(dec: dict, raw_grid: pd.DataFrame, ingest_result, filename: str,
            sheet: Optional[str] = None) -> Pipeline:
    """Rebuild the full pipeline from the current decisions. Pure w.r.t. widgets."""
    raw_df = ingest_result.data
    audit = AuditLog()
    sheet_note = f", sheet `{sheet}`" if sheet else ""
    audit.record(
        ACTION_SOURCE,
        f"Loaded `{filename}`{sheet_note} with {plural(raw_grid.shape[0], 'row')} and "
        f"{plural(raw_grid.shape[1], 'column')}.",
        filename=filename, sheet=sheet, rows=raw_grid.shape[0], cols=raw_grid.shape[1],
    )
    audit.record(
        ACTION_HEADER,
        f"Found the column names on row {ingest_result.header_row + 1}. Removed "
        f"{plural(len(ingest_result.dropped_metadata), 'title row')} above them and "
        f"{plural(len(ingest_result.dropped_junk), 'blank or total row')}.",
        header_row=ingest_result.header_row,
        metadata_removed=len(ingest_result.dropped_metadata),
        junk=[[i, r] for i, r in ingest_result.dropped_junk],
    )

    # Missing (diagnosis only) --------------------------------------------
    missing_report = find_missing_cached(raw_df)
    missing_cols = [
        {"name": c, "count": int(row["missing_count"]), "percent": row["missing_percent"]}
        for c, row in missing_report.column_summary.iterrows()
        if row["missing_count"] > 0
    ]
    audit.record(
        ACTION_MISSING,
        f"Found {plural(missing_report.total_missing, 'missing value')} in "
        f"{plural(len(missing_report.rows_with_missing), 'row')}. Nothing was filled in.",
        total=missing_report.total_missing,
        rows_with_missing=len(missing_report.rows_with_missing),
        columns=missing_cols,
    )

    # Duplicates ----------------------------------------------------------
    subset = dec["dup_subset"] if dec["dup_scope"] == "A subset of columns" and dec["dup_subset"] else None
    dup_result = find_duplicates(raw_df, subset=subset)
    dup_scope_label = "all columns" if not subset else ", ".join(subset)
    dup_strategy = {
        None: "none",
        "Do not remove — report only": "none",
        "Keep the first row of each group": "first",
        "Keep the last row of each group": "last",
    }[dec["dup_strategy_label"]]
    dup_drop_idx: list = []
    if dup_strategy in ("first", "last"):
        for group in dup_result.groups:
            dup_drop_idx.extend(group[1:] if dup_strategy == "first" else group[:-1])
    dup_removed = len(dup_drop_idx)
    audit.record(
        ACTION_DUPLICATES,
        (
            f"No repeated rows found (comparing {dup_scope_label})."
            if dup_result.duplicate_count == 0
            else f"Found {plural(len(dup_result.groups), 'row')} that appear more than once. "
            + (f"Kept the {dup_strategy} copy of each and removed {plural(dup_removed, 'row')}."
               if dup_removed else "Kept every copy.")
        ),
        count=dup_result.duplicate_count, groups=len(dup_result.groups),
        scope=dup_scope_label, strategy=dup_strategy, removed=dup_removed,
    )

    # Dates ---------------------------------------------------------------
    date_results: list = []
    for col in (dec["date_cols"] or []):
        if col not in raw_df.columns:
            continue
        res = standardize_dates_cached(raw_df[col])
        user_resolved = res.needs_user_input
        if user_resolved:
            choice = dec["date_order"].get(col, _UNDECIDED)
            if choice == _UNDECIDED:
                audit.record(
                    ACTION_DATE,
                    f"`{col}`: left unchanged. It isn't clear if the day or the month comes first.",
                    column=col, status="pending", order=None, ok=0, flagged=0,
                )
                date_results.append({"column": col, "status": "pending", "applied": None})
                continue
            res = standardize_dates_cached(raw_df[col], force_order=_ORDER_LABELS[choice])
            order_used = _ORDER_LABELS[choice]
        else:
            order_used = res.column_order
        ok = int((res.row_status == "ok").sum())
        flagged = int((res.row_status != "ok").sum())
        applied = raw_df[col].copy()
        applied[res.row_status == "ok"] = res.standardized[res.row_status == "ok"]
        status = "standardized" if user_resolved else "clean"
        audit.record(
            ACTION_DATE,
            f"`{col}`: {plural(ok, 'date')} now written as YYYY-MM-DD."
            + (f" {flagged} could not be read and stayed as typed." if flagged else ""),
            column=col, status=status, order=order_used, ok=ok, flagged=flagged,
        )
        date_results.append({
            "column": col, "status": status, "order": order_used,
            "ok": ok, "flagged": flagged, "applied": applied,
            "unread": raw_df.loc[res.row_status != "ok", col],
        })

    # Entity matching (one or more columns) -------------------------------
    entity_matches_by_col: dict = {}
    entity_columns: list = []
    entity_mappings: dict = {}  # column -> {original spelling: canonical}
    for col in (dec["entity_cols"] or []):
        if col not in raw_df.columns:
            continue
        entity_columns.append(col)
        matches = find_entity_matches(raw_df[col])
        entity_matches_by_col[col] = matches
        # Per-column decisions — default to {} for a column not yet reviewed.
        high_merge = dec["entity_high_merge"].get(col, {})
        high_canon = dec["entity_high_canon"].get(col, {})
        amb_merge = dec["entity_amb_merge"].get(col, {})
        amb_canon = dec["entity_amb_canon"].get(col, {})
        mapping: dict = {}
        high_merged = 0
        ambiguous_merged = 0
        for i, group in enumerate(matches.high_confidence_groups):
            if high_merge.get(i):
                canon = high_canon.get(i, group.canonical_suggestion)
                for v in group.values:
                    mapping[v] = canon
                high_merged += 1
        for j, pair in enumerate(matches.ambiguous_pairs):
            if amb_merge.get(j):
                canon = amb_canon.get(j, pair.value_a)
                mapping[pair.value_a] = canon
                mapping[pair.value_b] = canon
                ambiguous_merged += 1
        entity_mappings[col] = mapping
        audit.record(
            ACTION_ENTITY,
            f"`{col}`: combined the spellings of {plural(high_merged + ambiguous_merged, 'name')}.",
            column=col, high_merged=high_merged, ambiguous_merged=ambiguous_merged,
        )

    # Build the cleaned file ----------------------------------------------
    cleaned = raw_df.copy()
    for r in date_results:
        if r["applied"] is not None:
            cleaned[r["column"]] = r["applied"]
    for col, mapping in entity_mappings.items():
        if mapping:
            cleaned[col] = apply_merges(cleaned[col], mapping)
    if dup_drop_idx:
        cleaned = cleaned.drop(index=dup_drop_idx)

    audit.record(
        ACTION_RESULT,
        f"Clean file ready with {plural(cleaned.shape[0], 'row')} and {plural(cleaned.shape[1], 'column')}.",
        rows=cleaned.shape[0], cols=cleaned.shape[1],
    )
    report = build_report(audit)

    return Pipeline(
        missing_report=missing_report, dup_result=dup_result,
        dup_scope_label=dup_scope_label, dup_drop_idx=dup_drop_idx,
        dup_removed=dup_removed, dup_strategy=dup_strategy,
        date_results=date_results, entity_matches_by_col=entity_matches_by_col,
        entity_columns=entity_columns, cleaned=cleaned, audit=audit, report=report,
    )


def compute_statuses(pipe: Optional[Pipeline], dec: dict, has_file: bool,
                     header_ready: bool, header_needs_input: bool) -> dict:
    """Per-step status used for the sidebar icons and the main-area badges."""
    s = {k: STATUS_LOCKED for k in STEP_ORDER}
    s[STEP_UPLOAD] = STATUS_DONE if has_file else STATUS_ATTENTION
    if not has_file:
        return s
    s[STEP_HEADER] = STATUS_DONE if header_ready else STATUS_ATTENTION
    if not header_ready or pipe is None:
        return s
    s[STEP_MISSING] = STATUS_DONE
    # "Keep every copy" is a real decision too, so it also counts as done.
    if pipe.dup_result.duplicate_count == 0 or dec["dup_strategy_label"] is not None:
        s[STEP_DUPES] = STATUS_DONE
    else:
        s[STEP_DUPES] = STATUS_ATTENTION
    pending_dates = any(r["status"] == "pending" for r in pipe.date_results)
    s[STEP_DATES] = STATUS_ATTENTION if pending_dates else STATUS_DONE
    s[STEP_ENTITY] = STATUS_DONE if pipe.entity_columns else STATUS_TODO
    s[STEP_RESULT] = STATUS_TODO
    s[STEP_LOG] = STATUS_TODO
    return s


# --------------------------------------------------------------------------- #
# Page + state setup
# --------------------------------------------------------------------------- #

st.set_page_config(
    page_title="Data Cleaner",
    page_icon=":material/cleaning_services:",
    layout="wide",
    initial_sidebar_state="auto",  # open on a computer, closed on a phone (it would cover the page)
)
st.html(CSS)
st.session_state.setdefault("dec", default_decisions())
st.session_state.setdefault("confirmed_header_row", None)
st.session_state.setdefault("ingest_file_key", None)
st.session_state.setdefault("file_bytes", None)
st.session_state.setdefault("file_name", None)
st.session_state.setdefault("sheet_name", None)  # which tab of an Excel file is being cleaned
st.session_state.setdefault("entity_ai_cache", {})
dec = st.session_state.dec


def reset_decisions() -> None:
    """Forget every decision (header choice included), keeping the file."""
    st.session_state.confirmed_header_row = None
    st.session_state.dec = default_decisions()


def reset_for_new_file(key: str) -> None:
    st.session_state.ingest_file_key = key
    reset_decisions()


def switch_sheet() -> None:
    """on_change for the sheet picker. Another tab is another table, so its
    header, duplicates, dates and merges are decided from scratch."""
    st.session_state.sheet_name = st.session_state.sheet_choice
    reset_decisions()


def load_file(data: bytes, name: str) -> None:
    """Make `data` the current file. Used by the uploader and the sample button.

    A different file (by name + content) resets every decision, exactly as a
    fresh upload always has. Loading the same file again changes nothing.
    """
    key = file_identity(data, name)
    if st.session_state.ingest_file_key != key:
        reset_for_new_file(key)
        st.session_state.file_bytes = data
        st.session_state.file_name = name
        # An Excel file starts on its first sheet; the Upload step lets the
        # user switch when there is more than one.
        sheets = list_sheets_cached(data, name)
        st.session_state.sheet_name = sheets[0] if sheets else None
        st.session_state.pop("sheet_choice", None)
        st.rerun()


# --------------------------------------------------------------------------- #
# Resolve data + run the pipeline (every rerun, before rendering)
# --------------------------------------------------------------------------- #

has_file = st.session_state.file_bytes is not None
raw_grid = None
ingest_result = None
header_ready = False
header_needs_input = False
pipe: Optional[Pipeline] = None
changes = pd.DataFrame()  # every cell the cleaning changed (see compare.py)
file_rows: list = []      # row number in the user's file, for each data row

sheets: list = []
if has_file:
    sheets = list_sheets_cached(st.session_state.file_bytes, st.session_state.file_name)
    raw_grid = read_raw_cached(st.session_state.file_bytes, st.session_state.file_name,
                               st.session_state.sheet_name)
    auto = ingest_cached(raw_grid)
    if st.session_state.confirmed_header_row is not None:
        ingest_result = ingest_cached(raw_grid, header_row=st.session_state.confirmed_header_row)
        header_ready = True
    elif not auto.needs_user_input:
        ingest_result = auto
        header_ready = True
    else:
        header_needs_input = True

    if header_ready:
        if dec["date_cols"] is None:
            dec["date_cols"] = suggest_date_columns(ingest_result.data)
        pipe = compute(dec, raw_grid, ingest_result, st.session_state.file_name,
                       st.session_state.sheet_name if len(sheets) > 1 else None)
        changes = cell_changes(ingest_result.data, pipe.cleaned)
        # Numbers as Excel shows them, so "row 8" here is row 8 in the file.
        junk_rows = {i for i, _ in ingest_result.dropped_junk}
        file_rows = [i + 1 for i in range(ingest_result.header_row + 1, len(raw_grid))
                     if i not in junk_rows]
        # Persist outputs so any section (and tests) can read the current result.
        st.session_state.cleaned = pipe.cleaned
        st.session_state.audit_log = pipe.audit
        st.session_state.report_md = pipe.report

statuses = compute_statuses(pipe, dec, has_file, header_ready, header_needs_input)

# Never leave the user parked on a step that just became locked.
if statuses[dec["active_step"]] == STATUS_LOCKED:
    dec["active_step"] = STEP_UPLOAD


# --------------------------------------------------------------------------- #
# Sidebar navigation
# --------------------------------------------------------------------------- #

def step_note(step: str) -> str:
    """What was found or done in a step, in two or three words."""
    if step == STEP_UPLOAD and has_file:
        return plural(raw_grid.shape[0], "row")
    if step == STEP_HEADER and header_needs_input:
        return "needs you"
    if pipe is None:
        return ""
    if step == STEP_HEADER:
        n = len(ingest_result.dropped_metadata) + len(ingest_result.dropped_junk)
        return f"{n} removed" if n else "none"
    if step == STEP_MISSING:
        return f"{pipe.missing_report.total_missing} found" if pipe.missing_report.total_missing else "none"
    if step == STEP_DUPES:
        if pipe.dup_result.duplicate_count == 0:
            return "none"
        if dec["dup_strategy_label"] is None:
            return "needs you"
        return f"{pipe.dup_removed} removed" if pipe.dup_removed else "all kept"
    if step == STEP_DATES:
        if any(r["status"] == "pending" for r in pipe.date_results):
            return "needs you"
        return f"{dates_fixed} fixed" if pipe.date_results else "none"
    if step == STEP_ENTITY:
        return f"{names_fixed} fixed" if pipe.entity_columns else "optional"
    if step == STEP_RESULT:
        return plural(len(pipe.cleaned), "row")
    return ""


dates_fixed = names_fixed = 0
if pipe is not None and not changes.empty:
    applied_dates = {r["column"] for r in pipe.date_results if r["applied"] is not None}
    dates_fixed = int(changes["column"].isin(applied_dates).sum())
    names_fixed = int((changes["column"].isin(pipe.entity_columns)
                       & ~changes["column"].isin(applied_dates)).sum())


def go_to(step: str) -> None:
    dec["active_step"] = step
    st.rerun()


with st.sidebar:
    st.markdown("### :green[:material/cleaning_services:] Data Cleaner")
    with st.container(key="steps", gap=None):
        for group_name, group_steps in STEP_GROUPS:
            st.space(12)
            st.caption(group_name)
            for step in group_steps:
                status = statuses[step]
                active = dec["active_step"] == step
                icon, note = FINISH_ICON.get(step, STATUS_ICON[status]), step_note(step)
                # The open step sits on solid green, so its icon and note stay
                # white. Elsewhere color carries the status.
                if not active:
                    if status in STATUS_COLOR:
                        icon = f":{STATUS_COLOR[status]}[{icon}]"
                    if note:
                        note = f":{'orange' if status == STATUS_ATTENTION else 'gray'}[{note}]"
                elif note:
                    note = f":small[{note}]"
                if st.button(
                    f"{icon} {STEP_LABELS[step]} {note}".strip(),
                    key=f"nav_{step}",
                    type="primary" if active else "secondary",
                    width="stretch",
                    disabled=status == STATUS_LOCKED,
                ):
                    go_to(step)


def step_heading(step: str) -> None:
    """Title and the one sentence that says what this step is for."""
    title, intro = STEP_INTRO[step]
    st.title(title)
    st.markdown(intro)


def waiting_steps() -> list:
    return [s for s in STEP_ORDER if statuses[s] == STATUS_ATTENTION]


def render_step_footer(step: str) -> None:
    """Back / Next buttons under the step, mirroring the sidebar.

    Next is disabled while the next step is locked. It reads the same
    `statuses` as the sidebar, so the two can never disagree.
    """
    idx = STEP_ORDER.index(step)
    st.space("small")
    with st.container(horizontal=True):
        if idx > 0:
            prev_step = STEP_ORDER[idx - 1]
            if st.button(f"Back to {STEP_LABELS[prev_step]}", key="footer_prev"):
                go_to(prev_step)
        if idx < len(STEP_ORDER) - 1:
            next_step = STEP_ORDER[idx + 1]
            if st.button(f"Next: {STEP_LABELS[next_step]}", key="footer_next",
                         type="secondary" if step == STEP_RESULT else "primary",
                         disabled=statuses[next_step] == STATUS_LOCKED):
                go_to(next_step)


def with_file_rows(df: pd.DataFrame) -> pd.DataFrame:
    """Copy of `df` whose row labels are the row numbers in the user's file."""
    out = df.copy()
    out.index = pd.Index([file_rows[i] for i in df.index], name="Row")
    return out


def show_table(df: pd.DataFrame, css: Optional[pd.DataFrame] = None, **kwargs) -> None:
    """A table on screen, optionally with a CSS string per cell."""
    data = df if css is None else df.style.apply(lambda _: css, axis=None)
    st.dataframe(data, width="stretch", **kwargs)


def raw_view(rows: int, marked: bool) -> None:
    """The file as uploaded, with Excel-style row numbers. When `marked`, the
    rows that were taken out are red and the column names are green."""
    view = raw_grid.head(rows).fillna("")
    css = None
    if marked:
        css = pd.DataFrame("", index=view.index, columns=view.columns)
        removed = [*ingest_result.dropped_metadata, *(i for i, _ in ingest_result.dropped_junk)]
        css.loc[css.index.isin(removed)] = CELL_REMOVED
        css.loc[css.index == ingest_result.header_row] = CELL_NEW + "; font-weight: 700"
    # Letters across the top and numbers down the side, like the spreadsheet
    # the person already knows.
    names = [chr(65 + i) if i < 26 else f"Column {i + 1}" for i in range(view.shape[1])]
    index = pd.Index([i + 1 for i in view.index], name="Row")
    view.columns, view.index = names, index
    if css is not None:
        css.columns, css.index = names, index
    show_table(view, css)


def header_picker(default: int) -> None:
    """Let the person say which row has the column names."""
    choice = st.number_input(
        "Row with the column names", min_value=1, max_value=len(raw_grid),
        value=default + 1, step=1, key="header_choice", width=260,
    )
    if st.button("Use this row", type="primary", key="header_confirm"):
        st.session_state.confirmed_header_row = int(choice) - 1
        st.rerun()


def add_name_column(col: str) -> None:
    """on_click for a suggested column in the Name spellings step."""
    dec["entity_cols"] = [*dec["entity_cols"], col]
    st.session_state["w_entity_cols"] = dec["entity_cols"]


def merge_every_group(col: str, count: int) -> None:
    """on_click: tick every clear group in one column at once."""
    dec["entity_high_merge"][col] = {i: True for i in range(count)}
    for i in range(count):
        st.session_state[f"w_entity_high_merge_{col}_{i}"] = True


active = dec["active_step"]
page = st.container(width=1080, key="page")


# --------------------------------------------------------------------------- #
# Sections (only the active one renders)
# --------------------------------------------------------------------------- #

if active == STEP_UPLOAD and not has_file:
    # First screen. Show the job being done, then ask for a file.
    with page:
        st.title("Clean up a messy spreadsheet")
        st.markdown(
            "Upload a CSV or Excel file. Data Cleaner finds the usual problems, shows you each "
            "one, and gives you back a clean file with a report of every change."
        )
        st.space(12)
        upload_col, sample_col = st.columns([3, 2], gap="medium", vertical_alignment="bottom")
        with upload_col:
            uploaded = st.file_uploader("Your file", type=["csv", "xlsx"], key="uploader")
        with sample_col:
            st.markdown("No file with you? Use a small messy sales report.")
            sample_clicked = st.button("Try it with sample data", type="primary", key="load_sample")
        st.space("small")
        st.markdown("**What it does to a sheet**")
        st.html(example_sheet())
        st.caption("Crossed out in red is removed. Green is what the clean file says. "
                   "You can undo any choice before you download.")
        if uploaded is not None:
            load_file(uploaded.getvalue(), uploaded.name)
        if sample_clicked:
            load_file(SAMPLE_PATH.read_bytes(), SAMPLE_PATH.name)


elif active == STEP_UPLOAD:
    with page:
        step_heading(STEP_UPLOAD)
        st.markdown(f"**{st.session_state.file_name}** has {plural(raw_grid.shape[0], 'row')} and "
                    f"{plural(raw_grid.shape[1], 'column')}.")
        if len(sheets) > 1:
            # Workbooks often keep one table per tab (one per team, month...).
            st.selectbox(
                f"This workbook has {len(sheets)} sheets. Which one do you want to clean?",
                sheets, index=sheets.index(st.session_state.sheet_name),
                key="sheet_choice", on_change=switch_sheet, width=420,
                help="Each sheet is cleaned on its own, so switching starts its choices fresh.",
            )
        raw_view(MAX_PREVIEW_ROWS, marked=False)
        with st.expander("Use a different file"):
            uploaded = st.file_uploader("Your file", type=["csv", "xlsx"], key="uploader")
            if uploaded is not None:
                load_file(uploaded.getvalue(), uploaded.name)


elif active == STEP_HEADER:
    with page:
        step_heading(STEP_HEADER)
        if not header_ready:
            st.warning("The row with the column names isn't clear in this file. Find it below and "
                       "enter its row number.", icon=":material/error:")
            header_picker(default=0)
            raw_view(MAX_PREVIEW_ROWS, marked=False)
        else:
            n_title, n_junk = len(ingest_result.dropped_metadata), len(ingest_result.dropped_junk)
            found = f"The column names are on **row {ingest_result.header_row + 1}**. "
            if n_title or n_junk:
                found += (f"Removed {plural(n_title, 'row')} above them and "
                          f"{plural(n_junk, 'blank or total row')} below.")
            else:
                found += "There were no extra rows to remove."
            st.success(found, icon=":material/check_circle:")
            raw_view(MAX_PREVIEW_ROWS, marked=True)
            st.caption("Red rows are taken out. The green row has the column names. "
                       "Row numbers match your file.")
            with st.expander("Wrong row? Choose it yourself"):
                header_picker(default=ingest_result.header_row)
                if st.session_state.confirmed_header_row is not None:
                    if st.button("Go back to automatic", key="header_auto"):
                        st.session_state.confirmed_header_row = None
                        st.rerun()


elif active == STEP_MISSING:
    with page:
        step_heading(STEP_MISSING)
        mr = pipe.missing_report
        if mr.total_missing == 0:
            st.success("No missing values. Every cell has something in it.", icon=":material/check_circle:")
        else:
            n_rows = len(mr.rows_with_missing)
            st.markdown(f"**{plural(mr.total_missing, 'missing value')}** in {plural(n_rows, 'row')}.")
            by_col = mr.column_summary[mr.column_summary["missing_count"] > 0]
            st.dataframe(
                pd.DataFrame({
                    "Column": by_col.index.astype(str),
                    "Missing": by_col["missing_count"].astype(int).to_numpy(),
                    "Share of the column": by_col["missing_percent"].to_numpy(),
                }),
                hide_index=True, width=620,
                column_config={"Share of the column": st.column_config.ProgressColumn(
                    min_value=0, max_value=100, format="%.0f%%")},
            )
            st.space(12)
            st.markdown("**Rows with something missing**")
            shown = ingest_result.data.loc[mr.rows_with_missing[:MAX_PREVIEW_ROWS]]
            css = mr.missing_mask.loc[shown.index].map(lambda missing: CELL_MISSING if missing else "")
            shown, css = with_file_rows(shown), with_file_rows(css)
            show_table(shown, css)
            st.caption("Yellow cells are missing. They stay as they are in the clean file.")


elif active == STEP_DUPES:
    with page:
        step_heading(STEP_DUPES)
        dup = pipe.dup_result
        if dup.duplicate_count == 0:
            st.success("No repeated rows." if pipe.dup_scope_label == "all columns"
                       else f"No repeated rows when comparing {pipe.dup_scope_label}.",
                       icon=":material/check_circle:")
        else:
            copies = dup.duplicate_count - len(dup.groups)
            st.markdown(f"**{plural(len(dup.groups), 'row')}** appear more than once, "
                        f"which adds {plural(copies, 'extra copy', 'extra copies')}."
                        if len(dup.groups) > 1 else
                        f"**1 row** appears more than once, which adds "
                        f"{plural(copies, 'extra copy', 'extra copies')}.")
            st.session_state.setdefault("w_dup_strategy_label", dec["dup_strategy_label"])
            st.radio(
                "What should happen to the copies?", list(DUP_CHOICES),
                format_func=DUP_CHOICES.get, index=None,
                key="w_dup_strategy_label", on_change=sync, args=("dup_strategy_label",),
            )
            # One table with the copies next to each other. Once a choice is
            # made, the rows that will be removed turn red.
            order = [i for group in dup.groups for i in group][:MAX_PREVIEW_ROWS]
            shown = ingest_result.data.loc[order]
            gone = set(pipe.dup_drop_idx)
            css = pd.DataFrame("", index=shown.index, columns=shown.columns)
            css.loc[css.index.isin(gone)] = CELL_REMOVED
            show_table(with_file_rows(shown), with_file_rows(css))
            if gone:
                st.caption(f"Red rows will be removed ({plural(len(gone), 'row')}).")
            elif dec["dup_strategy_label"] is None:
                st.caption("Nothing is removed until you choose.")
        with st.expander("Compare only some columns", expanded=dec["dup_scope"] != "Full row (all columns)"):
            st.session_state.setdefault("w_dup_scope", dec["dup_scope"])
            st.segmented_control(
                "Two rows are the same when these match", ["Full row (all columns)", "A subset of columns"],
                key="w_dup_scope", on_change=sync, args=("dup_scope",), selection_mode="single",
                format_func={"Full row (all columns)": "Every column",
                             "A subset of columns": "Only the columns I pick"}.get,
            )
            if dec["dup_scope"] == "A subset of columns":
                st.session_state.setdefault("w_dup_subset", dec["dup_subset"])
                st.multiselect(
                    "Columns to compare", list(ingest_result.data.columns),
                    key="w_dup_subset", on_change=sync, args=("dup_subset",),
                    placeholder="Choose columns, like an email or an ID",
                )


elif active == STEP_DATES:
    with page:
        step_heading(STEP_DATES)
        st.session_state.setdefault("w_date_cols", dec["date_cols"] or [])
        st.multiselect(
            "Columns with dates", list(ingest_result.data.columns), key="w_date_cols",
            on_change=sync_date_cols, placeholder="Choose columns",
            help="Filled in from the column names. Add or remove any column.",
        )
        if not dec["date_cols"]:
            st.info("No date columns chosen, so no dates will be changed.", icon=":material/info:")
        for r in pipe.date_results:
            col = r["column"]
            st.space(12)
            st.subheader(str(col))
            if r["status"] == "pending":
                res = standardize_dates_cached(ingest_result.data[col])
                if res.column_order == "conflict":
                    st.warning("Some dates here can only be day first and others can only be month "
                               "first. Pick how to read the ones that could be either.",
                               icon=":material/error:")
                else:
                    st.warning("These dates can be read two ways, and nothing in the column settles "
                               "it. Only you know which one is right.", icon=":material/error:")
                st.session_state.setdefault(
                    f"w_date_order_{col}", dec["date_order"].get(col, _UNDECIDED))
                st.radio(
                    "In this column, 03/04/2026 means", list(DATE_CHOICES),
                    format_func=DATE_CHOICES.get, key=f"w_date_order_{col}",
                    on_change=sync_map, args=("date_order", col),
                )
                st.caption("The column stays as it is until you choose.")
                continue

            before = ingest_result.data[col].fillna("").astype(str)
            after = r["applied"].fillna("").astype(str)
            differs = before.index[before != after]
            msg = f"Standardized **{plural(r['ok'], 'date')}**. "
            msg += ("They were all written this way already." if not len(differs)
                    else f"**{len(differs)}** had to be rewritten.")
            if r["flagged"]:
                msg += (f" **{r['flagged']}** could not be parsed, so "
                        f"{'it stays' if r['flagged'] == 1 else 'they stay'} as typed.")
            st.success(msg, icon=":material/check_circle:")
            reading = {"dayfirst": "the day comes first, so 03/04 is April 3",
                       "monthfirst": "the month comes first, so 03/04 is March 4"}.get(r["order"])
            if r["status"] == "standardized":
                st.markdown(f"You said {reading}.")
                # The person picked this order, so give them a way back.
                if st.button("Change this column's date order", key=f"reset_date_order_{col}"):
                    reset_date_order(col)
                    st.rerun()
            elif reading:
                st.markdown(f"Other dates in the column show that {reading}.")

            if len(differs):
                differs = differs[:MAX_PREVIEW_ROWS]
                pair = pd.DataFrame({"Before": before[differs], "After": after[differs]})
                css = pd.DataFrame({"Before": CELL_REMOVED, "After": CELL_NEW}, index=pair.index)
                show_table(with_file_rows(pair), with_file_rows(css))
            if r["flagged"]:
                st.markdown("**Could not be read as a date**")
                unread = r["unread"].fillna("").astype(str).str.strip().replace("", "(empty)")
                st.html(chips(unread.unique()[:40]))


elif active == STEP_ENTITY:
    with page:
        step_heading(STEP_ENTITY)
        st.session_state.setdefault("w_entity_cols", dec["entity_cols"])
        skip = [*(dec["date_cols"] or []), *dec["entity_cols"]]
        suggestions = suggest_name_columns(ingest_result.data, skip)
        if suggestions:
            st.markdown("Worth checking in this file:")
            with st.container(horizontal=True):
                for col, n in suggestions:
                    st.button(f"Check **{col}** ({plural(n, 'name')})", key=f"suggest_{col}",
                              type="secondary" if pipe.entity_columns else "primary",
                              on_click=add_name_column, args=(col,))
        elif not pipe.entity_columns:
            st.success("No column has a name that looks spelled more than one way. You can still "
                       "pick a column to check it yourself.", icon=":material/check_circle:")
        st.multiselect(
            "Columns to check", list(ingest_result.data.columns), key="w_entity_cols",
            on_change=sync, args=("entity_cols",), placeholder="Choose columns",
        )

        assessor = None
        # Each column is reviewed on its own. Decisions are keyed per column, so
        # working on one never touches another's.
        for col in pipe.entity_columns:
            matches = pipe.entity_matches_by_col[col]
            groups, pairs = matches.high_confidence_groups, matches.ambiguous_pairs
            # Matching ignores spaces around a name, so count that way too.
            counts = ingest_result.data[col].astype(str).str.strip().value_counts()
            st.space(12)
            st.subheader(str(col))
            if not groups and not pairs:
                st.success("Every name in this column is spelled one way.", icon=":material/check_circle:")
                continue
            if groups:
                with st.container(horizontal=True, vertical_alignment="center"):
                    st.markdown("**Almost certainly the same name.** Tick the ones to combine.")
                    if len(groups) > 1:
                        st.button("Combine all of them", key=f"merge_all_{col}",
                                  on_click=merge_every_group, args=(col, len(groups)))
            for i, group in enumerate(groups):
                with st.container(border=True):
                    spellings, target, tick = st.columns([5, 4, 2], vertical_alignment="bottom")
                    with spellings:
                        n_cells = int(sum(counts.get(v, 0) for v in {str(v).strip() for v in group.values}))
                        st.caption(f"Spelled {len(group.values)} ways in {plural(n_cells, 'row')}")
                        st.html(chips(group.values))
                    ck = f"w_entity_high_canon_{col}_{i}"
                    st.session_state.setdefault(
                        ck, dec["entity_high_canon"].get(col, {}).get(i, group.canonical_suggestion))
                    target.selectbox("Write them all as", group.values, key=ck,
                                     on_change=sync_entity_item, args=("entity_high_canon", col, i))
                    mk = f"w_entity_high_merge_{col}_{i}"
                    st.session_state.setdefault(
                        mk, dec["entity_high_merge"].get(col, {}).get(i, False))
                    tick.checkbox("Combine", key=mk,
                                  on_change=sync_entity_item, args=("entity_high_merge", col, i))

            if pairs:
                st.space(12)
                st.markdown("**Not sure about these.** They look alike but could be different, "
                            "so they stay separate unless you say so.")
                # AI is only ever asked about these uncertain pairs.
                st.session_state.setdefault("w_use_ai", dec["use_ai"])
                if col == next(c for c in pipe.entity_columns
                               if pipe.entity_matches_by_col[c].ambiguous_pairs):
                    st.checkbox("Ask AI for a second opinion", key="w_use_ai",
                                on_change=sync, args=("use_ai",),
                                help="The AI only suggests. You still decide.")
                    if dec["use_ai"]:
                        try:
                            api_key = resolve_anthropic_api_key()
                            if api_key is None:
                                raise RuntimeError("ANTHROPIC_API_KEY not found")
                            assessor = make_anthropic_assessor(api_key=api_key)
                        except Exception:
                            st.info("AI isn't set up on this copy of the app, so decide these "
                                    "yourself. To set it up, add ANTHROPIC_API_KEY to the app's "
                                    "secrets.", icon=":material/info:")
            for j, pair in enumerate(pairs):
                with st.container(border=True):
                    if assessor is not None:
                        cache_key = (col, pair.value_a, pair.value_b)
                        if cache_key not in st.session_state.entity_ai_cache:
                            st.session_state.entity_ai_cache[cache_key] = assessor(
                                pair.value_a, pair.value_b)
                        pair.ai_assessment = st.session_state.entity_ai_cache[cache_key]
                    names, decision = st.columns([5, 6], vertical_alignment="bottom")
                    with names:
                        st.caption(f"{pair.score:.0f}% alike")
                        st.html(chips([pair.value_a, pair.value_b]))
                    rk = f"w_entity_amb_merge_ui_{col}_{j}"
                    st.session_state.setdefault(
                        rk, "Merge them"
                        if dec["entity_amb_merge"].get(col, {}).get(j) else "Keep separate")
                    decision.radio(
                        "Are they the same?", ["Keep separate", "Merge them"], key=rk, horizontal=True,
                        format_func={"Keep separate": "No, keep separate", "Merge them": "Yes, combine"}.get,
                        on_change=sync_amb_merge, args=(col, j))
                    if pair.ai_assessment is not None:
                        verdict, color = {
                            AI_LIKELY_SAME: ("probably the same", "green"),
                            AI_LIKELY_DIFFERENT: ("probably different", "red"),
                        }.get(pair.ai_assessment.verdict, ("not sure", "orange"))
                        st.caption(f":{color}[**AI thinks: {verdict}.**] {pair.ai_assessment.rationale}")
                    if st.session_state.get(rk) == "Merge them":
                        ak = f"w_entity_amb_canon_{col}_{j}"
                        st.session_state.setdefault(
                            ak, dec["entity_amb_canon"].get(col, {}).get(j, pair.value_a))
                        st.selectbox("Write both as", [pair.value_a, pair.value_b], key=ak, width=360,
                                     on_change=sync_entity_item, args=("entity_amb_canon", col, j))


elif active == STEP_RESULT:
    with page:
        step_heading(STEP_RESULT)
        waiting = waiting_steps()
        if waiting:
            with st.container(border=True, horizontal=True, vertical_alignment="center"):
                st.markdown(":orange[:material/error:] **Something still needs you.** "
                            "You can download now, but those parts are left unchanged.")
                for s in waiting:
                    if st.button(f"Go to {STEP_LABELS[s]}", key=f"fix_{s}"):
                        go_to(s)
            st.space(12)

        # Rows in, rows out. The numbers always add up (see ui.row_math).
        st.html(row_math(
            total=len(raw_grid), extra=len(raw_grid) - len(ingest_result.data),
            copies=pipe.dup_removed, kept=len(pipe.cleaned),
        ))
        fixed = [plural(dates_fixed, "date")] if dates_fixed else []
        fixed += [plural(names_fixed, "name")] if names_fixed else []
        sentence = (" and ".join(fixed) + " rewritten. ") if fixed else "No cells needed changing. "
        if pipe.missing_report.total_missing:
            sentence += (f"{plural(pipe.missing_report.total_missing, 'missing value')} found in your "
                         "file and left as is.")
        st.markdown(sentence)

        stem = st.session_state.file_name.rsplit(".", 1)[0]
        if len(sheets) > 1:
            stem += "_" + str(st.session_state.sheet_name).replace(" ", "_")
        with st.container(horizontal=True):
            st.download_button("Download Excel", data=to_excel_bytes(pipe.cleaned),
                               file_name=f"{stem}_cleaned.xlsx", type="primary",
                               mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                               icon=":material/download:")
            st.download_button("Download CSV", data=to_csv_bytes(pipe.cleaned),
                               file_name=f"{stem}_cleaned.csv", mime="text/csv",
                               icon=":material/download:")
            st.download_button("Download report", data=pipe.report.encode("utf-8"),
                               file_name=f"{stem}_report.md", mime="text/markdown",
                               icon=":material/description:")

        st.space(12)
        clean_tab, changes_tab = st.tabs(["Clean file", f"What changed ({len(changes)})"])
        with clean_tab:
            shown = pipe.cleaned.head(MAX_PREVIEW_ROWS)
            css = highlight_mask(shown, changes).map(lambda changed: CELL_NEW if changed else "")
            show_table(shown, css, hide_index=True)
            note = "Green cells were changed. Everything else is exactly as it was in your file."
            if len(pipe.cleaned) > MAX_PREVIEW_ROWS:
                note += f" Showing the first {MAX_PREVIEW_ROWS} of {len(pipe.cleaned):,} rows."
            st.caption(note)
        with changes_tab:
            if changes.empty:
                st.info("No cells have changed. Dates you fix and names you combine show up here, "
                        "with the old value next to the new one.", icon=":material/info:")
            else:
                listed = changes.head(MAX_PREVIEW_ROWS)
                table = pd.DataFrame({
                    "Row": [file_rows[i] for i in listed["row"]],
                    "Column": listed["column"].to_numpy(),
                    "Before": listed["before"].to_numpy(), "After": listed["after"].to_numpy(),
                })
                css = pd.DataFrame("", index=table.index, columns=table.columns)
                css["Before"], css["After"] = CELL_REMOVED, CELL_NEW
                show_table(table, css, hide_index=True,
                           column_config={"Row": st.column_config.NumberColumn(width=60)})
                note = "Row numbers match your original file."
                if len(changes) > MAX_PREVIEW_ROWS:
                    note += f" Showing the first {MAX_PREVIEW_ROWS} of {len(changes):,} changes."
                st.caption(note)


elif active == STEP_LOG:
    with page:
        step_heading(STEP_LOG)
        st.markdown("\n".join(f"{n}. {entry.summary}" for n, entry in enumerate(pipe.audit, start=1)))
        st.space(12)
        with st.expander("Read the full report"):
            # The report has its own "#" title; one level down fits this page.
            st.markdown(pipe.report.replace("\n## ", "\n#### ").replace("# Data-cleaning", "### Data-cleaning", 1))


if has_file:
    with page:
        render_step_footer(active)
