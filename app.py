"""app.py — Streamlit UI for the data-cleaning pipeline.

STRUCTURE (visual/organizational — the cleaning logic lives in data_cleaner/):
- A sidebar lists the steps (Upload → Header → Missing → Duplicates → Dates →
  Entity matching → Cleaned result → Activity log & download) as buttons with a
  status icon each, so you can see at a glance what still needs attention and
  jump straight to any available step. Steps whose prerequisites aren't met yet
  (e.g. before the header is confirmed) are shown locked.
- Only the selected step renders in the main area.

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

# --- Small constants -------------------------------------------------------- #
_UNDECIDED = "Not yet decided"
_ORDER_LABELS = {
    "Day-first — 03/04 = 3 April (DD/MM/YYYY)": "dayfirst",
    "Month-first — 03/04 = March 4 (MM/DD/YYYY)": "monthfirst",
}
_DATE_NAME_HINTS = ("date", "day", "dob", "time", "_at", "created", "updated")
# The cleaned-file preview highlights changed cells in the theme's green, and
# shows at most this many rows (the download always has every row).
CHANGED_CELL_CSS = "background-color: #dcfce7; color: #14532d"
MAX_PREVIEW_ROWS = 500

# Step identifiers, their labels, and the icons shown in the sidebar.
STEP_UPLOAD = "upload"
STEP_HEADER = "header"
STEP_MISSING = "missing"
STEP_DUPES = "duplicates"
STEP_DATES = "dates"
STEP_ENTITY = "entity"
STEP_RESULT = "result"
STEP_LOG = "log"

STEP_LABELS = {
    STEP_UPLOAD: "Upload",
    STEP_HEADER: "Header & junk removal",
    STEP_MISSING: "Missing values",
    STEP_DUPES: "Duplicates",
    STEP_DATES: "Dates",
    STEP_ENTITY: "Entity matching",
    STEP_RESULT: "Cleaned result",
    STEP_LOG: "Activity log & download",
}
STEP_ORDER = list(STEP_LABELS.keys())

# Shorter names for the sidebar buttons, so none of them get cut off. The full
# names above stay as the page titles.
SIDEBAR_LABELS = {
    STEP_UPLOAD: "Upload",
    STEP_HEADER: "Headers & junk",
    STEP_MISSING: "Missing values",
    STEP_DUPES: "Duplicates",
    STEP_DATES: "Dates",
    STEP_ENTITY: "Entity matching",
    STEP_RESULT: "Cleaned result",
    STEP_LOG: "Log & download",
}

# A small, deliberately messy file that ships with the app, so a visitor with
# no messy file of their own can still see every step do something: title rows,
# blank and total rows, two missing values, an exact and a near duplicate,
# mixed date formats, and company names written several ways.
SAMPLE_PATH = Path(__file__).resolve().parent / "data" / "samples" / "demo_sales.csv"

# What the app fixes, shown on the first screen (icon, title, one-line example).
FEATURES = [
    (":material/table_rows:", "Headers & junk rows",
     "Finds the real header under title rows and drops blank, subtotal and total lines."),
    (":material/calendar_month:", "Messy dates",
     "Turns every date into YYYY-MM-DD, and asks you when 03/04 could mean two things."),
    (":material/content_copy:", "Duplicates",
     "Flags repeated rows, even with different spacing or capitals. You decide what goes."),
    (":material/merge:", "Name variations",
     "Sees that \"Acme Inc\", \"ACME\" and \"Acme, Inc.\" are one company and suggests a merge."),
]

# Status values and how each renders (sidebar button icon + main-area badge).
STATUS_LOCKED = "locked"
STATUS_TODO = "todo"          # available, nothing done yet / optional
STATUS_ATTENTION = "attention"  # a decision is waiting for the user
STATUS_DONE = "done"

STATUS_ICON = {
    STATUS_LOCKED: ":material/lock:",
    STATUS_TODO: ":material/radio_button_unchecked:",
    STATUS_ATTENTION: ":material/error:",
    STATUS_DONE: ":material/check_circle:",
}
# Colored version of each icon for the sidebar, so "done" and "needs your
# input" stand out at a glance (the active step's button keeps a plain icon,
# since it sits on the indigo background).
STATUS_ICON_COLORED = {
    STATUS_LOCKED: ":material/lock:",
    STATUS_TODO: ":gray[:material/radio_button_unchecked:]",
    STATUS_ATTENTION: ":orange[:material/error:]",
    STATUS_DONE: ":green[:material/check_circle:]",
}
STATUS_BADGE = {
    STATUS_TODO: ("Optional", "gray", ":material/radio_button_unchecked:"),
    STATUS_ATTENTION: ("Needs your input", "orange", ":material/error:"),
    STATUS_DONE: ("Done", "green", ":material/check_circle:"),
}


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
        "dup_strategy_label": "Do not remove — report only",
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
        f"Loaded `{filename}`{sheet_note} ({raw_grid.shape[0]} rows × {raw_grid.shape[1]} columns, raw).",
        filename=filename, sheet=sheet, rows=raw_grid.shape[0], cols=raw_grid.shape[1],
    )
    audit.record(
        ACTION_HEADER,
        f"Header set to raw row {ingest_result.header_row}; removed "
        f"{len(ingest_result.dropped_metadata)} metadata row(s) and "
        f"{len(ingest_result.dropped_junk)} junk row(s).",
        header_row=ingest_result.header_row,
        metadata_removed=len(ingest_result.dropped_metadata),
        junk=[[i, r] for i, r in ingest_result.dropped_junk],
    )

    # Missing (diagnosis only) --------------------------------------------
    missing_report = find_missing(raw_df)
    missing_cols = [
        {"name": c, "count": int(row["missing_count"]), "percent": row["missing_percent"]}
        for c, row in missing_report.column_summary.iterrows()
        if row["missing_count"] > 0
    ]
    audit.record(
        ACTION_MISSING,
        f"Diagnosed {missing_report.total_missing} missing value(s) across "
        f"{len(missing_report.rows_with_missing)} row(s) (reported, not changed).",
        total=missing_report.total_missing,
        rows_with_missing=len(missing_report.rows_with_missing),
        columns=missing_cols,
    )

    # Duplicates ----------------------------------------------------------
    subset = dec["dup_subset"] if dec["dup_scope"] == "A subset of columns" and dec["dup_subset"] else None
    dup_result = find_duplicates(raw_df, subset=subset)
    dup_scope_label = "all columns" if not subset else ", ".join(subset)
    dup_strategy = {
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
            f"No duplicate rows found (comparing {dup_scope_label})."
            if dup_result.duplicate_count == 0
            else f"{dup_result.duplicate_count} duplicate row(s) in "
            f"{len(dup_result.groups)} group(s); strategy '{dup_strategy}', removed {dup_removed}."
        ),
        count=dup_result.duplicate_count, groups=len(dup_result.groups),
        scope=dup_scope_label, strategy=dup_strategy, removed=dup_removed,
    )

    # Dates ---------------------------------------------------------------
    date_results: list = []
    for col in (dec["date_cols"] or []):
        if col not in raw_df.columns:
            continue
        res = standardize_dates(raw_df[col])
        user_resolved = res.needs_user_input
        if user_resolved:
            choice = dec["date_order"].get(col, _UNDECIDED)
            if choice == _UNDECIDED:
                audit.record(
                    ACTION_DATE,
                    f"`{col}`: order-ambiguous, left unchanged (no order chosen).",
                    column=col, status="pending", order=None, ok=0, flagged=0,
                )
                date_results.append({"column": col, "status": "pending", "applied": None})
                continue
            res = standardize_dates(raw_df[col], force_order=_ORDER_LABELS[choice])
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
            f"`{col}`: standardized {ok} value(s) to YYYY-MM-DD"
            + (f", {flagged} could not be parsed." if flagged else "."),
            column=col, status=status, order=order_used, ok=ok, flagged=flagged,
        )
        date_results.append({
            "column": col, "status": status, "order": order_used,
            "ok": ok, "flagged": flagged, "applied": applied,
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
            f"Entity matching on `{col}`: merged "
            f"{high_merged} high-confidence group(s) and "
            f"{ambiguous_merged} ambiguous pair(s).",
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
        f"Produced cleaned file ({cleaned.shape[0]} rows × {cleaned.shape[1]} columns).",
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
    if pipe.dup_result.duplicate_count == 0 or pipe.dup_strategy in ("first", "last"):
        s[STEP_DUPES] = STATUS_DONE
    else:
        s[STEP_DUPES] = STATUS_ATTENTION
    pending_dates = any(r["status"] == "pending" for r in pipe.date_results)
    s[STEP_DATES] = STATUS_ATTENTION if pending_dates else STATUS_DONE
    s[STEP_ENTITY] = STATUS_DONE if pipe.entity_columns else STATUS_TODO
    s[STEP_RESULT] = STATUS_DONE
    s[STEP_LOG] = STATUS_DONE
    return s


# --------------------------------------------------------------------------- #
# Page + state setup
# --------------------------------------------------------------------------- #

st.set_page_config(
    page_title="Data Cleaner",
    page_icon=":material/cleaning_services:",
    layout="wide",
    initial_sidebar_state="expanded",  # the sidebar IS the step navigation
)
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

sheets: list = []
if has_file:
    sheets = list_sheets_cached(st.session_state.file_bytes, st.session_state.file_name)
    raw_grid = read_raw_cached(st.session_state.file_bytes, st.session_state.file_name,
                               st.session_state.sheet_name)
    auto = ingest(raw_grid)
    if st.session_state.confirmed_header_row is not None:
        ingest_result = ingest(raw_grid, header_row=st.session_state.confirmed_header_row)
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

with st.sidebar:
    st.markdown("### :material/cleaning_services: Data Cleaner")
    st.caption("Upload → diagnose → decide → download. Nothing changes without you.")
    st.space("small")
    for step in STEP_ORDER:
        status = statuses[step]
        active = dec["active_step"] == step
        # One full-width button per step with ONE status icon. On the active
        # step the icon is plain (white on indigo); elsewhere it is colored, so
        # "done" (green) and "needs your input" (orange) stand out at a glance.
        icon = STATUS_ICON[status] if active else STATUS_ICON_COLORED[status]
        if st.button(
            f"{icon}&nbsp; {SIDEBAR_LABELS[step]}",
            key=f"nav_{step}",
            type="primary" if active else "secondary",
            width="stretch",
            disabled=status == STATUS_LOCKED,
        ):
            dec["active_step"] = step
            st.rerun()
    st.space("medium")
    st.caption(
        ":material/lock: locked · :material/error: needs input · "
        ":material/check_circle: done"
    )


def section_header(step: str) -> None:
    """Render a section title with its status badge for clear hierarchy."""
    status = statuses[step]
    st.title(STEP_LABELS[step])
    if status in STATUS_BADGE:
        label, color, icon = STATUS_BADGE[status]
        st.badge(label, color=color, icon=icon)
    st.space("small")


def render_step_footer(step: str) -> None:
    """Previous/Next buttons in the main content area, mirroring sidebar nav.

    Next is disabled when the NEXT step is still locked — i.e. the current
    step hasn't been completed enough to proceed — reusing the exact same
    `statuses` (from compute_statuses()) the sidebar already relies on, so the
    two navigation surfaces can never disagree about what's available.
    """
    idx = STEP_ORDER.index(step)
    prev_step = STEP_ORDER[idx - 1] if idx > 0 else None
    next_step = STEP_ORDER[idx + 1] if idx < len(STEP_ORDER) - 1 else None

    st.space("large")
    footer_prev, _, footer_next = st.columns([1, 2, 1])
    with footer_prev:
        if prev_step is not None:
            if st.button(
                STEP_LABELS[prev_step], icon=":material/arrow_back:",
                key="footer_prev", width="stretch",
            ):
                dec["active_step"] = prev_step
                st.rerun()
    with footer_next:
        if next_step is not None:
            next_locked = statuses[next_step] == STATUS_LOCKED
            if st.button(
                STEP_LABELS[next_step], icon=":material/arrow_forward:",
                key="footer_next", type="primary", width="stretch",
                disabled=next_locked,
            ):
                dec["active_step"] = next_step
                st.rerun()
            if next_locked:
                st.caption(
                    f"Complete this step to unlock **{STEP_LABELS[next_step]}**.",
                    text_alignment="right",
                )


active = dec["active_step"]


# --------------------------------------------------------------------------- #
# Sections (only the active one renders)
# --------------------------------------------------------------------------- #

if active == STEP_UPLOAD:
    with st.container(border=True):
        section_header(STEP_UPLOAD)
        if not has_file:
            # First screen: say what the app does before asking for a file.
            st.markdown(
                "Turn a messy spreadsheet into a clean file, plus a plain-English report "
                "of every change. **Nothing changes without your OK.**"
            )
            for column, (icon, title, text) in zip(st.columns(len(FEATURES)), FEATURES):
                with column.container(border=True, height="stretch"):
                    st.markdown(f"{icon} **{title}**")
                    st.caption(text)
            st.space("small")

        uploaded = st.file_uploader("Upload a CSV or Excel file", type=["csv", "xlsx"])
        if uploaded is not None:
            load_file(uploaded.getvalue(), uploaded.name)

        if has_file:
            st.success(f"Loaded **{st.session_state.file_name}**.", icon=":material/check_circle:")
            if len(sheets) > 1:
                # Workbooks often keep one table per tab (one per team, month,
                # region...). Cleaning used to read only the first tab.
                st.selectbox(
                    f"This workbook has {len(sheets)} sheets. Which one should be cleaned?",
                    sheets, index=sheets.index(st.session_state.sheet_name),
                    key="sheet_choice", on_change=switch_sheet,
                    help="Switching sheets starts that sheet's decisions fresh.",
                )
            st.caption(f"{raw_grid.shape[0]} rows × {raw_grid.shape[1]} columns (raw, before header detection).")
            st.dataframe(raw_grid.head(15), width="stretch")
            st.caption("Next: confirm the header row in **Header & junk removal**.")
        else:
            # No file handy (most people trying the live app): one click loads
            # the bundled sample, which goes through the exact same steps.
            button_col, text_col = st.columns([1, 3], vertical_alignment="center")
            with button_col:
                if st.button("Try it with sample data", icon=":material/science:",
                             type="primary", key="load_sample", width="stretch"):
                    load_file(SAMPLE_PATH.read_bytes(), SAMPLE_PATH.name)
            text_col.caption(
                "No file handy? Load a small sales report with title rows, totals, "
                "mixed date formats, duplicates and company names written several ways."
            )


elif active == STEP_HEADER:
    with st.container(border=True):
        section_header(STEP_HEADER)
        auto = ingest(raw_grid)

        if st.session_state.confirmed_header_row is not None:
            st.success(
                f"Header confirmed on row {ingest_result.header_row}. "
                f"Kept {len(ingest_result.data)} data row(s).",
                icon=":material/check_circle:",
            )
            if st.button("Change header row", icon=":material/edit:"):
                st.session_state.confirmed_header_row = None
                st.rerun()
        elif auto.needs_user_input:
            st.warning(auto.message, icon=":material/error:")
            st.caption("First rows exactly as uploaded (row numbers on the left):")
            st.dataframe(raw_grid.head(15), width="stretch")
            choice = st.number_input(
                "Which row is the header? (0-based)", min_value=0,
                max_value=len(raw_grid) - 1, value=0, step=1, key="header_choice_ambiguous",
            )
            if st.button("Use this row as the header", type="primary", icon=":material/check:"):
                st.session_state.confirmed_header_row = int(choice)
                st.rerun()
        else:
            st.success(auto.message, icon=":material/check_circle:")
            if st.checkbox("The header looks wrong — let me pick it myself",
                           key="header_override_checkbox"):
                st.dataframe(raw_grid.head(15), width="stretch")
                choice = st.number_input(
                    "Which row is the header? (0-based)", min_value=0,
                    max_value=len(raw_grid) - 1, value=int(auto.header_row), step=1,
                    key="header_override_input",
                )
                if st.button("Confirm this header row", type="primary", icon=":material/check:"):
                    st.session_state.confirmed_header_row = int(choice)
                    st.rerun()

        if header_ready and (ingest_result.dropped_metadata or ingest_result.dropped_junk):
            with st.expander(
                f"Removed {len(ingest_result.dropped_metadata)} metadata row(s) and "
                f"{len(ingest_result.dropped_junk)} junk row(s)",
                icon=":material/delete_sweep:",
            ):
                if ingest_result.dropped_metadata:
                    st.caption("Metadata rows above the header:")
                    st.dataframe(raw_grid.loc[ingest_result.dropped_metadata], width="stretch")
                if ingest_result.dropped_junk:
                    st.caption("Junk rows within the data:")
                    idx = [i for i, _ in ingest_result.dropped_junk]
                    view = raw_grid.loc[idx].copy()
                    view.columns = [str(c) for c in view.columns]
                    view["reason"] = [r for _, r in ingest_result.dropped_junk]
                    st.dataframe(view, width="stretch")

        if header_ready:
            st.space("small")
            st.caption("Data after header & junk removal (not the final file yet):")
            st.dataframe(ingest_result.data.head(15), width="stretch")


elif active == STEP_MISSING:
    with st.container(border=True):
        section_header(STEP_MISSING)
        mr = pipe.missing_report
        if mr.total_missing == 0:
            st.success("No missing values detected.", icon=":material/check_circle:")
        else:
            st.warning(
                f"{mr.total_missing} missing value(s) across {len(mr.rows_with_missing)} row(s). "
                "Blanks, whitespace-only cells, and placeholders like `N/A` / `none` / `-` all count.",
                icon=":material/error:",
            )
            summary = mr.column_summary
            st.dataframe(summary[summary["missing_count"] > 0], width="stretch")
            st.caption("Percent shows how much of each column is empty — a quick read on which "
                       "columns are mostly unusable.")
            st.caption("Reported only — this version does not fill or drop missing values.")


elif active == STEP_DUPES:
    with st.container(border=True):
        section_header(STEP_DUPES)
        st.session_state.setdefault("w_dup_scope", dec["dup_scope"])
        st.segmented_control(
            "Compare rows on", ["Full row (all columns)", "A subset of columns"],
            key="w_dup_scope", on_change=sync, args=("dup_scope",),
            selection_mode="single",
        )
        if dec["dup_scope"] == "A subset of columns":
            st.session_state.setdefault("w_dup_subset", dec["dup_subset"])
            st.multiselect(
                "Columns that define a duplicate", list(ingest_result.data.columns),
                key="w_dup_subset", on_change=sync, args=("dup_subset",),
            )

        dup = pipe.dup_result
        if dup.duplicate_count == 0:
            st.success(f"No duplicate rows detected (comparing {pipe.dup_scope_label}).",
                       icon=":material/check_circle:")
        else:
            st.warning(
                f"{dup.duplicate_count} duplicate row(s) in {len(dup.groups)} group(s), "
                f"comparing {pipe.dup_scope_label}. Whitespace and casing are ignored.",
                icon=":material/error:",
            )
            with st.expander("See the duplicate groups", icon=":material/content_copy:"):
                for i, group in enumerate(dup.groups, start=1):
                    st.caption(f"Group {i} — rows {group}")
                    st.dataframe(ingest_result.data.loc[group], width="stretch")
            st.session_state.setdefault("w_dup_strategy_label", dec["dup_strategy_label"])
            st.radio(
                "What should happen to duplicates?",
                ["Do not remove — report only",
                 "Keep the first row of each group",
                 "Keep the last row of each group"],
                key="w_dup_strategy_label", on_change=sync, args=("dup_strategy_label",),
            )
            if pipe.dup_removed:
                st.caption(f"Will remove {pipe.dup_removed} row(s) from the cleaned file.")


elif active == STEP_DATES:
    with st.container(border=True):
        section_header(STEP_DATES)
        st.session_state.setdefault("w_date_cols", dec["date_cols"] or [])
        st.multiselect(
            "Which columns hold dates? (pre-filled from column names — adjust freely)",
            list(ingest_result.data.columns), key="w_date_cols",
            on_change=sync_date_cols,
        )
        if not dec["date_cols"]:
            st.caption("No date columns selected.")
        for r in pipe.date_results:
            col = r["column"]
            with st.container(border=True):
                st.markdown(f"**`{col}`**")
                if r["status"] == "pending":
                    res = standardize_dates(ingest_result.data[col])
                    if res.column_order == "conflict":
                        st.error(
                            f"`{col}` mixes day-first and month-first values. Pick the order to "
                            "apply; values that don't fit are flagged, not guessed.",
                            icon=":material/error:",
                        )
                    else:
                        st.warning(
                            f"`{col}` is order-ambiguous — `03/04/2026` could be 3 April or "
                            "March 4. Only you know which.",
                            icon=":material/error:",
                        )
                    st.session_state.setdefault(
                        f"w_date_order_{col}", dec["date_order"].get(col, _UNDECIDED))
                    st.radio(
                        f"Day/month order for `{col}`", [_UNDECIDED, *_ORDER_LABELS.keys()],
                        key=f"w_date_order_{col}", on_change=sync_map,
                        args=("date_order", col),
                    )
                    st.caption("Left unchanged until you choose.")
                else:
                    msg = f"Standardized **{r['ok']}** value(s) to `YYYY-MM-DD`"
                    msg += f"; **{r['flagged']}** could not be parsed and are left as-is." if r["flagged"] else "."
                    st.success(msg, icon=":material/check_circle:")
                    if r["status"] == "standardized":
                        # This column WAS ambiguous and the user picked an order —
                        # give them a way back to that choice, since there was
                        # previously no way to undo it once made.
                        st.caption(f"Order applied: **{r['order']}**.")
                        if st.button(
                            "Change this column's date order",
                            key=f"reset_date_order_{col}", icon=":material/undo:",
                        ):
                            reset_date_order(col)
                            st.rerun()


elif active == STEP_ENTITY:
    with st.container(border=True):
        section_header(STEP_ENTITY)
        st.caption(
            "Optional. Find values that are probably the same entity written differently "
            "(e.g. `Acme Inc` / `ACME` / `Acme, Inc.`). Grouping is deterministic; AI only "
            "assists the uncertain middle tier, and only if you turn it on."
        )
        st.session_state.setdefault("w_entity_cols", dec["entity_cols"])
        st.multiselect(
            "Which columns hold entity names to match? (add as many as you like)",
            list(ingest_result.data.columns), key="w_entity_cols",
            on_change=sync, args=("entity_cols",),
        )

        # One AI toggle, shared across all reviewed columns.
        st.session_state.setdefault("w_use_ai", dec["use_ai"])
        st.checkbox("Use AI to assess ambiguous pairs (optional)",
                    key="w_use_ai", on_change=sync, args=("use_ai",))
        assessor = None
        if dec["use_ai"]:
            try:
                api_key = resolve_anthropic_api_key()
                if api_key is None:
                    raise RuntimeError("ANTHROPIC_API_KEY not found")
                assessor = make_anthropic_assessor(api_key=api_key)
            except Exception as exc:
                st.info(
                    f"AI assist isn't configured ({type(exc).__name__}) — add "
                    "ANTHROPIC_API_KEY to `.streamlit/secrets.toml` or the environment "
                    "and install `anthropic`. Showing the pairs for manual review.",
                    icon=":material/info:",
                )

        if not pipe.entity_columns:
            st.caption("No columns selected.")
        # Each selected column is reviewed in its own expander. Decisions are keyed
        # per column, so working one column never touches another's decisions.
        for col in pipe.entity_columns:
            matches = pipe.entity_matches_by_col[col]
            n_high = len(matches.high_confidence_groups)
            n_amb = len(matches.ambiguous_pairs)
            with st.expander(f"`{col}` — {n_high} group(s), {n_amb} ambiguous pair(s)",
                             icon=":material/merge:", expanded=len(pipe.entity_columns) == 1):
                if not matches.high_confidence_groups:
                    st.caption("No high-confidence groups found.")
                for i, group in enumerate(matches.high_confidence_groups):
                    with st.container(border=True):
                        st.markdown("**Group:** " + " · ".join(f"`{v}`" for v in group.values))
                        ck = f"w_entity_high_canon_{col}_{i}"
                        st.session_state.setdefault(
                            ck, dec["entity_high_canon"].get(col, {}).get(i, group.canonical_suggestion))
                        st.selectbox("Merge all of these into", group.values, key=ck,
                                     on_change=sync_entity_item, args=("entity_high_canon", col, i))
                        mk = f"w_entity_high_merge_{col}_{i}"
                        st.session_state.setdefault(
                            mk, dec["entity_high_merge"].get(col, {}).get(i, False))
                        st.checkbox("Merge this group", key=mk,
                                    on_change=sync_entity_item, args=("entity_high_merge", col, i))

                if matches.ambiguous_pairs:
                    st.markdown("**Ambiguous pairs — need judgment**")
                for j, pair in enumerate(matches.ambiguous_pairs):
                    with st.container(border=True):
                        if assessor is not None:
                            cache_key = (col, pair.value_a, pair.value_b)
                            if cache_key not in st.session_state.entity_ai_cache:
                                st.session_state.entity_ai_cache[cache_key] = assessor(
                                    pair.value_a, pair.value_b)
                            pair.ai_assessment = st.session_state.entity_ai_cache[cache_key]
                        st.markdown(f"`{pair.value_a}`  vs  `{pair.value_b}` — "
                                    f"similarity **{pair.score:.0f}**")
                        if pair.ai_assessment is not None:
                            verdict = {
                                AI_LIKELY_SAME: (":material/link: likely the same", "green"),
                                AI_LIKELY_DIFFERENT: (":material/link_off: likely different", "red"),
                            }.get(pair.ai_assessment.verdict, (":material/help: unsure", "orange"))
                            st.caption(f":{verdict[1]}[**AI suggestion (not a fact):** {verdict[0]}] — "
                                       f"{pair.ai_assessment.rationale}")
                        rk = f"w_entity_amb_merge_ui_{col}_{j}"
                        st.session_state.setdefault(
                            rk, "Merge them"
                            if dec["entity_amb_merge"].get(col, {}).get(j) else "Keep separate")
                        st.radio("Your decision", ["Keep separate", "Merge them"], key=rk,
                                 horizontal=True, on_change=sync_amb_merge, args=(col, j))
                        if st.session_state.get(rk) == "Merge them":
                            ak = f"w_entity_amb_canon_{col}_{j}"
                            st.session_state.setdefault(
                                ak, dec["entity_amb_canon"].get(col, {}).get(j, pair.value_a))
                            st.selectbox("Merge into", [pair.value_a, pair.value_b], key=ak,
                                         on_change=sync_entity_item, args=("entity_amb_canon", col, j))


elif active == STEP_RESULT:
    with st.container(border=True):
        section_header(STEP_RESULT)
        # Every cell that differs from the data after header & junk removal.
        # The cards, the green highlights and the "What changed" list all come
        # from this one comparison, so they always agree with each other.
        changes = cell_changes(ingest_result.data, pipe.cleaned)
        date_cols = {r["column"] for r in pipe.date_results if r["applied"] is not None}
        dates_fixed = int(changes["column"].isin(date_cols).sum())
        names_fixed = int(changes["column"].isin(pipe.entity_columns).sum())
        junk_removed = len(ingest_result.dropped_metadata) + len(ingest_result.dropped_junk)

        # The whole cleaning at a glance, before any table. Labels are kept
        # short so the five cards still fit on a laptop screen with the
        # sidebar open; the (?) tooltips carry the details.
        cards = st.columns(5)
        cards[0].metric("Rows kept", pipe.cleaned.shape[0], border=True,
                        delta=f"of {raw_grid.shape[0]} in your file", delta_color="off", delta_arrow="off",
                        help="Rows in the cleaned file, out of every row in the file you uploaded.")
        cards[1].metric("Junk rows", junk_removed, border=True,
                        help="Removed: title rows above the header, plus blank, subtotal and total rows.")
        cards[2].metric("Duplicates", pipe.dup_removed, border=True,
                        help="Duplicate rows removed. Only if you chose to remove them in the Duplicates step.")
        cards[3].metric("Cells fixed", len(changes), border=True,
                        help=f"{dates_fixed} date(s) standardized and {names_fixed} name(s) merged.")
        cards[4].metric("Missing", pipe.missing_report.total_missing, border=True,
                        help="Missing values found and reported. They are not filled in or deleted.")

        clean_tab, changes_tab = st.tabs([
            ":material/table_chart: Cleaned file",
            f":material/compare_arrows: What changed ({len(changes)})",
        ])
        with clean_tab:
            shown = pipe.cleaned.head(MAX_PREVIEW_ROWS)
            css = highlight_mask(shown, changes).map(lambda changed: CHANGED_CELL_CSS if changed else "")
            st.dataframe(shown.style.apply(lambda _: css, axis=None), width="stretch")
            note = "Green cells were changed by the cleaning."
            if len(pipe.cleaned) > MAX_PREVIEW_ROWS:
                note += f" Showing the first {MAX_PREVIEW_ROWS} of {len(pipe.cleaned)} rows."
            st.caption(note + " Download the full file in **Activity log & download**.")
        with changes_tab:
            if changes.empty:
                st.info("No cells have changed yet. Dates you standardize and names you merge "
                        "will show up here, old value next to new.", icon=":material/info:")
            else:
                st.dataframe(
                    changes, width="stretch", hide_index=True,
                    column_config={
                        "row": st.column_config.NumberColumn("Row", format="%d"),
                        "column": "Column", "before": "Before", "after": "After",
                    },
                )
                st.caption("Rows removed as duplicates aren't listed here. The activity log has them.")


elif active == STEP_LOG:
    with st.container(border=True):
        section_header(STEP_LOG)
        st.caption("Every meaningful decision this session, in order. This same log generates "
                   "the report — the report is just a rendered view of it.")
        with st.container(border=True):
            for entry in pipe.audit:
                st.markdown(f"`{entry.timestamp:%H:%M:%S}` · **{entry.action}** — {entry.summary}")

        st.space("medium")
        st.subheader("Download")
        stem = st.session_state.file_name.rsplit(".", 1)[0]
        if len(sheets) > 1:
            stem += "_" + str(st.session_state.sheet_name).replace(" ", "_")
        with st.container(horizontal=True):
            st.download_button("Cleaned CSV", data=to_csv_bytes(pipe.cleaned),
                               file_name=f"{stem}_cleaned.csv", mime="text/csv",
                               icon=":material/download:")
            st.download_button("Cleaned Excel", data=to_excel_bytes(pipe.cleaned),
                               file_name=f"{stem}_cleaned.xlsx",
                               mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                               icon=":material/download:")
            st.download_button("Report (Markdown)", data=pipe.report.encode("utf-8"),
                               file_name=f"{stem}_report.md", mime="text/markdown",
                               icon=":material/description:")

        with st.expander("Preview the report", icon=":material/description:"):
            st.markdown(pipe.report)


# All branches above converge here regardless of which section rendered, so
# Previous/Next are available on every step without repeating the call.
render_step_footer(active)
