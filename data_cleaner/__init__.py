"""data_cleaner — reusable, deterministic-first data-cleaning toolkit.

This package holds the *logic* of the tool, kept deliberately separate from
the Streamlit UI (see app.py) and from exploratory work (explore.ipynb).

Architectural rule for everything in this package:
    Deterministic code does all exact, rule-based work.
    AI is called ONLY for genuine judgment calls (ambiguous entity merges,
    "error vs. real outlier"). Nothing here should hand a task to an LLM
    that plain code could do reproducibly.

Each module owns one cleaning concern so it can be developed, tested, and
reasoned about in isolation.
"""
