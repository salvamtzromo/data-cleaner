"""profiler.py — diagnose a DataFrame (the "what's wrong with this file" step).

WILL DO:
- Produce a purely deterministic diagnosis of the loaded data by orchestrating
  the detector functions from the other modules: missing-value counts, exact
  duplicate counts, inconsistent-date columns, inconsistent-text columns,
  candidate entity-match groups.
- Optionally wrap ydata-profiling for a rich statistical overview.
- Return a structured "diagnosis" object that the UI turns into proposed fixes
  the user can approve.

WHY IT EXISTS:
- Detection (finding problems) is separated from correction (applying fixes).
  This module is the read-only "diagnose" half; nothing here mutates data.
"""
