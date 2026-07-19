"""audit.py — the audit trail: log every change made to the data.

WILL DO:
- Record each applied change as a structured entry: what module made it, which
  column/rows, the before and after values, why, and whether it came from a
  deterministic rule or an AI-assisted decision.
- Let the pipeline append entries as fixes are applied.
- Expose the full trail so report.py can render it and so a run is fully
  reproducible and reviewable.

WHY IT EXISTS:
- Auditability is the whole point of this tool over "paste it into a chatbot".
  Every module routes its mutations through here so nothing changes silently.
"""
