# 🧹 Data Cleaner

**An AI-assisted web app that automatically diagnoses and cleans messy CSV/Excel files** — inconsistent dates, duplicate rows, missing values, and inconsistent entity names (e.g. "Acme Inc" vs "ACME") — with a human confirming every real decision.

🔗 **[Try it live →](https://salvador-data-cleaner.streamlit.app)**  ·  🧪 84 passing tests  ·  🐍 Python · Pandas · Streamlit

![Data Cleaner demo](docs/demo.gif)

## Why this exists

Data analysts spend an estimated 80% of their time cleaning data before they can analyze it. This tool automates that: upload a file, it diagnoses every problem, proposes fixes, you approve them, and it outputs a clean file plus a plain-English report of every change.

**Why not just paste a file into ChatGPT?** A chatbot cleaning a file is a one-off — ask it twice, you may get two different answers, and it can't handle a large file or prove what it changed. This tool is **reproducible** (same rules every run), **auditable** (a log proving every decision), and **scalable** — the structural difference that makes it trustworthy for real use, not a demo trick.

## Key features

- 📋 **Smart header detection** — finds the real data even under junk title rows and stray totals
- 📅 **Date standardization** — resolves day-first/month-first ambiguity by inferring order from the whole column; never silently guesses
- 🔁 **Duplicate detection** — flags exact and near-duplicate rows (ignoring casing/whitespace) without ever auto-deleting
- ❓ **Missing-value detection** — reports blanks, whitespace, and placeholder text like "N/A"
- 🔗 **Fuzzy entity matching** — suggests which columns to check and recognizes "Acme Inc" / "ACME" / "Acme, Inc." as the same entity using a 3-tier confidence system, reserving AI judgment only for genuinely ambiguous matches
- 🧾 **Full audit trail** — every decision is logged; the exported report is generated directly from that log
- 🟩 **Before/after view** — a row count that adds up (rows in, rows removed, rows out), changed cells in green, and a list of every change with its row number in the original file
- 📑 **Excel workbooks with several tabs** — pick which sheet to clean instead of only the first one
- ▶️ **One-click sample data** — try every step on a deliberately messy sales report, no file needed

## Core principle

Deterministic code does all exact, rule-based work (format standardization, exact duplicate detection, missing-value counts). **AI is reserved only for genuine judgment calls** (ambiguous entity matches). This is what makes the tool reproducible and auditable instead of a black box.

## Tech stack

`Python` `Pandas` `Streamlit` `rapidfuzz` `pytest` `Anthropic API (optional, off by default)`

## Architecture

| File | What it does |
|---|---|
| `app.py` | Streamlit UI: one step at a time in the sidebar, a store that remembers every decision, and a single `compute()` that rebuilds the cleaned file, log and report from those decisions |
| `data_cleaner/ingest.py` | Reads CSV or Excel (any sheet), finds the real header row and removes title, blank and total rows |
| `data_cleaner/missing.py` | Finds blanks, whitespace-only cells and placeholders like "N/A" |
| `data_cleaner/duplicates.py` | Finds exact and near-duplicate rows |
| `data_cleaner/dates.py` | Standardizes dates to YYYY-MM-DD and flags day/month order it can't be sure of |
| `data_cleaner/entity_matching.py` | Groups spellings of the same name with rapidfuzz; AI only weighs in on the ambiguous middle tier |
| `data_cleaner/compare.py` | Compares the data before and after cleaning, cell by cell, for the before/after view |
| `data_cleaner/ui.py` | The app's own HTML and colors: red is removed, green is written by the cleaning |
| `data_cleaner/audit.py`, `report.py` | The activity log, and the plain-English report generated from it |
| `tests/` | 84 pytest tests, including runs of the full app with Streamlit's AppTest |

