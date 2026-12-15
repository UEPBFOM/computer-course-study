#!/usr/bin/env python3
"""CLI wrapper for course_study.translate_transcript (keeps scripts/ paths 100% compatible)."""
from pathlib import Path
import sys

_ROOT = str(Path(__file__).resolve().parents[1])
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from course_study.translate_transcript import *  # noqa: F401,F403
from course_study.translate_transcript import main

if __name__ == "__main__":
    raise SystemExit(main())
