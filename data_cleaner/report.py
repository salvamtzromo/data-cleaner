"""report.py — turn the audit trail into a plain-English report.

WHAT IT DOES:
- Reads an AuditLog (see audit.py) and renders a Markdown report of everything
  that was found and changed, grouped by concern (header, missing, duplicates,
  dates, entities).

DETERMINISTIC BY DESIGN:
- The report is generated ONLY from the recorded facts in the audit log —
  never re-derived from the data and never embellished by an LLM. Same log in
  -> same report out. This is why report generation lives here, downstream of
  the log, rather than being hand-assembled next to the UI: the log is the
  single source of truth, and the report is a pure view of it.
"""

from __future__ import annotations

from .audit import (
    ACTION_DATE,
    ACTION_DUPLICATES,
    ACTION_ENTITY,
    ACTION_HEADER,
    ACTION_MISSING,
    ACTION_RESULT,
    ACTION_SOURCE,
    AuditLog,
)


def build_report(audit: AuditLog) -> str:
    """Render the full Markdown report from the audit log."""
    lines: list[str] = []

    source = audit.first(ACTION_SOURCE)
    filename = source.details.get("filename", "(unknown file)") if source else "(unknown file)"
    sheet = source.details.get("sheet") if source else None
    lines.append(f"# Data-cleaning report — {filename}" + (f" (sheet: {sheet})" if sheet else ""))
    lines.append("")
    if source:
        lines.append(
            f"Raw file: **{source.details['rows']} rows × "
            f"{source.details['cols']} columns** (before header detection)."
        )
        lines.append("")

    _render_header(lines, audit)
    _render_missing(lines, audit)
    _render_duplicates(lines, audit)
    _render_dates(lines, audit)
    _render_entities(lines, audit)
    _render_result(lines, audit)

    return "\n".join(lines)


def _render_header(lines: list, audit: AuditLog) -> None:
    lines.append("## Header & junk detection")
    entry = audit.first(ACTION_HEADER)
    if entry is None:
        lines.append("Not recorded.")
    else:
        d = entry.details
        lines.append(
            f"Header located on raw row **{d['header_row']}**. "
            f"Removed **{d['metadata_removed']}** metadata row(s) above it and "
            f"**{len(d['junk'])}** junk row(s) (blank separators / "
            "subtotal-total summary rows) from within the data."
        )
        if d["junk"]:
            lines.append("")
            for idx, reason in d["junk"]:
                lines.append(f"- Raw row {idx}: {reason}")
    lines.append("")


def _render_missing(lines: list, audit: AuditLog) -> None:
    lines.append("## Missing values")
    entry = audit.first(ACTION_MISSING)
    if entry is None or entry.details["total"] == 0:
        lines.append("No missing values detected.")
    else:
        d = entry.details
        lines.append(
            f"Detected **{d['total']}** missing values across "
            f"**{d['rows_with_missing']}** row(s). Counted as missing: true "
            "blanks, empty or whitespace-only text, and placeholders like "
            "`N/A`, `none`, `-`."
        )
        lines.append("")
        lines.append("| Column | Missing | % |")
        lines.append("| --- | ---: | ---: |")
        for col in d["columns"]:
            lines.append(f"| {col['name']} | {col['count']} | {col['percent']}% |")
        lines.append("")
        lines.append(
            "_Missing values were reported only — none were filled or dropped "
            "in this version._"
        )
    lines.append("")


def _render_duplicates(lines: list, audit: AuditLog) -> None:
    lines.append("## Duplicate rows")
    entry = audit.first(ACTION_DUPLICATES)
    if entry is None or entry.details["count"] == 0:
        scope = entry.details["scope"] if entry else "all columns"
        lines.append(f"No duplicate rows detected (comparing {scope}).")
    else:
        d = entry.details
        lines.append(
            f"Detected **{d['count']}** row(s) in **{d['groups']}** group(s), "
            f"comparing {d['scope']} (whitespace and letter-casing ignored for "
            "comparison)."
        )
        if d["strategy"] == "none":
            lines.append("")
            lines.append("Decision: **kept all rows** (nothing removed).")
        else:
            kept = "first" if d["strategy"] == "first" else "last"
            lines.append("")
            lines.append(
                f"Decision: kept the **{kept}** row of each group; "
                f"removed **{d['removed']}** duplicate row(s)."
            )
    lines.append("")


def _render_dates(lines: list, audit: AuditLog) -> None:
    lines.append("## Date standardization")
    entries = audit.for_action(ACTION_DATE)
    if not entries:
        lines.append("No columns were selected for date standardization.")
        lines.append("")
        return
    for entry in entries:
        d = entry.details
        lines.append(f"### `{d['column']}`")
        if d["status"] == "pending":
            lines.append(
                "**Left unchanged** — the column is order-ambiguous and no "
                "day/month order was chosen, so nothing was guessed."
            )
        else:
            prefix = (
                f"Order used: **{d['order']}**. "
                if d["status"] == "standardized"
                else ""
            )
            if d["flagged"]:
                tail = (
                    f"; **{d['flagged']}** value(s) could not be parsed and "
                    "were left unchanged for review."
                )
            else:
                tail = " (order unambiguous)." if d["status"] == "clean" else "."
            lines.append(
                f"{prefix}Standardized **{d['ok']}** value(s) to "
                f"`YYYY-MM-DD`{tail}"
            )
        lines.append("")


def _render_entities(lines: list, audit: AuditLog) -> None:
    lines.append("## Fuzzy entity matching")
    entries = audit.for_action(ACTION_ENTITY)
    if not entries:
        lines.append("Not run (no column selected).")
    else:
        # One entry per reviewed column.
        for entry in entries:
            d = entry.details
            total = d["high_merged"] + d["ambiguous_merged"]
            lines.append(
                f"Scanned column `{d['column']}`. Merged "
                f"**{d['high_merged']}** high-confidence group(s) and "
                f"**{d['ambiguous_merged']}** ambiguous pair(s) — "
                f"{total} merge decision(s) total, all user-confirmed."
            )
    lines.append("")


def _render_result(lines: list, audit: AuditLog) -> None:
    lines.append("## Result")
    entry = audit.first(ACTION_RESULT)
    if entry is None:
        lines.append("No result recorded.")
    else:
        d = entry.details
        lines.append(
            f"Cleaned file: **{d['rows']} rows × {d['cols']} columns**."
        )
