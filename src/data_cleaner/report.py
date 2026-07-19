"""report.py — turn the audit trail into a plain-English report.

WILL DO:
- Read the structured audit trail (audit.py) and render a human-readable
  summary of everything that was changed and why.
- Group changes by concern (dates, duplicates, missing, text, entities) and
  give counts plus notable examples.
- Export the report (Markdown/HTML/text) to accompany the cleaned file.

DETERMINISTIC BY DESIGN:
- The report is generated from the recorded facts in the audit trail, not
  re-derived or embellished by an LLM. Same run in -> same report out.
"""
