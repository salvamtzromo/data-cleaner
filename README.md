# data-cleaner

A tool for cleaning messy CSV/Excel files. Upload a file, the tool diagnoses
problems, proposes fixes, you approve them, and it outputs a clean file plus a
plain-English report of every change.

## Core principle

**Deterministic code does all exact, rule-based work** (format standardization,
exact duplicate detection, missing-value counts, statistics). **AI is reserved
only for genuine judgment calls** (ambiguous entity matches, error-vs-outlier).
The value of the tool is that it is reproducible, auditable, and scalable —
unlike pasting a file into a chatbot.

## Layout

```
data-cleaner/
├── app.py                    # Streamlit UI (thin) — entry point for deploy
├── explore.ipynb             # prototyping scratchpad for messy data
├── requirements.txt          # dependencies
├── pyproject.toml            # makes src/data_cleaner installable (pip install -e .)
├── data/
│   └── samples/              # sample messy files (real user data is gitignored)
├── src/
│   └── data_cleaner/         # all reusable logic, one module per concern
│       ├── loader.py             # read CSV/Excel -> DataFrame
│       ├── profiler.py           # deterministic diagnosis of a DataFrame
│       ├── dates.py              # standardize inconsistent date formats
│       ├── duplicates.py         # exact duplicate rows
│       ├── missing.py            # detect/report missing values
│       ├── text.py               # casing & whitespace normalization
│       ├── entity_matching.py    # fuzzy match (rapidfuzz) + AI for ambiguous only
│       ├── audit.py              # log every change (the audit trail)
│       ├── report.py             # audit trail -> plain-English report
│       └── pipeline.py           # orchestrates the whole flow
└── tests/                    # one test file per concern (deterministic = testable)
```

## Setup

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
pip install -e .          # makes `import data_cleaner` work everywhere
```

## Run

```bash
streamlit run app.py      # the app
jupyter lab               # exploration
pytest                    # tests
```
