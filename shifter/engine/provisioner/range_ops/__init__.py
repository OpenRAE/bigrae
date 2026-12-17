"""Range pause/resume operations.

This package pauses and resumes all provisioned assets in a range.
The entry point ``main.py`` uses the two operations that this module exports.

The private submodules have these responsibilities:

- ``_classify``: map the range instances to lifecycle-execution entries.
- ``_ngfw``: pause, resume, and report the status of the shared NGFW during
  range lifecycle transitions.
- ``_pause_resume``: run the range-wide pause and resume, run the per-instance
  operations in parallel, and report the instance status.
"""

from __future__ import annotations

from range_ops._pause_resume import run_range_pause, run_range_resume

__all__ = [
    "run_range_pause",
    "run_range_resume",
]
