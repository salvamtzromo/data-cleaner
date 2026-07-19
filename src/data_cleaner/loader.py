"""loader.py — read messy input files into a pandas DataFrame.

WILL DO:
- Accept a CSV or Excel (.xlsx) file (path or uploaded file object).
- Sniff/select the delimiter and encoding for CSVs; pick the sheet for Excel.
- Return a raw DataFrame plus lightweight metadata (source type, shape,
  original column names) for the report and audit trail.
- Deliberately do NO cleaning — this module only loads. Keeping load and
  clean separate means every downstream step starts from a known raw state.

WILL NOT:
- Touch values, types, or formatting. That is the job of the concern-specific
  modules (dates, missing, text, ...).
"""
