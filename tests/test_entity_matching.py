"""Tests for src/data_cleaner/entity_matching.py — fuzzy entity matching.

Covers the three tiers (high / ambiguous / not-a-match), the guarantee that
nothing is merged automatically, and — importantly — that the injected AI
assessor is called ONLY for the ambiguous tier and its output is clearly
labeled. A stub assessor is used, so these tests never touch the network.
"""

import pandas as pd

from data_cleaner.entity_matching import (
    AIAssessment,
    AI_LIKELY_DIFFERENT,
    apply_merges,
    find_entity_matches,
)


def test_trivial_variants_are_high_confidence():
    # Punctuation / casing / corporate-suffix differences only -> one cluster.
    col = pd.Series(
        ["Acme Inc", "Acme Inc", "ACME", "Acme, Inc.", "Globex", "Globex"],
        name="vendor",
    )
    result = find_entity_matches(col)

    assert len(result.high_confidence_groups) == 1
    group = result.high_confidence_groups[0]
    assert set(group.values) == {"Acme Inc", "ACME", "Acme, Inc."}
    # Most frequent spelling ("Acme Inc", appears twice) is suggested canonical.
    assert group.canonical_suggestion == "Acme Inc"
    # These are near-certain, so no AI opinion is attached anywhere.
    assert result.ambiguous_pairs == []


def test_typo_across_keys_is_high_confidence():
    # Different canonical keys, but a 1-char typo -> score ~94 >= 88 -> merged.
    col = pd.Series(["Microsoft", "Microsoft", "Microsft"], name="vendor")
    result = find_entity_matches(col)

    assert len(result.high_confidence_groups) == 1
    assert set(result.high_confidence_groups[0].values) == {"Microsoft", "Microsft"}
    assert result.high_confidence_groups[0].canonical_suggestion == "Microsoft"


def test_different_entities_sharing_a_word_are_not_flagged():
    # Share the word "First" but score 51 < 55 floor -> ignored entirely.
    col = pd.Series(
        ["First National Bank", "First Baptist Church", "Zenith"], name="org"
    )
    result = find_entity_matches(col)

    assert result.high_confidence_groups == []
    assert result.ambiguous_pairs == []  # never shown, to avoid noise


def test_similar_but_uncertain_lands_in_ambiguous_tier():
    # "Acme Consulting" vs "Acme Corp" -> score 58, in [55, 88) -> ambiguous,
    # NOT high (they may be genuinely different entities).
    col = pd.Series(["Acme Consulting", "Acme Corp", "Zenith"], name="vendor")
    result = find_entity_matches(col)

    assert result.high_confidence_groups == []
    assert len(result.ambiguous_pairs) == 1
    pair = result.ambiguous_pairs[0]
    assert {pair.value_a, pair.value_b} == {"Acme Consulting", "Acme Corp"}
    assert 55 <= pair.score < 88
    # No assessor supplied -> works offline, just no AI opinion.
    assert pair.ai_assessment is None


def test_ai_assessor_is_used_only_for_the_ambiguous_tier_and_is_labeled():
    calls = []

    def stub_assessor(a, b):
        calls.append((a, b))
        return AIAssessment(
            verdict=AI_LIKELY_DIFFERENT,
            rationale="'Consulting' and 'Corp' suggest different lines of business.",
        )

    col = pd.Series(
        # A high-confidence cluster (Acme Inc variants) AND an ambiguous pair.
        ["Acme Inc", "ACME", "Acme Consulting", "Acme Corp"], name="vendor"
    )
    result = find_entity_matches(col, ai_assessor=stub_assessor)

    # The AI was consulted exactly once, for the ambiguous pair only — never
    # for the high-confidence cluster members.
    assert len(calls) == 1
    assert {calls[0][0], calls[0][1]} == {"Acme Consulting", "Acme Corp"}

    # Its opinion is attached to the ambiguous pair and clearly labeled AI.
    pair = result.ambiguous_pairs[0]
    assert pair.ai_assessment is not None
    assert pair.ai_assessment.verdict == AI_LIKELY_DIFFERENT
    assert pair.ai_assessment.source == "ai"

    # The high-confidence group carries no AI opinion — code decided it alone.
    assert len(result.high_confidence_groups) == 1


def test_nothing_is_merged_automatically_and_source_is_untouched():
    original = pd.Series(["Acme Inc", "ACME", "Acme, Inc."], name="vendor")
    snapshot = list(original)

    result = find_entity_matches(original)

    # A suggestion exists...
    assert len(result.high_confidence_groups) == 1
    # ...but the input column is completely unchanged: nothing was merged.
    assert list(original) == snapshot


def test_apply_merges_only_changes_confirmed_spellings():
    col = pd.Series(["Acme Inc", "ACME", "Acme, Inc.", "Globex"], name="vendor")
    mapping = {"ACME": "Acme Inc", "Acme, Inc.": "Acme Inc"}

    merged = apply_merges(col, mapping)

    assert list(merged) == ["Acme Inc", "Acme Inc", "Acme Inc", "Globex"]
    # Original untouched.
    assert list(col) == ["Acme Inc", "ACME", "Acme, Inc.", "Globex"]


def test_apply_merges_includes_cells_with_spaces_around_the_name():
    # These cells were listed in the group but skipped when merging.
    col = pd.Series(["Acme Inc", " ACME ", " Globex "], name="vendor")
    merged = apply_merges(col, {"ACME": "Acme Inc", "Acme Inc": "Acme Inc"})
    assert list(merged) == ["Acme Inc", "Acme Inc", " Globex "]  # Globex wasn't confirmed


def test_empty_result_when_fewer_than_two_distinct_values():
    col = pd.Series(["OnlyOne", "OnlyOne"], name="vendor")
    result = find_entity_matches(col)
    assert result.high_confidence_groups == []
    assert result.ambiguous_pairs == []
