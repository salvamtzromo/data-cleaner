"""entity_matching.py — fuzzy entity matching ("Acme Inc" == "ACME" == "Acme, Inc.").

WHAT IT DOES:
- Takes one text column and finds values that likely refer to the same
  real-world entity despite being written differently.
- Splits candidates into three tiers by similarity:
    * HIGH confidence  -> near-certain (trivial differences only). Suggested
                          strongly, but STILL never merged automatically.
    * AMBIGUOUS         -> similar enough to flag, not confident enough to
                          suggest. This is the ONLY tier where AI is used, and
                          only to *assess plausibility* of a pair code already
                          proposed. Its judgment is labeled as an AI-assisted
                          suggestion, never a fact.
    * NOT A MATCH       -> too dissimilar; never shown, to avoid noise.
- Returns grouped SUGGESTIONS. Nothing is ever merged automatically at any
  tier — merging is a separate, user-confirmed step, exactly like duplicates.

WHERE THE CODE/AI BOUNDARY IS (this is the whole point of the module):
- rapidfuzz + deterministic normalization do ALL the scoring and grouping.
  Same input -> same tiers, every run. Reproducible and auditable.
- The LLM is *injected* (see the `ai_assessor` argument) and is called ONLY
  for the handful of pairs that landed in the ambiguous band. It never sees
  the whole column, never decides the high or not-match tiers, and never
  merges anything. If no assessor is supplied, ambiguous pairs are still
  returned — just without an AI opinion — so the feature works fully offline.

THRESHOLDS (a judgment call, documented on purpose — see fuzzy_score and the
constants below for the reasoning and the calibration evidence behind them).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from itertools import combinations
from typing import Callable, Optional

import pandas as pd
import re

from rapidfuzz import fuzz

# --- Similarity thresholds -------------------------------------------------- #
# These were calibrated against labeled example pairs (see the project history
# / docstring of fuzzy_score). The key finding: string similarity CANNOT
# cleanly separate "same entity, worded differently" from "different entity
# that shares a word". Example, on our score:
#     "Acme Consulting" vs "Acme Corp"    -> 58   (plausibly the same)
#     "General Motors"  vs "General Electric" -> 67 (definitely different)
# The second scores HIGHER than the first. No threshold sorts those correctly.
# That overlap is exactly why the middle tier exists and why it is the tier we
# hand to AI/human judgment instead of auto-merging.
#
# HIGH_SCORE_THRESHOLD: the high/everything-else boundary IS clean — different
# entities top out around 67 in calibration, so 88 leaves a wide safety gap
# and only catches near-identical strings (typos, spacing, accents).
HIGH_SCORE_THRESHOLD = 88.0
# AMBIGUOUS_FLOOR: deliberately imprecise. Everything in [55, 88) is flagged
# for judgment. This band knowingly contains both true and false matches.
AMBIGUOUS_FLOOR = 55.0

# Generic corporate designators. Stripped for the HIGH-tier canonical key so
# that "Acme Inc", "ACME", and "Acme, Inc." collapse to the same key "acme".
# NOT stripped for fuzzy scoring, where a distinctive word like "Consulting"
# should still count against a match.
_GENERIC_SUFFIXES = frozenset(
    {
        "inc", "incorporated", "llc", "ltd", "limited", "corp", "corporation",
        "co", "company", "companies", "plc", "gmbh", "ag", "sa", "nv", "bv",
        "group", "holdings",
    }
)

# AI verdict labels — a small closed vocabulary so the UI/report can render
# them consistently and so it is unmistakable this is a suggestion, not fact.
AI_LIKELY_SAME = "likely_same"
AI_LIKELY_DIFFERENT = "likely_different"
AI_UNSURE = "unsure"


@dataclass
class AIAssessment:
    """An AI-assisted opinion on ONE ambiguous pair. A suggestion, not a fact.

    verdict : one of AI_LIKELY_SAME / AI_LIKELY_DIFFERENT / AI_UNSURE
    rationale : one short sentence explaining the guess
    source : always "ai" — used by the UI to label it clearly
    """

    verdict: str
    rationale: str
    source: str = "ai"


@dataclass
class EntityGroup:
    """A HIGH-confidence cluster of spellings believed to be one entity."""

    values: list  # original distinct spellings in this cluster
    canonical_suggestion: str  # deterministic suggested replacement value


@dataclass
class AmbiguousPair:
    """A candidate pair code flagged as similar-but-uncertain (the AI tier)."""

    value_a: str
    value_b: str
    score: float
    ai_assessment: Optional[AIAssessment] = None


@dataclass
class EntityMatchResult:
    """All suggestions for one column. Nothing here has been merged."""

    column: Optional[str]
    high_confidence_groups: list = field(default_factory=list)
    ambiguous_pairs: list = field(default_factory=list)


# --- Normalization & scoring ------------------------------------------------ #

def _light_norm(value: str) -> str:
    """Lowercase, strip punctuation to spaces, collapse whitespace.

    Used for fuzzy scoring: keeps every word (including descriptive ones like
    "Consulting") so distinctive words still influence the score.
    """
    s = str(value).lower().strip()
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def canonical_key(value: str) -> str:
    """Aggressive key for HIGH-tier grouping: light_norm minus generic suffixes.

    "Acme Inc", "ACME", "Acme, Inc.", "Acme Incorporated" all map to "acme".
    A distinctive word is NOT stripped, so "Acme Consulting" -> "acme
    consulting" stays distinct from "acme".
    """
    tokens = [t for t in _light_norm(value).split() if t not in _GENERIC_SUFFIXES]
    return " ".join(tokens)


def fuzzy_score(a: str, b: str) -> float:
    """Similarity in [0, 100] between two raw values.

    Metric = max(fuzz.ratio, fuzz.token_sort_ratio) over the light-normalized
    strings. Why this specific choice:
      - `ratio` (character-level) catches concatenation/spacing/typos:
        "Star Bucks" vs "Starbucks" -> 95, "Microsoft" vs "Microsft" -> 94.
      - `token_sort_ratio` catches word reordering: "John Smith" vs
        "Smith John" -> 100.
      - We deliberately do NOT use `token_set_ratio` or `WRatio`: both treat a
        short name as a perfect match of a longer one that contains it
        ("Acme" vs "Acme Consulting" -> 100), which would wrongly merge a bare
        name with a more specific one. Taking the max of the two
        order/character metrics keeps distinctive extra words meaningful.
    """
    na, nb = _light_norm(a), _light_norm(b)
    return max(fuzz.ratio(na, nb), fuzz.token_sort_ratio(na, nb))


# --- Union-find (for building HIGH clusters) -------------------------------- #

class _UnionFind:
    def __init__(self, items):
        self._parent = {item: item for item in items}

    def find(self, x):
        root = x
        while self._parent[root] != root:
            root = self._parent[root]
        # path compression
        while self._parent[x] != root:
            self._parent[x], x = root, self._parent[x]
        return root

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self._parent[ra] = rb

    def groups(self):
        clusters: dict = {}
        for item in self._parent:
            clusters.setdefault(self.find(item), []).append(item)
        return list(clusters.values())


# --- Main entry point ------------------------------------------------------- #

def find_entity_matches(
    values: pd.Series,
    ai_assessor: Optional[Callable[[str, str], AIAssessment]] = None,
) -> EntityMatchResult:
    """Find likely-same-entity groups in a text column. Never merges anything.

    Parameters
    ----------
    values : pd.Series
        The column of names/labels to scan.
    ai_assessor : callable (value_a, value_b) -> AIAssessment, optional
        Injected AI opinion function, called ONLY for ambiguous-tier pairs.
        When None (the default), ambiguous pairs are returned without an AI
        opinion and the feature still works fully offline. This injection is
        what keeps the AI dependency out of the deterministic core and out of
        the tests.

    Returns
    -------
    EntityMatchResult
        high_confidence_groups: clusters of spellings to (optionally) merge.
        ambiguous_pairs: uncertain pairs for AI/human judgment.
    """
    # Count spellings so we can suggest the most common one as canonical.
    counts = values.dropna().map(lambda v: str(v).strip())
    counts = counts[counts != ""].value_counts()
    distinct = list(counts.index)

    if len(distinct) < 2:
        return EntityMatchResult(column=values.name)

    # ---- HIGH tier: cluster by canonical key, then merge near-identical keys.
    uf = _UnionFind(distinct)
    by_key: dict = {}
    for value in distinct:
        by_key.setdefault(canonical_key(value), []).append(value)
    for same_key_values in by_key.values():
        first = same_key_values[0]
        for other in same_key_values[1:]:
            uf.union(first, other)

    # Typos that produce DIFFERENT keys but are still near-identical strings.
    for a, b in combinations(distinct, 2):
        if uf.find(a) != uf.find(b) and fuzzy_score(a, b) >= HIGH_SCORE_THRESHOLD:
            uf.union(a, b)

    clusters = uf.groups()
    high_groups: list = []
    representative: dict = {}  # cluster-root -> canonical suggestion
    for cluster in clusters:
        canonical = _pick_canonical(cluster, counts)
        representative[uf.find(cluster[0])] = canonical
        if len(cluster) >= 2:
            ordered = sorted(cluster, key=lambda v: (-counts[v], -len(v), v))
            high_groups.append(
                EntityGroup(values=ordered, canonical_suggestion=canonical)
            )

    # ---- AMBIGUOUS tier: between DISTINCT clusters (one rep each), in-band.
    reps = list(representative.values())
    ambiguous: list = []
    for a, b in combinations(reps, 2):
        score = fuzzy_score(a, b)
        if AMBIGUOUS_FLOOR <= score < HIGH_SCORE_THRESHOLD:
            assessment = ai_assessor(a, b) if ai_assessor is not None else None
            ambiguous.append(
                AmbiguousPair(
                    value_a=a, value_b=b, score=score, ai_assessment=assessment
                )
            )
    ambiguous.sort(key=lambda p: p.score, reverse=True)

    return EntityMatchResult(
        column=values.name,
        high_confidence_groups=high_groups,
        ambiguous_pairs=ambiguous,
    )


def _pick_canonical(cluster: list, counts: pd.Series) -> str:
    """Deterministically choose the suggested canonical spelling for a cluster.

    Rule: most frequent spelling wins; ties broken by longer string (more
    complete), then alphabetical. The user can always override this in the UI.
    """
    return sorted(cluster, key=lambda v: (-counts[v], -len(v), v))[0]


def apply_merges(values: pd.Series, mapping: dict) -> pd.Series:
    """Return a copy of the column with confirmed merges applied.

    mapping: {original_spelling -> chosen_canonical}. Values not in the
    mapping pass through unchanged. This is the ONLY function here that
    changes data, and it runs only on spellings the user explicitly confirmed.
    """
    if not mapping:
        return values.copy()

    # find_entity_matches compares names without the spaces around them, so its
    # spellings are trimmed. Look a cell up the same way, otherwise " ACME "
    # would be shown as part of a group but skipped by the merge.
    def merged(v):
        if not isinstance(v, str):
            return v
        return mapping.get(v, mapping.get(v.strip(), v))

    return values.map(merged)


# --- Optional reference AI assessor (lazily imported) ----------------------- #

_AI_SYSTEM_PROMPT = (
    "You judge whether two business/entity names refer to the SAME real-world "
    "organization. You are given two names that a deterministic string matcher "
    "already found similar but could not resolve. Reply with a single compact "
    "JSON object: {\"verdict\": one of \"likely_same\"|\"likely_different\"|"
    "\"unsure\", \"rationale\": one short sentence}. Judge conservatively: a "
    "shared generic word (Bank, Global, Delta) is NOT evidence they are the "
    "same; a shared distinctive brand token is."
)


def make_anthropic_assessor(
    model: str = "claude-sonnet-4-5", api_key: Optional[str] = None
) -> Callable[[str, str], AIAssessment]:
    """Build an ai_assessor backed by the Anthropic API.

    Imported lazily so this whole module — and the deterministic pipeline —
    works with no `anthropic` package and no API key installed. Only call this
    when you actually want AI opinions on the ambiguous tier, then pass the
    result as `find_entity_matches(..., ai_assessor=...)`.

    The returned callable takes two names and returns an AIAssessment. Any
    failure (network, parsing) degrades to an AI_UNSURE assessment rather than
    raising, so one bad call never breaks the pipeline.
    """
    import json
    import os

    from anthropic import Anthropic  # lazy: only needed if AI is actually used

    client = Anthropic(api_key=api_key or os.environ.get("ANTHROPIC_API_KEY"))

    def assess(a: str, b: str) -> AIAssessment:
        try:
            msg = client.messages.create(
                model=model,
                max_tokens=150,
                temperature=0,
                system=_AI_SYSTEM_PROMPT,
                messages=[{"role": "user", "content": f"Name A: {a}\nName B: {b}"}],
            )
            text = "".join(
                block.text for block in msg.content if block.type == "text"
            )
            data = json.loads(text)
            verdict = data.get("verdict", AI_UNSURE)
            if verdict not in (AI_LIKELY_SAME, AI_LIKELY_DIFFERENT, AI_UNSURE):
                verdict = AI_UNSURE
            return AIAssessment(
                verdict=verdict,
                rationale=str(data.get("rationale", "")).strip(),
            )
        except Exception as exc:  # never let an AI hiccup break cleaning
            return AIAssessment(
                verdict=AI_UNSURE,
                rationale=f"AI assessment unavailable ({type(exc).__name__}).",
            )

    return assess
