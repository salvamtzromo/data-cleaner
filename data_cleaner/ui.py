"""ui.py — the small pieces of HTML and CSS the app draws itself.

Everything here is a plain string builder (no Streamlit, no data logic), so
app.py stays about layout and these stay easy to test.

THE ONE VISUAL IDEA: a corrected spreadsheet. Whatever the tool removes is
struck through in red, whatever it writes is green. The first screen, the
header step and the "What changed" list all use the same two marks, so a
person only has to learn them once.

Values that come from a user's file always go through `html.escape`.
"""

from __future__ import annotations

from html import escape

INK = "#14231d"
MUTED = "#5b6b64"
LINE = "#d9e1dd"
GREEN = "#0b6b4b"
GREEN_TINT = "#e3f3eb"
RED = "#b3261e"
RED_TINT = "#fce9e7"
AMBER_TINT = "#fdf0d5"

# Cell styles for st.dataframe (it draws on a canvas, so it takes colors but
# not a strikethrough).
CELL_NEW = f"background-color: {GREEN_TINT}; color: {GREEN}"
CELL_REMOVED = f"background-color: {RED_TINT}; color: {RED}"
CELL_MISSING = f"background-color: {AMBER_TINT}"

# `.st-key-...` classes come from the `key=` of a Streamlit element. They are
# the supported way to style one specific element.
CSS = f"""<style>
.st-key-steps button {{ justify-content: flex-start; padding: .3rem .65rem; min-height: 2.3rem; }}
.st-key-steps button > div, .st-key-steps button > div > span,
.st-key-steps button div[data-testid="stMarkdownContainer"] {{ width: 100%; justify-content: flex-start; }}
.st-key-steps button p {{ display: flex; align-items: center; gap: .45rem; width: 100%; white-space: nowrap; font-size: .92rem; }}
.st-key-steps button p > span:last-child:not(:first-child) {{ margin-left: auto; font-size: .8rem; font-weight: 400; }}
.st-key-steps button[kind="secondary"] {{ background: transparent; border-color: transparent; }}
.st-key-steps button[kind="secondary"]:hover:not(:disabled) {{ background: #fff; border-color: {LINE}; }}
.st-key-steps {{ gap: .2rem !important; }}

/* Less empty space above the title. */
[data-testid="stMainBlockContainer"] {{ padding-top: 3.25rem; }}
/* Unselected radio circles were almost invisible on white. */
[data-testid="stRadio"] label:not(:has(input:checked)) > div > div:first-child {{ box-shadow: inset 0 0 0 1.5px #83948c; }}

.dc-sheet {{ overflow-x: auto; border: 1px solid {LINE}; border-radius: 6px; background: #fff; }}
.dc-sheet table {{ border-collapse: collapse; width: 100%; font-size: .86rem; color: {INK};
  font-variant-numeric: tabular-nums; margin: 0; }}
.dc-sheet td, .dc-sheet th {{ border: 0; border-bottom: 1px solid {LINE}; border-right: 1px solid {LINE};
  padding: .42rem .6rem; text-align: left; white-space: nowrap; font-weight: 400; }}
.dc-sheet tr:last-child td {{ border-bottom: 0; }}
.dc-sheet td:last-child {{ border-right: 0; }}
.dc-sheet td.dc-n {{ background: #f2f6f4; color: {MUTED}; text-align: right; width: 2.2rem; padding: .42rem .5rem; }}
.dc-sheet tr.dc-head td:not(.dc-n):not(.dc-why) {{ font-weight: 700; }}
.dc-sheet tr.dc-gone td:not(.dc-n):not(.dc-why) {{ background: {RED_TINT}; color: {RED}; text-decoration: line-through; }}
.dc-sheet td.dc-why {{ color: {MUTED}; white-space: normal; min-width: 8.5rem; }}
.dc-sheet td.dc-fix {{ background: {GREEN_TINT}; }}
.dc-sheet del, .dc-chips del {{ color: {RED}; margin-right: .35rem; }}
.dc-sheet ins {{ color: {GREEN}; font-weight: 700; text-decoration: none; }}

.dc-math {{ display: flex; flex-wrap: wrap; align-items: stretch; gap: .5rem 1.1rem; color: {INK}; }}
.dc-math > div {{ display: flex; flex-direction: column; max-width: 9.5rem; }}
.dc-math b {{ font-size: 1.9rem; line-height: 1.15; font-weight: 700; font-variant-numeric: tabular-nums; }}
.dc-math span {{ color: {MUTED}; font-size: .86rem; line-height: 1.35; }}
.dc-math .dc-out b {{ color: {RED}; }}
.dc-math .dc-kept b {{ color: {GREEN}; }}
.dc-math .dc-kept {{ border-left: 2px solid {GREEN}; padding-left: 1.1rem; }}

.dc-chips {{ display: flex; flex-wrap: wrap; gap: .4rem; }}
.dc-chips span {{ border: 1px solid {LINE}; border-radius: 4px; padding: .15rem .5rem; background: #fff;
  color: {INK}; font-size: .92rem; white-space: pre; }}
</style>"""


def plural(n: int, one: str, many: str | None = None) -> str:
    """`plural(1, "row")` -> "1 row", `plural(3, "row")` -> "3 rows"."""
    return f"{n:,} {one if n == 1 else (many or one + 's')}"


def _fix(old: str, new: str) -> str:
    return f'<td class="dc-fix"><del>{escape(old)}</del><ins>{escape(new)}</ins></td>'


def example_sheet() -> str:
    """The first screen's picture of what the app does: part of the sample
    file (real row numbers), corrected the way the app corrects it."""
    def cells(*values):
        return "".join(f"<td>{escape(v)}</td>" for v in values)

    rows = [
        ("1", "dc-gone", '<td colspan="4">Harbor Supply Co</td>', "Title rows removed"),
        ("5", "dc-head", cells("order_id", "customer", "order_date", "amount"), "Column names found"),
        ("6", "", cells("1001", "Acme Inc") + _fix("03/04/2026", "2026-04-03") + cells("100"),
         "Dates in one format"),
        ("8", "", cells("1003") + _fix("ACME", "Acme Inc") + _fix("05/04/2026", "2026-04-05") + cells("150"),
         "One spelling per name"),
        ("12", "", cells("1007", "Delta Ltd", "2026-04-16", "300"), ""),
        ("13", "dc-gone", cells("1007", "Delta Ltd", "2026-04-16", "300"), "Repeated row removed"),
        ("20", "dc-gone", cells("TOTAL", "", "", "1805"), "Total row removed"),
    ]
    body = "".join(
        f'<tr class="{cls}"><td class="dc-n">{n}</td>{tds}<td class="dc-why">{why}</td></tr>'
        for n, cls, tds, why in rows
    )
    return f'<div class="dc-sheet"><table><tbody>{body}</tbody></table></div>'


def row_math(total: int, extra: int, copies: int, kept: int) -> str:
    """Rows in the file, minus what was taken out, equals the clean file.

    `extra` includes the header row itself, so the numbers always add up:
    total - extra - copies == kept.
    """
    parts = [
        ("", f"{total:,}", "rows in your file"),
        ("dc-out", f"−{extra:,}", "column names, titles, blanks and totals"),
        ("dc-out" if copies else "", f"−{copies:,}" if copies else "0", "repeated rows"),
        ("dc-kept", f"{kept:,}", "clean rows"),
    ]
    return '<div class="dc-math">' + "".join(
        f'<div class="{cls}"><b>{number}</b><span>{label}</span></div>' for cls, number, label in parts
    ) + "</div>"


def chips(values) -> str:
    """A row of boxed values, e.g. every spelling of one company."""
    return '<div class="dc-chips">' + "".join(f"<span>{escape(str(v))}</span>" for v in values) + "</div>"
