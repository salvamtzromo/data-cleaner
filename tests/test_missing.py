"""Tests for src/data_cleaner/missing.py — missing-value detection.

Covers: true NaN, empty strings, whitespace-only strings, common placeholder
text (case-insensitive), a column with no missing values, and a row with
multiple missing fields.
"""

import numpy as np
import pandas as pd

from data_cleaner.missing import find_missing


def test_true_nan_values_are_detected():
    df = pd.DataFrame({"age": [25, np.nan, 40]})
    result = find_missing(df)

    assert list(result.missing_mask["age"]) == [False, True, False]
    assert result.column_summary.loc["age", "missing_count"] == 1
    assert result.total_missing == 1


def test_empty_and_whitespace_only_strings_are_detected():
    df = pd.DataFrame({"city": ["Boston", "", "   ", "Reno"]})
    result = find_missing(df)

    assert list(result.missing_mask["city"]) == [False, True, True, False]
    assert result.column_summary.loc["city", "missing_count"] == 2


def test_common_placeholder_text_is_detected_case_insensitively():
    df = pd.DataFrame(
        {"notes": ["N/A", "none", "-", "NULL", " n/a ", "a real note"]}
    )
    result = find_missing(df)

    assert list(result.missing_mask["notes"]) == [
        True,   # "N/A"
        True,   # "none"
        True,   # "-"
        True,   # "NULL"
        True,   # " n/a " -> stripped + lowercased -> "n/a"
        False,  # "a real note"
    ]
    assert result.column_summary.loc["notes", "missing_count"] == 5


def test_column_with_no_missing_values():
    df = pd.DataFrame({"id": [1, 2, 3], "code": ["AB", "CD", "EF"]})
    result = find_missing(df)

    assert result.column_summary.loc["id", "missing_count"] == 0
    assert result.column_summary.loc["code", "missing_count"] == 0
    assert result.column_summary.loc["id", "missing_percent"] == 0.0
    assert result.total_missing == 0
    assert len(result.rows_with_missing) == 0


def test_row_with_multiple_missing_fields():
    df = pd.DataFrame(
        {
            "name": ["Alice", "Bob"],
            "email": ["a@x.com", "N/A"],
            "phone": ["555-1234", ""],
        }
    )
    result = find_missing(df)

    assert result.row_missing_count[0] == 0
    assert result.row_missing_count[1] == 2
    assert result.row_missing_columns[0] == []
    assert sorted(result.row_missing_columns[1]) == ["email", "phone"]
    assert list(result.rows_with_missing) == [1]


def test_column_summary_percentages_are_correct():
    df = pd.DataFrame({"score": [1, None, None, 4]})
    result = find_missing(df)

    assert result.column_summary.loc["score", "missing_count"] == 2
    assert result.column_summary.loc["score", "missing_percent"] == 50.0


def test_original_dataframe_is_not_modified():
    df = pd.DataFrame({"notes": ["N/A", "", "real value"]})
    original_values = list(df["notes"])

    find_missing(df)

    assert list(df["notes"]) == original_values
