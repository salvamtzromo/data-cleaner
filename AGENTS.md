# AGENTS.md — persistent project context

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

## Project layout — IMPORTANT constraint

The `data_cleaner/` package lives at the **repo root**, directly next to
`app.py`. This is a deployment requirement, not a style choice:

- `streamlit run app.py` inserts app.py's own directory at the front of
  `sys.path` (`streamlit/web/bootstrap.py`), so a package next to `app.py` is
  importable with **no install step**, everywhere.
- **Streamlit Community Cloud installs only `requirements.txt`** — it never
  runs `pip install -e .`.

So: do **not** move `data_cleaner/` under `src/` or any subdirectory. It would
still work locally (editable install) and then fail on deploy with
`ModuleNotFoundError: No module named 'data_cleaner'`. Anything `app.py`
imports must be reachable from the repo root or listed in `requirements.txt`.

Also note `pyproject.toml` sets `dynamic = ["dependencies"]` reading from
`requirements.txt` — so a `-e .` line in `requirements.txt` is circular and
breaks the build. Don't add one.

## Current status

All four roadmap layers are built and tested (64 tests passing):

1. **Cleaning engine** — `dates.py`, `duplicates.py`, `missing.py`, plus
   `ingest.py` (header detection + junk-row removal, runs before everything).
2. **Streamlit UI** — `app.py`, sidebar step navigation with per-step status,
   a persistent decision store (`st.session_state.dec`) and a single
   `compute()` that rebuilds the whole pipeline from those decisions.
3. **Fuzzy entity matching** — `entity_matching.py`, deterministic rapidfuzz
   tiers with an injected AI assessor used *only* for the ambiguous tier.
4. **Audit trail** — `audit.py` records every decision; `report.py` renders the
   report purely from that log.

Remaining: deploy to Streamlit Community Cloud.
