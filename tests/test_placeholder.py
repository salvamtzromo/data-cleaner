"""Placeholder test module.

Each cleaning concern in src/data_cleaner should get its own test file
(test_dates.py, test_duplicates.py, test_missing.py, test_text.py,
test_entity_matching.py, ...). Because the core logic is deterministic, most
of it is straightforwardly unit-testable: feed a known-messy input, assert the
exact cleaned output. That testability is a direct payoff of keeping AI out of
the rule-based work.

Run tests with:
    pytest
"""


def test_scaffolding_is_importable():
    """Sanity check that the package imports before any real logic exists."""
    import data_cleaner  # noqa: F401
