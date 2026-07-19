# CLAUDE.md — persistent project context

_Read this at the start of every session before doing anything else._

## Project

An AI-assisted data-cleaning tool in Python. A user uploads a messy CSV/Excel
file; the tool diagnoses problems, proposes fixes, lets the user approve them,
and outputs a clean file plus a plain-English report of what changed.

## Why it matters

Data analysts spend ~80% of their time cleaning data. This automates the worst
part of the job. Crucially, it is defensible against "just paste it into
ChatGPT" because it is:

- **Reproducible** — same rules produce the same result every run.
- **Auditable** — every change is logged.
- **Scalable** — Pandas handles huge files.
- **Human-approved** — nothing changes without confirmation.

## Core architectural principle — follow this always

**Deterministic code does all exact, rule-based work** (date standardization,
exact duplicate detection, missing-value counts, statistics). **AI is reserved
ONLY for genuine judgment calls** (ambiguous entity matches, "is this an error
or a real outlier"). Never use AI where code can do the job exactly and
reproducibly.

## Roadmap — build one layer at a time; verify each before moving on

1. **Cleaning engine in Pandas** — date standardization, exact duplicates,
   missing values, inconsistent text.
2. **Streamlit UI** — upload → diagnose → approve fixes → download clean file +
   report.
3. **Fuzzy entity matching** — "Acme Inc" = "ACME" = "Acme, Inc." using
   rapidfuzz, with AI only for ambiguous cases.
4. **Audit trail + polish + deploy** on Streamlit Community Cloud.

## How I (the user) work

- I'm **learning as I build**. Explain your reasoning; don't just produce code.
- Build and verify **ONE layer at a time**. Don't jump ahead or add
  unrequested features.
- I'm a **data analytics & AI master's student** — comfortable with SQL and
  Python, still growing. Use plain-English explanations with concrete examples.

## Current status

Project scaffolding complete: `src/data_cleaner/` package with one
docstring-only placeholder module per concern, `app.py` (Streamlit entry),
`explore.ipynb`, `tests/`, `data/samples/`, `requirements.txt`, `pyproject.toml`.
No cleaning logic written yet. Next up: Roadmap layer 1.
