"""Tests for data_cleaner/ui.py — the HTML the app draws itself."""

import re

from data_cleaner.ui import chips, example_sheet, plural, row_math


def test_plural_reads_naturally():
    assert plural(1, "row") == "1 row"
    assert plural(3, "row") == "3 rows"
    assert plural(2, "extra copy", "extra copies") == "2 extra copies"
    assert plural(50000, "row") == "50,000 rows"


def test_row_math_shows_numbers_that_add_up():
    # 20 rows - 8 that aren't data - 2 copies = 10 clean rows.
    html = row_math(total=20, extra=8, copies=2, kept=10)
    numbers = [int(n.replace("−", "-").replace(",", "")) for n in re.findall(r"<b>(.*?)</b>", html)]
    assert numbers == [20, -8, -2, 10]
    assert sum(numbers[:3]) == numbers[3]


def test_values_from_a_file_cannot_inject_html():
    html = chips(["<script>alert(1)</script>", "Acme & Sons"])
    assert "<script>" not in html
    assert "Acme &amp; Sons" in html


def test_example_sheet_marks_removed_and_new_values():
    html = example_sheet()
    assert "<del>03/04/2026</del><ins>2026-04-03</ins>" in html
    assert html.count('class="dc-gone"') == 3
