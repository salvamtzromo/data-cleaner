"""pipeline.py — orchestrate the end-to-end flow.

WILL DO:
- Tie the pieces together in order:
    load (loader) -> diagnose (profiler) -> propose fixes ->
    [user approves] -> apply fixes (dates/duplicates/missing/text/entities)
    -> log to audit -> write clean file + report.
- Hold the run state (the working DataFrame, the diagnosis, the set of
  approved fixes, the audit trail) so the UI stays a thin layer on top.

WHY IT EXISTS:
- Keeps orchestration out of both the UI and the individual cleaning modules.
  The Streamlit app calls into this; so could a future CLI or batch job.
"""
