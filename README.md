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
├── pyproject.toml            # packaging + local editable install (optional)
├── data/
│   └── samples/              # sample messy files (real user data is gitignored)
├── data_cleaner/             # all reusable logic, one module per concern.
│   │                         #   Lives NEXT TO app.py on purpose — see below.
│   ├── loader.py             # read CSV/Excel -> DataFrame
│   ├── profiler.py           # deterministic diagnosis of a DataFrame
│   ├── dates.py              # standardize inconsistent date formats
│   ├── duplicates.py         # exact duplicate rows
│   ├── missing.py            # detect/report missing values
│   ├── ingest.py             # header detection + junk-row removal
│   ├── text.py               # casing & whitespace normalization
│   ├── entity_matching.py    # fuzzy match (rapidfuzz) + AI for ambiguous only
│   ├── audit.py              # log every change (the audit trail)
│   ├── report.py             # audit trail -> plain-English report
│   └── pipeline.py           # orchestrates the whole flow
└── tests/                    # one test file per concern (deterministic = testable)
```

### Why `data_cleaner/` sits at the repo root

`streamlit run app.py` inserts **app.py's own directory** at the front of
`sys.path` (see `streamlit/web/bootstrap.py`). So any package sitting next to
`app.py` is importable with **no install step at all**, in every environment.

That matters because **Streamlit Community Cloud installs only
`requirements.txt`** — it never runs `pip install -e .`. If this package were
moved under `src/` (or any subdirectory), it would still import fine locally
thanks to the editable install, then fail on deploy with
`ModuleNotFoundError: No module named 'data_cleaner'`.

**Rule of thumb:** anything `app.py` imports must be reachable from the repo
root, or be a real dependency listed in `requirements.txt`.

## Setup

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
pip install -e .          # OPTIONAL: only so pytest/notebooks resolve imports
                          # from any cwd. The app itself does not need it.
```

## Run

```bash
streamlit run app.py      # the app
jupyter lab               # exploration
pytest                    # tests
```
