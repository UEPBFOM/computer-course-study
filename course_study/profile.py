"""Single source of truth for loading and merging course-profiles across the entire pipeline.

Profile layers, later wins:
1. <skill>/profiles/_defaults/profile.json
2. <workspace>/course-profiles/_defaults/profile.json
3. <workspace>/course-profiles/<course>/profile.json
4. <workspace>/course-profiles/<course>/profile.local.json (untracked local overrides)
"""

from __future__ import annotations

import copy
import os
from pathlib import Path
from typing import Any

from .common import read_json

SKILL_ROOT = Path(__file__).resolve().parent.parent
SKILL_SCRIPTS = SKILL_ROOT / "scripts"
_REPO_PROFILES = SKILL_ROOT / "profiles"
_BUNDLED_PROFILES = Path(__file__).resolve().parent / "_profiles"
SKILL_PROFILES = _REPO_PROFILES if _REPO_PROFILES.is_dir() else _BUNDLED_PROFILES


def find_profiles(start: Path | None = None) -> Path:
    """$COURSE_PROFILES, else the nearest course-profiles/ at or above the current directory."""
    if os.environ.get("COURSE_PROFILES"):
        return Path(os.environ["COURSE_PROFILES"]).resolve()
    origin = (start or Path.cwd()).resolve()
    for folder in [origin, *origin.parents]:
        if (folder / "course-profiles").is_dir():
            return folder / "course-profiles"
    raise SystemExit("No course-profiles/ found; run from the study workspace or set COURSE_PROFILES.")


def merge(base: dict[str, Any], extra: dict[str, Any]) -> dict[str, Any]:
    """Deep-merge two profile dicts without mutating either input."""
    result = copy.deepcopy(base)
    for key, value in extra.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = merge(result[key], value)
        else:
            result[key] = value
    return result


def load_profile(
    course: str,
    vault: str | Path | None = None,
    workspace: str | Path | None = None,
    profiles: str | Path | None = None,
) -> dict[str, Any]:
    """Load and merge all profile layers for a course."""
    profiles_dir = Path(profiles).resolve() if profiles else find_profiles()
    folder = profiles_dir / course
    if not (folder / "profile.json").exists():
        raise SystemExit(
            f'No profile at {folder / "profile.json"}; copy {SKILL_PROFILES / "_new-course"} first.'
        )
    profile = read_json(SKILL_PROFILES / "_defaults" / "profile.json")
    for path in (
        profiles_dir / "_defaults" / "profile.json",
        folder / "profile.json",
        folder / "profile.local.json",
    ):
        if path.exists():
            profile = merge(profile, read_json(path))
    paths = profile["paths"]
    if vault:
        paths["vault"] = str(vault)
    if workspace:
        paths["workspace"] = str(workspace)
    profile["folder"] = folder
    profile["workspace"] = (profiles_dir.parent / paths["workspace"]).resolve()
    profile["vault"] = Path(paths["vault"]) if paths.get("vault") else None
    profile["skill_scripts"] = Path(paths.get("skill_scripts") or SKILL_SCRIPTS)
    return profile


def batch_for(profile: dict[str, Any], num: str) -> str:
    """Return the batch name containing lecture number `num`."""
    for name, batch in profile["batches"].items():
        if num in batch["lectures"]:
            return name
    raise SystemExit(f'Lecture {num} is in no batch of course-profiles/{profile["id"]}/profile.json')
