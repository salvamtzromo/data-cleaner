"""Tests for src/data_cleaner/duplicates.py — exact duplicate detection.

Covers: full-row duplicates, column-subset duplicates, values that are
duplicates only after whitespace/casing normalization, and similar-but-not-
duplicate rows that must NOT be flagged.
"""

import pandas as pd

from data_cleaner.duplicates import find_duplicates


def test_exact_full_row_duplicates():
    df = pd.DataFrame(
        {
            "name": ["Alice", "Bob", "Alice"],
            "email": ["a@x.com", "b@x.com", "a@x.com"],
        }
    )
    result = find_duplicates(df)

    assert list(result.is_duplicate) == [True, False, True]
    assert result.duplicate_count == 2
    assert result.groups == [[0, 2]]
    assert result.subset is None


def test_column_subset_duplicates():
    # Same name + email, but a different "note" column. Under a full-row
    # comparison these are NOT duplicates; restricted to ["name", "email"]
    # they ARE.
    df = pd.DataFrame(
        {
            "name": ["Alice", "Alice", "Bob"],
            "email": ["a@x.com", "a@x.com", "b@x.com"],
            "note": ["first order", "second order", "only order"],
        }
    )

    full_row = find_duplicates(df)
    assert list(full_row.is_duplicate) == [False, False, False]

    subset_result = find_duplicates(df, subset=["name", "email"])
    assert list(subset_result.is_duplicate) == [True, True, False]
    assert subset_result.groups == [[0, 1]]
    assert subset_result.subset == ["name", "email"]


def test_whitespace_and_case_differences_still_count_as_duplicates():
    df = pd.DataFrame({"name": ["John Smith", " john smith", "Jane Doe"]})
    result = find_duplicates(df)

    assert list(result.is_duplicate) == [True, True, False]
    assert result.groups == [[0, 1]]

    # The normalization must be comparison-only: the original values are
    # untouched by find_duplicates.
    assert list(df["name"]) == ["John Smith", " john smith", "Jane Doe"]


def test_similar_but_not_duplicate_rows_are_not_flagged():
    # A typo makes these genuinely different strings after normalization —
    # this function must not guess that they're "probably" the same person.
    # That judgment call belongs to entity_matching.py, not here.
    df = pd.DataFrame({"name": ["John Smith", "John Smyth", "Jane Doe"]})
    result = find_duplicates(df)

    assert list(result.is_duplicate) == [False, False, False]
    assert result.groups == []
    assert result.duplicate_count == 0


def test_no_duplicates_returns_empty_groups():
    df = pd.DataFrame({"name": ["Alice", "Bob", "Carol"]})
    result = find_duplicates(df)

    assert not result.is_duplicate.any()
    assert result.groups == []
    assert result.group_id.isna().all()


def test_multiple_groups_are_tracked_separately():
    df = pd.DataFrame(
        {
            "name": ["Alice", "Bob", "Alice", "Carol", "Bob"],
        }
    )
    result = find_duplicates(df)

    assert list(result.is_duplicate) == [True, True, True, False, True]
    # Two distinct duplicate sets: Alice's rows and Bob's rows.
    assert sorted(result.groups) == [[0, 2], [1, 4]]
    # Rows in different groups must get different group ids.
    assert result.group_id[0] == result.group_id[2]
    assert result.group_id[1] == result.group_id[4]
    assert result.group_id[0] != result.group_id[1]


def test_duplicates_sharing_a_blank_value_are_grouped_not_dropped():
    # Rows 0 and 1 are duplicates of each other specifically BECAUSE they
    # both left "email" blank (NaN) — pandas' .duplicated() treats NaN as
    # equal, but .groupby() silently DROPS any group whose key contains NaN
    # unless dropna=False is passed. If that ever regresses, these rows
    # would still show up in is_duplicate but vanish from groups/group_id —
    # exactly the silent, hard-to-notice bug this test exists to catch.
    df = pd.DataFrame(
        {
            "name": ["Alice", "Alice", "Bob", "Bob"],
            "email": [None, None, "b@x.com", None],
        }
    )
    result = find_duplicates(df, subset=["name", "email"])

    # Row 3 (Bob, NaN) is NOT a duplicate of rows 0/1: the name differs.
    assert list(result.is_duplicate) == [True, True, False, False]

    # The pair sharing the blank email must actually appear as a group —
    # this is the part dropna=False is responsible for.
    assert result.groups == [[0, 1]]
    assert result.group_id[0] == result.group_id[1]
    assert pd.notna(result.group_id[0])
    assert pd.isna(result.group_id[2])
    assert pd.isna(result.group_id[3])

    # Original data untouched, including the missing values themselves.
    assert df["email"].isna().sum() == 3


def test_missing_subset_column_raises_clear_error():
    df = pd.DataFrame({"name": ["Alice"]})
    try:
        find_duplicates(df, subset=["email"])
        assert False, "expected a KeyError for a missing subset column"
    except KeyError as e:
        assert "email" in str(e)
