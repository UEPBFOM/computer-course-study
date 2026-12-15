"""Compatibility shim re-exporting course_study.course_engine for existing workspace checks."""
from pathlib import Path
import sys

_ROOT = str(Path(__file__).resolve().parents[1])
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from course_study.course_engine import *  # noqa: F401,F403
