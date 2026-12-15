"""Shared pure utilities used across acquisition, translation, pipeline, and Vault builders."""

from __future__ import annotations

import json
import shutil
import urllib.request
from pathlib import Path
from typing import Any


def clock_time(seconds: float) -> str:
    """Format seconds as HH:MM:SS using floor truncation (matches video player timestamps)."""
    whole = max(0, int(seconds))
    hours, rest = divmod(whole, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


def stamp(seconds: float) -> str:
    """Format seconds as HH:MM:SS using rounding (used in human-facing chapter/frame headings)."""
    whole = max(0, int(round(seconds)))
    hours, rest = divmod(whole, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


def segment_minor(segment: str) -> str:
    """'02.3' -> '3'; a lecture published as a single video ('02') counts as clip 1."""
    return segment.split(".", 1)[1] if "." in segment else "1"


def subtitle_prefix(lecture: str, segment: str) -> str:
    """Build the subtitle filename prefix for a lecture and segment label."""
    return f"{lecture}-{segment_minor(segment)}"


def timestamp_url(url: str, seconds: float) -> str:
    """Append a t=<seconds>s query parameter without breaking URLs that lack '?'."""
    separator = "&" if "?" in url else "?"
    return f"{url}{separator}t={int(seconds)}s"


def timestamp_link(seconds: float, source_url: str | None) -> str:
    """Render a Markdown [HH:MM:SS](url) timestamp link, or plain [HH:MM:SS] without a URL."""
    label = clock_time(seconds)
    if not source_url:
        return f"[{label}]"
    return f"[{label}]({timestamp_url(source_url, seconds)})"


def read_json(path: Path | str) -> Any:
    """Read a UTF-8 (with optional BOM) JSON file."""
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def write_json(path: Path | str, value: Any, *, atomic: bool = False) -> None:
    """Write formatted UTF-8 JSON, creating parent directories and optionally replacing atomically."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(value, ensure_ascii=False, indent=2) + "\n"
    if atomic:
        temporary = target.with_suffix(target.suffix + ".tmp")
        temporary.write_text(payload, encoding="utf-8")
        temporary.replace(target)
    else:
        target.write_text(payload, encoding="utf-8")


def copy_if_changed(source: Path, destination: Path) -> None:
    """Copy a file only when the destination is missing or differs in content."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists() and source.stat().st_size == destination.stat().st_size:
        if source.read_bytes() == destination.read_bytes():
            return
    shutil.copy2(source, destination)


def upsert_managed_block(existing: str, name: str, block: str) -> str:
    """Insert or replace a single <!-- name:start --> ... <!-- name:end --> block, preserving hand edits."""
    start, end = f"<!-- {name}:start -->", f"<!-- {name}:end -->"
    new = f"{start}\n{block.rstrip()}\n{end}"
    if start in existing and end in existing:
        return existing.split(start, 1)[0] + new + existing.split(end, 1)[1]
    return existing.rstrip() + "\n\n" + new + "\n"


def build_url_opener(proxy: str | None = None) -> urllib.request.OpenerDirector:
    """Return a urllib opener that applies an explicit proxy without mutating os.environ."""
    handlers: list[urllib.request.BaseHandler] = []
    if proxy:
        handlers.append(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
    return urllib.request.build_opener(*handlers)
