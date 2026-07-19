"""text.py — detect and fix inconsistent text (casing and whitespace).

WILL DO:
- Detect casing inconsistency within a column ("USA" / "usa" / "Usa") and
  stray whitespace (leading/trailing, doubled internal spaces).
- Propose normalization (e.g. trim + collapse spaces, and a chosen casing
  convention per column).
- Apply the normalization on approval.

DETERMINISTIC BY DESIGN:
- Trimming, collapsing whitespace, and case-folding are exact string ops.
- This is *within-value* cleanup only. Deciding that two *different* cleaned
  values ("Acme" vs "Acme Inc") are the same entity is fuzzy matching and
  belongs in entity_matching.py.
"""
