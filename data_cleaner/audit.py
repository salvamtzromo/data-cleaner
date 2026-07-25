"""audit.py — the audit trail: a structured record of every decision.

WHAT IT DOES:
- Provides a small, generic log structure. Each entry captures WHAT happened
  (an action type + human summary), WHEN (a timestamp), and any structured
  DETAIL needed to reconstruct or report it later.
- The pipeline (app.py) records an entry at each meaningful decision point:
  header confirmed, missing values diagnosed, duplicate strategy applied, each
  date column standardized, entity merges confirmed, final result.
- report.py reads this log back and renders the plain-English report purely
  from it — the log is the single source of truth for what the report says.

WHY IT EXISTS:
- Auditability is the whole point of this tool over "paste it into a chatbot".
  Nothing important should happen without leaving a structured trace.

DESIGN NOTE — deliberately generic:
- This module knows nothing about dates, duplicates, or entities. It only
  stores (action, summary, details). The MEANING of each action lives in the
  shared constants below and in report.py's rendering. Keeping the logger dumb
  makes it reusable and keeps the log/report contract in exactly one place.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Iterator, Optional

# Action type constants. Shared by app.py (which records) and report.py (which
# renders) so the two sides can never disagree on a bare string literal.
ACTION_SOURCE = "source"        # the uploaded file was loaded
ACTION_HEADER = "header"        # header row confirmed + junk stripped (ingest)
ACTION_MISSING = "missing"      # missing values diagnosed (read-only finding)
ACTION_DUPLICATES = "duplicates"  # duplicate strategy chosen/applied
ACTION_DATE = "date"            # one date column standardized (one per column)
ACTION_ENTITY = "entity"        # entity matching run on a column
ACTION_RESULT = "result"        # the final cleaned shape


@dataclass
class AuditEntry:
    """One recorded decision.

    action : str
        One of the ACTION_* constants — what kind of thing happened.
    summary : str
        A human-readable one-line description (shown in the Activity Log).
    details : dict
        Structured data the report needs to render this action's section.
    timestamp : datetime
        When the entry was recorded.
    """

    action: str
    summary: str
    details: dict = field(default_factory=dict)
    timestamp: datetime = field(default_factory=datetime.now)


class AuditLog:
    """An ordered collection of AuditEntry records for one cleaning session."""

    def __init__(self) -> None:
        self._entries: list[AuditEntry] = []

    def record(self, action: str, summary: str, **details) -> AuditEntry:
        """Append an entry and return it. Detail fields are passed as kwargs."""
        entry = AuditEntry(action=action, summary=summary, details=details)
        self._entries.append(entry)
        return entry

    @property
    def entries(self) -> list:
        """All entries in the order they were recorded (a copy)."""
        return list(self._entries)

    def for_action(self, action: str) -> list:
        """Every entry of a given action type, in record order."""
        return [e for e in self._entries if e.action == action]

    def first(self, action: str) -> Optional[AuditEntry]:
        """The first entry of a given action type, or None if there is none."""
        matches = self.for_action(action)
        return matches[0] if matches else None

    def __len__(self) -> int:
        return len(self._entries)

    def __iter__(self) -> Iterator:
        return iter(self._entries)
