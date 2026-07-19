"""app.py — Streamlit UI wrapping the cleaning pipeline (Layer 2).

WHAT THIS VERSION DOES (four steps, end to end):
    1. Upload a CSV or Excel file.
    2. Diagnose it with the three deterministic modules we built in Layer 1
       (missing.find_missing, duplicates.find_duplicates,
       dates.standardize_dates), showing what's wrong column by column.
    3. Where a fix needs human judgment (which day/month order a date column
       uses; whether/how to remove duplicate rows), ask the user. Nothing is
       changed without their input.
    4. Let the user download the cleaned file plus a plain-English report.

DELIBERATELY NOT IN THIS VERSION (later layers): fuzzy entity matching, the
audit trail, and missing-value *filling* (missing values are diagnosed and
reported here, but filling is a separate human-approved step for later).

This file stays a THIN presentation layer: every actual data decision is made
by the tested functions in src/data_cleaner. The UI only collects a file,
shows their structured results, gathers the user's choices, and feeds those
choices back into the same functions (e.g. standardize_dates(force_order=...)).

RUN LOCALLY:
    source .venv/bin/activate
    streamlit run app.py
"""

from __future__ import annotations

import hashlib
import io
import os
from typing import Optional

import pandas as pd
import streamlit as st

from data_cleaner.dates import standardize_dates
from data_cleaner.duplicates import find_duplicates
from data_cleaner.entity_matching import (
    AI_LIKELY_DIFFERENT,
    AI_LIKELY_SAME,
    apply_merges,
    find_entity_matches,
    make_anthropic_assessor,
)
from data_cleaner.ingest import ingest, read_raw
from data_cleaner.missing import find_missing

# Radio labels for the day/month choice, mapped to what standardize_dates wants.
_UNDECIDED = "Not yet decided"
_ORDER_LABELS = {
    "Day-first — 03/04 = 3 April (DD/MM/YYYY)": "dayfirst",
    "Month-first — 03/04 = March 4 (MM/DD/YYYY)": "monthfirst",
}

# Column-name hints used only to PRE-SELECT likely date columns. The user can
# always override the selection; this is a convenience, not a decision.
_DATE_NAME_HINTS = ("date", "day", "dob", "time", "_at", "created", "updated")


# --------------------------------------------------------------------------- #
# Helpers (loading / conversion / report). Kept above the page flow so the
# main body below reads as a straightforward top-to-bottom script.
# --------------------------------------------------------------------------- #

@st.cache_data(show_spinner=False)
def read_raw_cached(data: bytes, filename: str) -> pd.DataFrame:
    """Cached wrapper around ingest.read_raw.

    Returns the header-LESS raw grid (every row is data at this point). Header
    detection happens in step 0 below, before any cleaning. Reads everything
    as strings with no automatic NaN conversion so our own detectors — not
    pandas — decide what counts as missing/junk.
    """
    return read_raw(data, filename)


def resolve_anthropic_api_key() -> Optional[str]:
    """Find the Anthropic API key: st.secrets first, then the OS environment.

    Priority order matches Streamlit convention: `.streamlit/secrets.toml`
    (per-deployment config, e.g. on Streamlit Community Cloud) takes
    precedence over a shell-level ANTHROPIC_API_KEY, since secrets.toml is
    the more specific, app-scoped source. Neither is required — if both are
    absent this returns None and the AI toggle degrades gracefully (see the
    entity-matching section below).

    secrets.toml is never read as a file directly; `st.secrets` is Streamlit's
    own accessor, which simply returns {} when no secrets.toml exists — so
    this is safe to call whether or not the file is present.
    """
    try:
        key = st.secrets.get("ANTHROPIC_API_KEY")
        if key:
            return key
    except Exception:
        pass  # no secrets.toml at all — st.secrets access can raise; ignore
    return os.environ.get("ANTHROPIC_API_KEY")


def file_identity(data: bytes, filename: str) -> str:
    """A stable identity for the uploaded file (name + content hash).

    Used to detect "the user uploaded a different file" so we can reset any
    header-row choice they confirmed for the PREVIOUS file. Without this, a
    header manually confirmed for file A would silently keep being applied
    to an unrelated file B that happens to need a different header row (or
    doesn't have that many rows at all).
    """
    return f"{filename}:{hashlib.md5(data).hexdigest()}"


def suggest_date_columns(df: pd.DataFrame) -> list[str]:
    """Pre-select columns whose NAME hints they hold dates (user can change)."""
    return [
        col
        for col in df.columns
        if any(hint in str(col).lower() for hint in _DATE_NAME_HINTS)
    ]


def to_csv_bytes(df: pd.DataFrame) -> bytes:
    return df.to_csv(index=False).encode("utf-8")


def to_excel_bytes(df: pd.DataFrame) -> bytes:
    buffer = io.BytesIO()
    with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
        df.to_excel(writer, index=False)
    return buffer.getvalue()


def build_report(
    filename: str,
    original_shape: tuple[int, int],
    ingest_result,
    missing_report,
    dup_result,
    dup_strategy: str,
    dup_removed: int,
    date_outcomes: dict,
    entity_summary: dict,
    final_shape: tuple[int, int],
) -> str:
    """Assemble a plain-English Markdown report of findings and changes.

    Note: this lives here in the UI layer for now. Once Layer 4 adds the
    audit trail, report generation should move into report.py and be driven
    by recorded change-events rather than rebuilt from the diagnosis.
    """
    lines: list[str] = []
    lines.append(f"# Data-cleaning report — {filename}")
    lines.append("")
    lines.append(
        f"Raw file: **{original_shape[0]} rows × {original_shape[1]} columns** "
        "(before header detection)."
    )
    lines.append("")

    # Header / junk (step 0) ----------------------------------------------
    lines.append("## Header & junk detection")
    lines.append(
        f"Header located on raw row **{ingest_result.header_row}**. "
        f"Removed **{len(ingest_result.dropped_metadata)}** metadata row(s) "
        f"above it and **{len(ingest_result.dropped_junk)}** junk row(s) "
        "(blank separators / subtotal-total summary rows) from within the data."
    )
    if ingest_result.dropped_junk:
        lines.append("")
        for idx, reason in ingest_result.dropped_junk:
            lines.append(f"- Raw row {idx}: {reason}")
    lines.append("")

    # Missing values -------------------------------------------------------
    lines.append("## Missing values")
    total_missing = missing_report.total_missing
    if total_missing == 0:
        lines.append("No missing values detected.")
    else:
        n_rows = len(missing_report.rows_with_missing)
        lines.append(
            f"Detected **{total_missing}** missing values across "
            f"**{n_rows}** row(s). Counted as missing: true blanks, empty or "
            "whitespace-only text, and placeholders like `N/A`, `none`, `-`."
        )
        lines.append("")
        lines.append("| Column | Missing | % |")
        lines.append("| --- | ---: | ---: |")
        for col, row in missing_report.column_summary.iterrows():
            if row["missing_count"] > 0:
                lines.append(
                    f"| {col} | {int(row['missing_count'])} | "
                    f"{row['missing_percent']}% |"
                )
        lines.append("")
        lines.append(
            "_Missing values were reported only — none were filled or dropped "
            "in this version._"
        )
    lines.append("")

    # Duplicates -----------------------------------------------------------
    lines.append("## Duplicate rows")
    scope = "all columns" if dup_result.subset is None else ", ".join(dup_result.subset)
    if dup_result.duplicate_count == 0:
        lines.append(f"No duplicate rows detected (comparing {scope}).")
    else:
        lines.append(
            f"Detected **{dup_result.duplicate_count}** row(s) in "
            f"**{len(dup_result.groups)}** group(s), comparing {scope} "
            "(whitespace and letter-casing ignored for comparison)."
        )
        if dup_strategy == "none":
            lines.append("")
            lines.append("Decision: **kept all rows** (nothing removed).")
        else:
            kept = "first" if dup_strategy == "first" else "last"
            lines.append("")
            lines.append(
                f"Decision: kept the **{kept}** row of each group; "
                f"removed **{dup_removed}** duplicate row(s)."
            )
    lines.append("")

    # Dates ----------------------------------------------------------------
    lines.append("## Date standardization")
    if not date_outcomes:
        lines.append("No columns were selected for date standardization.")
    else:
        for col, info in date_outcomes.items():
            lines.append(f"### `{col}`")
            if info["status"] == "pending":
                lines.append(
                    "**Left unchanged** — the column is order-ambiguous and no "
                    "day/month order was chosen, so nothing was guessed."
                )
            else:
                # Both "standardized" (order needed a human decision) and
                # "clean" (order was already unambiguous) columns can still
                # contain values that failed to parse for OTHER reasons (an
                # unrecognized format, a typo, a calendar-invalid date). That
                # count must be reported either way — it has nothing to do
                # with whether the order itself was ambiguous, and burying it
                # in only one of the two branches is exactly how a real
                # unparsed value like "Apr 15 2026" used to go unreported.
                prefix = (
                    f"Order used: **{info['order']}**. "
                    if info["status"] == "standardized"
                    else ""
                )
                if info["flagged"]:
                    tail = (
                        f"; **{info['flagged']}** value(s) could not be parsed "
                        "and were left unchanged for review."
                    )
                else:
                    tail = (
                        " (order unambiguous)."
                        if info["status"] == "clean"
                        else "."
                    )
                lines.append(
                    f"{prefix}Standardized **{info['ok']}** value(s) to "
                    f"`YYYY-MM-DD`{tail}"
                )
            lines.append("")

    # Entity matching ------------------------------------------------------
    lines.append("## Fuzzy entity matching")
    if not entity_summary.get("column"):
        lines.append("Not run (no column selected).")
    else:
        merged = entity_summary["high_merged"] + entity_summary["ambiguous_merged"]
        lines.append(
            f"Scanned column `{entity_summary['column']}`. Merged "
            f"**{entity_summary['high_merged']}** high-confidence group(s) and "
            f"**{entity_summary['ambiguous_merged']}** ambiguous pair(s) — "
            f"{merged} merge decision(s) total, all user-confirmed."
        )
    lines.append("")

    lines.append("## Result")
    lines.append(
        f"Cleaned file: **{final_shape[0]} rows × {final_shape[1]} columns**."
    )
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
# Page flow
# --------------------------------------------------------------------------- #

st.set_page_config(page_title="Data Cleaner", layout="wide")
st.title("🧹 Data Cleaner")
st.caption(
    "Upload a messy CSV/Excel file → see what's wrong → decide the judgment "
    "calls → download the cleaned file and a report. Nothing is changed "
    "without your input."
)

uploaded = st.file_uploader("Upload a CSV or Excel file", type=["csv", "xlsx"])
if uploaded is None:
    st.info("Upload a file to begin. Try `data/samples/messy_dates.csv`.")
    st.stop()

raw_grid = read_raw_cached(uploaded.getvalue(), uploaded.name)

# --- 0 · Locate the real header & strip junk (runs BEFORE any diagnosis) --- #
st.subheader("0 · Header & junk detection")

# A NEW file must not inherit a header choice confirmed for a DIFFERENT file
# (wrong row number, or a row that doesn't even exist in the new file).
current_key = file_identity(uploaded.getvalue(), uploaded.name)
if st.session_state.get("ingest_file_key") != current_key:
    st.session_state["ingest_file_key"] = current_key
    st.session_state["confirmed_header_row"] = None

auto = ingest(raw_grid)

if st.session_state["confirmed_header_row"] is not None:
    # A header choice was confirmed by a button click on some EARLIER rerun.
    # st.button() itself only returns True on the exact rerun it was clicked
    # on — it resets to False on every subsequent rerun (e.g. the ones
    # triggered by picking a date column further down the page). Reading the
    # confirmation back out of session_state, instead of re-checking the
    # button's return value, is what makes it survive later interactions.
    ingest_result = ingest(
        raw_grid, header_row=st.session_state["confirmed_header_row"]
    )
    st.success(
        f"Header confirmed on row {ingest_result.header_row}. "
        f"Kept {len(ingest_result.data)} data row(s)."
    )
    if st.button("Change header row"):
        st.session_state["confirmed_header_row"] = None
        st.rerun()

elif auto.needs_user_input:
    # Don't guess: show the top of the raw file and let the user pick.
    st.warning(auto.message)
    st.caption("Here are the first rows exactly as uploaded (row numbers on the left):")
    st.dataframe(raw_grid.head(15), width="stretch")
    header_choice = st.number_input(
        "Which row is the header? (0-based, matching the numbers above)",
        min_value=0,
        max_value=len(raw_grid) - 1,
        value=0,
        step=1,
        key="header_choice_ambiguous",
    )
    if st.button("Use this row as the header"):
        # Persist the decision itself, not just this run's button click, so
        # it survives every later rerun this session — see the comment above.
        st.session_state["confirmed_header_row"] = int(header_choice)
        st.rerun()
    st.stop()  # nothing downstream runs until the user confirms

else:
    # Confident auto-detection — but still let the user override it. This
    # path uses only value-holding widgets (checkbox/number_input), which
    # Streamlit already rehydrates from session_state on every rerun on its
    # own, so — unlike the button-gated path above — nothing extra is needed
    # here for the live preview to survive later interactions.
    st.success(auto.message)
    override = st.checkbox(
        "The header looks wrong — let me pick it myself",
        key="header_override_checkbox",
    )
    if override:
        st.dataframe(raw_grid.head(15), width="stretch")
        header_choice = st.number_input(
            "Which row is the header? (0-based)",
            min_value=0,
            max_value=len(raw_grid) - 1,
            value=int(auto.header_row),
            step=1,
            key="header_override_input",
        )
        if st.button("Confirm this header row"):
            st.session_state["confirmed_header_row"] = int(header_choice)
            st.rerun()
        # Live preview of the override, even before the user clicks confirm.
        ingest_result = ingest(raw_grid, header_row=int(header_choice))
    else:
        ingest_result = auto

raw_df = ingest_result.data

# Show exactly what was discarded, so nothing is removed invisibly.
if ingest_result.dropped_metadata or ingest_result.dropped_junk:
    with st.expander(
        f"Removed {len(ingest_result.dropped_metadata)} metadata row(s) and "
        f"{len(ingest_result.dropped_junk)} junk row(s) — click to review"
    ):
        if ingest_result.dropped_metadata:
            st.markdown("**Metadata rows above the header (discarded):**")
            st.dataframe(
                raw_grid.loc[ingest_result.dropped_metadata], width="stretch"
            )
        if ingest_result.dropped_junk:
            st.markdown("**Junk rows within the data (discarded):**")
            junk_idx = [i for i, _ in ingest_result.dropped_junk]
            junk_view = raw_grid.loc[junk_idx].copy()
            junk_view.columns = [str(c) for c in junk_view.columns]
            junk_view["reason"] = [r for _, r in ingest_result.dropped_junk]
            st.dataframe(junk_view, width="stretch")

st.subheader("1 · Data after header & junk removal")
st.write(f"**{raw_df.shape[0]} rows × {raw_df.shape[1]} columns**")
st.caption(
    "Not the final cleaned file yet — date standardization and duplicate "
    "handling happen further down, in the \"Cleaned result\" section."
)
st.dataframe(raw_df.head(20), width="stretch")

# --- 2 · Missing values (report only) ------------------------------------- #
st.subheader("2 · Missing values")
missing_report = find_missing(raw_df)
if missing_report.total_missing == 0:
    st.success("No missing values detected.")
else:
    st.warning(
        f"{missing_report.total_missing} missing value(s) across "
        f"{len(missing_report.rows_with_missing)} row(s). "
        "Blanks, whitespace-only cells, and placeholders like `N/A`/`none`/`-` "
        "all count as missing."
    )
    summary = missing_report.column_summary
    st.dataframe(
        summary[summary["missing_count"] > 0], width="stretch"
    )
    st.caption(
        "Percent shows how much of that column is empty — useful for "
        "spotting columns that are mostly unusable at a glance, not just a "
        "raw count."
    )
    st.caption(
        "Reported only — this version does not fill or drop missing values "
        "(that's a later, human-approved step)."
    )

# --- 3 · Duplicate rows --------------------------------------------------- #
st.subheader("3 · Duplicate rows")
dup_scope = st.radio(
    "Compare rows on:",
    ["Full row (all columns)", "A subset of columns"],
    horizontal=True,
)
subset = None
if dup_scope == "A subset of columns":
    subset = st.multiselect(
        "Columns that define a duplicate:", list(raw_df.columns)
    )
    if not subset:
        st.info("Select at least one column, or switch back to full-row.")

dup_result = find_duplicates(raw_df, subset=subset if subset else None)

dup_strategy = "none"
if dup_result.duplicate_count == 0:
    st.success("No duplicate rows detected.")
else:
    st.warning(
        f"{dup_result.duplicate_count} duplicate row(s) in "
        f"{len(dup_result.groups)} group(s). "
        "Whitespace and casing are ignored when comparing."
    )
    with st.expander("See the duplicate groups"):
        for i, group in enumerate(dup_result.groups, start=1):
            st.markdown(f"**Group {i}** — rows {group}")
            st.dataframe(raw_df.loc[group], width="stretch")

    strategy_label = st.radio(
        "What should happen to duplicates?",
        [
            "Do not remove — report only",
            "Keep the first row of each group",
            "Keep the last row of each group",
        ],
    )
    dup_strategy = {
        "Do not remove — report only": "none",
        "Keep the first row of each group": "first",
        "Keep the last row of each group": "last",
    }[strategy_label]

# --- 4 · Dates ------------------------------------------------------------ #
st.subheader("4 · Date columns")
date_cols = st.multiselect(
    "Which columns hold dates? (pre-filled from column names — adjust freely)",
    list(raw_df.columns),
    default=suggest_date_columns(raw_df),
)

# Collected as we render, then applied when building the cleaned file below.
date_outcomes: dict = {}
date_applied: dict = {}  # col -> Series of standardized values to write

for col in date_cols:
    st.markdown(f"**`{col}`**")
    result = standardize_dates(raw_df[col])
    counts = result.row_status.value_counts()
    # Capture whether a human decision was required BEFORE we (possibly)
    # re-run with a forced order, which would reset needs_user_input to False.
    user_resolved = result.needs_user_input

    if result.needs_user_input:
        if result.column_order == "conflict":
            st.error(
                f"`{col}` contains contradictory evidence — some values are "
                "only valid day-first, others only month-first. This usually "
                "means two different formats were mixed into one column. Pick "
                "the order you want applied; values that don't fit it will be "
                "flagged for review rather than guessed."
            )
        else:
            st.warning(
                f"`{col}` is order-ambiguous — e.g. `03/04/2026` could be "
                "3 April or March 4. Only you know which. Choose below; until "
                "you do, this column is left untouched."
            )
        choice = st.radio(
            f"Day/month order for `{col}`:",
            [_UNDECIDED, *_ORDER_LABELS.keys()],
            key=f"order_{col}",
        )
        if choice == _UNDECIDED:
            date_outcomes[col] = {"status": "pending"}
            st.caption("No order chosen yet — column left unchanged.")
            continue
        result = standardize_dates(raw_df[col], force_order=_ORDER_LABELS[choice])
        counts = result.row_status.value_counts()
        order_used = _ORDER_LABELS[choice]
    else:
        order_used = result.column_order

    ok = int(counts.get("ok", 0))
    flagged = int((result.row_status != "ok").sum())
    st.write(
        f"Standardized **{ok}** value(s) to `YYYY-MM-DD`"
        + (f"; **{flagged}** could not be parsed and are left as-is." if flagged else ".")
    )

    # Write standardized values only where parsing succeeded; leave every
    # other cell exactly as the user typed it (never destroy data).
    new_col = raw_df[col].copy()
    ok_mask = result.row_status == "ok"
    new_col[ok_mask] = result.standardized[ok_mask]
    date_applied[col] = new_col
    date_outcomes[col] = {
        "status": "standardized" if user_resolved else "clean",
        "order": order_used,
        "ok": ok,
        "flagged": flagged,
    }

# --- 5 · Fuzzy entity matching -------------------------------------------- #
st.subheader("5 · Fuzzy entity matching")
st.caption(
    "Optional. Pick a name/label column to find values that are probably the "
    "same real-world entity written differently (e.g. `Acme Inc` / `ACME` / "
    "`Acme, Inc.`). Grouping is deterministic; AI is used only to help judge "
    "the uncertain middle tier, and only if you turn it on."
)

_ENTITY_NONE = "— none (skip this step) —"
entity_col = st.selectbox(
    "Column to scan for duplicate entities:",
    [_ENTITY_NONE, *list(raw_df.columns)],
)

# {original_spelling -> chosen_canonical} for merges the user confirms below.
entity_mapping: dict = {}
entity_summary = {"column": None, "high_merged": 0, "ambiguous_merged": 0}

if entity_col != _ENTITY_NONE:
    entity_summary["column"] = entity_col
    matches = find_entity_matches(raw_df[entity_col])

    st.markdown("#### High-confidence groups")
    if not matches.high_confidence_groups:
        st.info("No high-confidence groups found.")
    for i, group in enumerate(matches.high_confidence_groups):
        st.markdown(
            f"**Group {i + 1}:** " + " · ".join(f"`{v}`" for v in group.values)
        )
        canonical = st.selectbox(
            "Merge all of these into:",
            group.values,
            index=group.values.index(group.canonical_suggestion),
            key=f"entity_canon_{entity_col}_{i}",
        )
        if st.checkbox(
            "✅ Merge this group", key=f"entity_merge_high_{entity_col}_{i}"
        ):
            for value in group.values:
                entity_mapping[value] = canonical
            entity_summary["high_merged"] += 1

    st.markdown("#### Ambiguous pairs — need judgment")
    st.caption(
        "These are similar but not confident. String similarity alone can't "
        "tell if they're the same entity — this is exactly where AI or your "
        "own judgment comes in."
    )

    use_ai = st.checkbox(
        "🤖 Use AI to assess these ambiguous pairs (optional)",
        key="entity_use_ai",
    )
    assessor = None
    if use_ai:
        try:
            api_key = resolve_anthropic_api_key()
            if api_key is None:
                raise RuntimeError("ANTHROPIC_API_KEY not found")
            assessor = make_anthropic_assessor(api_key=api_key)
        except Exception as exc:  # anthropic not installed / no API key
            st.info(
                "AI assist isn't configured "
                f"({type(exc).__name__}) — add ANTHROPIC_API_KEY to "
                "`.streamlit/secrets.toml` or set it as an environment "
                "variable, and install `anthropic`. Showing the pairs for "
                "your own review instead."
            )

    st.session_state.setdefault("entity_ai_cache", {})

    if not matches.ambiguous_pairs:
        st.info("No ambiguous pairs found.")
    for j, pair in enumerate(matches.ambiguous_pairs):
        if assessor is not None:
            cache_key = (entity_col, pair.value_a, pair.value_b)
            if cache_key not in st.session_state["entity_ai_cache"]:
                st.session_state["entity_ai_cache"][cache_key] = assessor(
                    pair.value_a, pair.value_b
                )
            pair.ai_assessment = st.session_state["entity_ai_cache"][cache_key]

        st.markdown(
            f"`{pair.value_a}`  vs  `{pair.value_b}`  "
            f"— similarity **{pair.score:.0f}**"
        )
        if pair.ai_assessment is not None:
            verdict_label = {
                AI_LIKELY_SAME: "🟢 likely the same",
                AI_LIKELY_DIFFERENT: "🔴 likely different",
            }.get(pair.ai_assessment.verdict, "🟡 unsure")
            st.caption(
                f"🤖 **AI-assisted suggestion (not a fact):** {verdict_label} — "
                f"{pair.ai_assessment.rationale}"
            )

        decision = st.radio(
            "Your decision:",
            ["Keep separate", "Merge them"],
            key=f"entity_amb_decision_{entity_col}_{j}",
            horizontal=True,
        )
        if decision == "Merge them":
            canonical = st.selectbox(
                "Merge into:",
                [pair.value_a, pair.value_b],
                key=f"entity_amb_canon_{entity_col}_{j}",
            )
            entity_mapping[pair.value_a] = canonical
            entity_mapping[pair.value_b] = canonical
            entity_summary["ambiguous_merged"] += 1

# --- 6 · Build the cleaned file ------------------------------------------- #
st.subheader("6 · Cleaned result")

cleaned = raw_df.copy()
for col, series in date_applied.items():
    cleaned[col] = series

# Apply the confirmed entity merges (nothing here happened without a click).
if entity_col != _ENTITY_NONE and entity_mapping:
    cleaned[entity_col] = apply_merges(cleaned[entity_col], entity_mapping)

dup_removed = 0
if dup_strategy in ("first", "last"):
    keep = "first" if dup_strategy == "first" else "last"
    drop_idx = []
    for group in dup_result.groups:
        # group is in the original row order; keep one end, drop the rest.
        to_drop = group[1:] if keep == "first" else group[:-1]
        drop_idx.extend(to_drop)
    dup_removed = len(drop_idx)
    cleaned = cleaned.drop(index=drop_idx)

col_a, col_b = st.columns(2)
col_a.metric("Rows", f"{cleaned.shape[0]}", delta=f"{cleaned.shape[0] - raw_df.shape[0]}")
col_b.metric("Duplicates removed", dup_removed)
st.dataframe(cleaned.head(20), width="stretch")

report_md = build_report(
    filename=uploaded.name,
    original_shape=raw_grid.shape,
    ingest_result=ingest_result,
    missing_report=missing_report,
    dup_result=dup_result,
    dup_strategy=dup_strategy,
    dup_removed=dup_removed,
    date_outcomes=date_outcomes,
    entity_summary=entity_summary,
    final_shape=cleaned.shape,
)

# --- 7 · Downloads -------------------------------------------------------- #
st.subheader("7 · Download")
stem = uploaded.name.rsplit(".", 1)[0]
d1, d2, d3 = st.columns(3)
d1.download_button(
    "⬇️ Cleaned CSV",
    data=to_csv_bytes(cleaned),
    file_name=f"{stem}_cleaned.csv",
    mime="text/csv",
)
d2.download_button(
    "⬇️ Cleaned Excel",
    data=to_excel_bytes(cleaned),
    file_name=f"{stem}_cleaned.xlsx",
    mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
)
d3.download_button(
    "⬇️ Report (Markdown)",
    data=report_md.encode("utf-8"),
    file_name=f"{stem}_report.md",
    mime="text/markdown",
)

with st.expander("Preview the report"):
    st.markdown(report_md)
