"""profiler.py — diagnose a DataFrame (the "what's wrong with this file" step).

WILL DO:
- Produce a purely deterministic diagnosis of the loaded data by orchestrating
  the detector functions from the other modules: missing-value counts, exact
  duplicate counts, inconsistent-date columns, inconsistent-text columns,
  candidate entity-match groups.
- Return a structured "diagnosis" object that the UI turns into proposed fixes
  the user can approve.

NOTE: an earlier draft of this module planned to wrap ydata-profiling for a
rich statistical overview. That dependency was removed (2026) — it was never
actually used anywhere in the codebase, and it doesn't yet support the
project's Python version. If a profiling library is added later, re-evaluate
compatibility first rather than re-adding it speculatively.

WHY IT EXISTS:
- Detection (finding problems) is separated from correction (applying fixes).
  This module is the read-only "diagnose" half; nothing here mutates data.
"""
