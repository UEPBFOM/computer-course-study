#!/usr/bin/env python3
"""Prepare and analyze a multi-video computer-course lecture as one study package."""

from __future__ import annotations

import argparse
import concurrent.futures
import dataclasses
import datetime as dt
import hashlib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Iterable

from . import build_obsidian_vault as VAULT
from . import ingest_video as INGEST
from . import translate_transcript as TRANSLATE
from .common import build_url_opener, copy_if_changed as copy_file, read_json, subtitle_prefix, text_sha256
from .profile import load_profile


SCHEMA_VERSION = 1
PIPELINE_VERSION = "2026-09-02.1"
CHUNK_PROMPT_VERSION = "teaching-sequence-v1"
SYNTHESIS_PROMPT_VERSION = "lecture-replacement-v2"
SEGMENT_LABEL_RE = re.compile(r"^\d{1,3}(?:\.\d{1,3})?$")
TITLE_SEGMENT_RE = re.compile(r"\b(?:Lecture|Lec)\s*(\d{1,3}(?:\.\d{1,3})?)\b", re.I)
JSON_FENCE_RE = re.compile(r"```(?:json)?\s*([\s\S]*?)```", re.I)

TRANSLATION_MODES = ("auto", "translate", "none")
STUDY_MODES = ("course", "video")
DOMAIN_PROFILES: dict[str, dict[str, str]] = {
    "cs": {
        "chunk_role": "a rigorous computer-science course analyst",
        "meta_role": "rigorous Chinese computer-science course study metadata",
        "article_role": "rigorous Chinese computer-science lecture-replacement articles",
        "subject": "computer-course",
        "article_style": "coherent engineering article",
        "perspective": (
            "Explain mechanisms from a computer-systems perspective, use appropriate abstraction and small examples, "
            "and retain important original-language terms."
        ),
    },
    "stem": {
        "chunk_role": "a rigorous STEM and mathematics learning analyst",
        "meta_role": "rigorous Chinese STEM and mathematics study metadata",
        "article_role": "rigorous Chinese STEM and mathematics lecture-replacement articles",
        "subject": "STEM learning-video",
        "article_style": "coherent technical and mathematical explanation",
        "perspective": (
            "Explain ideas from intuition to formal definitions, equations, derivations, boundary conditions, "
            "and counterexamples, retaining standard symbols and original terms."
        ),
    },
    "humanities": {
        "chunk_role": "a rigorous humanities, social-science, and business learning analyst",
        "meta_role": "rigorous Chinese humanities and social-science study metadata",
        "article_role": "rigorous Chinese humanities, social-science, and business lecture-replacement articles",
        "subject": "humanities or social-science learning-video",
        "article_style": "coherent analytical essay",
        "perspective": (
            "Reconstruct the historical or practical problem, core thesis, concrete cases or empirical evidence, "
            "competing viewpoints, and scope limitations."
        ),
    },
    "general": {
        "chunk_role": "a rigorous learning-video analyst",
        "meta_role": "rigorous Chinese learning-video study metadata",
        "article_role": "rigorous Chinese learning-video replacement articles",
        "subject": "learning-video",
        "article_style": "coherent, self-contained learning article",
        "perspective": (
            "Explain concepts clearly from motivating question to concrete examples, underlying principles, "
            "trade-offs, and practical boundaries, retaining key original terms when helpful."
        ),
    },
}


def domain_profile(domain: str | None) -> dict[str, str]:
    key = (domain or "cs").strip().lower()
    if key not in DOMAIN_PROFILES:
        raise ValueError(f"Unsupported domain: {domain!r}; expected one of {', '.join(DOMAIN_PROFILES)}")
    return DOMAIN_PROFILES[key]


def derive_video_slug(source: str) -> str:
    """Derive a collision-resistant, filesystem-safe slug from a video URL or file path."""
    if re.match(r"^https?://", source, re.I):
        parsed = urllib.parse.urlparse(source)
        query = urllib.parse.parse_qs(parsed.query)
        candidate = (query.get("v") or [""])[0] or Path(parsed.path.rstrip("/")).stem or parsed.netloc
        stem = INGEST.safe_component(candidate.lower(), limit=32)
        digest = hashlib.sha256(source.encode("utf-8")).hexdigest()[:8]
        return f"video-{stem}-{digest}"
    stem = INGEST.safe_component(Path(source).stem.lower(), limit=40)
    digest = hashlib.sha256(str(Path(source)).encode("utf-8")).hexdigest()[:6]
    return f"video-{stem}-{digest}"


def normalize_lecture_id(lecture: str, study_mode: str = "course", video_source: str | None = None, lecture_explicit: bool = False) -> str:
    if study_mode == "video":
        if video_source and not lecture_explicit:
            return derive_video_slug(video_source)
        cleaned = INGEST.safe_component(lecture.strip().lower(), limit=64)
        return cleaned or "video-01"
    normalized = lecture.strip().lower()
    if normalized.startswith("lec"):
        return INGEST.safe_component(normalized, limit=64)
    return f"lec{normalize_segment_label(normalized).split('.', 1)[0]}"


def log(message: str) -> None:
    print(f"[course-pipeline] {message}", file=sys.stderr, flush=True)


def utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat()


@dataclasses.dataclass(frozen=True)
class SegmentSpec:
    label: str
    source: str
    package: Path | None = None


def normalize_segment_label(value: str) -> str:
    label = value.strip().lower().removeprefix("lecture").removeprefix("lec").strip(" -_")
    if not SEGMENT_LABEL_RE.fullmatch(label):
        raise ValueError(f"Invalid segment label: {value!r}; expected a value such as 02.1")
    major, *minor = label.split(".")
    normalized = f"{int(major):02d}"
    return f"{normalized}.{int(minor[0])}" if minor else normalized


def parse_assignment(value: str) -> tuple[str, str]:
    if "=" not in value:
        raise ValueError(f"Expected LABEL=VALUE, got {value!r}")
    label, target = value.split("=", 1)
    target = target.strip()
    if not target:
        raise ValueError(f"Missing value in {value!r}")
    return normalize_segment_label(label), target


def parse_segment_specs(values: Iterable[str]) -> list[SegmentSpec]:
    specs: list[SegmentSpec] = []
    seen: set[str] = set()
    for raw in values:
        label, source = parse_assignment(raw)
        if label in seen:
            raise ValueError(f"Duplicate segment label: {label}")
        seen.add(label)
        specs.append(SegmentSpec(label=label, source=source))
    return sorted(specs, key=lambda item: tuple(int(part) for part in item.label.split(".")))


def parse_package_specs(values: Iterable[str]) -> dict[str, Path]:
    result: dict[str, Path] = {}
    for raw in values:
        label, package = parse_assignment(raw)
        if label in result:
            raise ValueError(f"Duplicate package label: {label}")
        result[label] = Path(package).expanduser().resolve()
    return result


def segment_label_from_title(title: str, pattern: re.Pattern[str] | None = None) -> str | None:
    match = (pattern or TITLE_SEGMENT_RE).search(title)
    if not match:
        return None
    raw = match.group(1) if match.lastindex else match.group(0)
    return normalize_segment_label(raw)


def discover_playlist_segments(
    playlist_url: str,
    lecture: str,
    proxy: str | None = None,
    cookies_from_browser: str | None = None,
    title_pattern: str | None = None,
) -> list[SegmentSpec]:
    try:
        import yt_dlp
    except ImportError as exc:
        raise RuntimeError("yt-dlp is missing; run scripts/setup.ps1") from exc
    compiled_pattern = re.compile(title_pattern, re.I) if title_pattern else TITLE_SEGMENT_RE
    major = normalize_segment_label(lecture).split(".", 1)[0]
    options: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "extract_flat": True,
        "skip_download": True,
    }
    if proxy:
        options["proxy"] = proxy
    if cookies_from_browser:
        options["cookiesfrombrowser"] = (cookies_from_browser, None, None, None)
    with yt_dlp.YoutubeDL(options) as ydl:
        info = ydl.extract_info(playlist_url, download=False)
    entries = info.get("entries", []) if isinstance(info, dict) else []
    discovered: list[SegmentSpec] = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        label = segment_label_from_title(str(entry.get("title") or ""), compiled_pattern)
        if not label or label.split(".", 1)[0] != major:
            continue
        source = entry.get("webpage_url") or entry.get("url")
        video_id = entry.get("id")
        if source and not str(source).startswith(("http://", "https://")) and video_id:
            source = f"https://www.youtube.com/watch?v={video_id}"
        if source:
            discovered.append(SegmentSpec(label=label, source=str(source)))
    unique = {item.label: item for item in discovered}
    return sorted(unique.values(), key=lambda item: tuple(int(part) for part in item.label.split(".")))


def allocate_frame_counts(durations: list[float], total_frames: int) -> list[int]:
    if total_frames < 0:
        raise ValueError("total_frames must be non-negative")
    if not durations:
        return []
    positive = [max(0.0, float(item)) for item in durations]
    if total_frames == 0 or sum(positive) == 0:
        return [0] * len(durations)
    minimum = 1 if total_frames >= len(durations) else 0
    allocated = [minimum] * len(durations)
    remaining = total_frames - sum(allocated)
    if remaining < 0:
        allocated = [0] * len(durations)
        remaining = total_frames
    weights = [value / sum(positive) for value in positive]
    raw = [weight * remaining for weight in weights]
    floors = [int(value) for value in raw]
    allocated = [base + extra for base, extra in zip(allocated, floors)]
    left = total_frames - sum(allocated)
    order = sorted(range(len(raw)), key=lambda index: raw[index] - floors[index], reverse=True)
    for index in order[:left]:
        allocated[index] += 1
    return allocated


def sha256_json(value: Any) -> str:
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def source_identity(value: str) -> str:
    normalized = value.strip().rstrip("/")
    try:
        parsed = urllib.parse.urlparse(normalized)
    except ValueError:
        return normalized
    host = parsed.netloc.lower().removeprefix("www.")
    if host == "youtu.be":
        return f"youtube:{parsed.path.strip('/')}"
    if host in {"youtube.com", "m.youtube.com"}:
        video_id = urllib.parse.parse_qs(parsed.query).get("v", [""])[0]
        if video_id:
            return f"youtube:{video_id}"
    return normalized


def valid_package(path: Path) -> bool:
    if not (path / "manifest.json").exists() or not (path / "transcript.json").exists():
        return False
    try:
        manifest = read_json(path / "manifest.json")
        transcript = read_json(path / "transcript.json")
    except (OSError, ValueError, json.JSONDecodeError):
        return False
    return bool(manifest.get("video") and transcript.get("segments"))


def find_cached_package(output_root: Path, source: str) -> Path | None:
    wanted = source_identity(source)
    if not output_root.exists():
        return None
    matches: list[Path] = []
    for manifest_path in output_root.glob("*/manifest.json"):
        package = manifest_path.parent
        if not valid_package(package):
            continue
        manifest = read_json(manifest_path)
        candidates = {
            source_identity(str(manifest.get("video", {}).get("url") or "")),
            source_identity(str(manifest.get("artifacts", {}).get("source") or "")),
        }
        if wanted in candidates:
            matches.append(package)
    return max(matches, key=lambda path: (path / "manifest.json").stat().st_mtime) if matches else None


def make_ingest_args(args: argparse.Namespace, source: str, frames: int) -> argparse.Namespace:
    return argparse.Namespace(
        input=source,
        output_dir=str(args.output_root),
        language=args.language,
        whisper_model=args.whisper_model,
        force_whisper=args.force_whisper,
        frames=frames,
        no_frames=frames == 0,
        scene_threshold=args.scene_threshold,
        cookies_from_browser=args.cookies_from_browser,
        proxy=args.proxy,
        socket_timeout=args.socket_timeout,
        retries=args.retries,
        keep_media=False,
        refresh=args.refresh,
    )


def metadata_duration(args: argparse.Namespace, spec: SegmentSpec) -> float:
    supplied = Path(spec.source).expanduser()
    if supplied.exists() and supplied.is_file():
        return float(INGEST.local_info(supplied).get("duration") or 0.0)
    info = INGEST.extract_remote_info(spec.source, make_ingest_args(args, spec.source, 0))
    return float(info.get("duration") or 0.0)


def package_matches_request(
    package: Path,
    args: argparse.Namespace,
    expected_frames: int | None = None,
) -> bool:
    """Ensure a cached acquisition package still satisfies the current acquisition flags."""
    if getattr(args, "refresh", False):
        return False
    manifest = read_json(package / "manifest.json")
    transcript_meta = manifest.get("transcript") or {}
    acquisition = manifest.get("acquisition") or {}
    req_sig = acquisition.get("request") or acquisition.get("request_signature") or {}
    if getattr(args, "force_whisper", False):
        source = str(transcript_meta.get("source") or "").lower()
        engine = str(transcript_meta.get("engine") or "").lower()
        if "whisper" not in source and "whisper" not in engine:
            return False
    req_lang = (getattr(args, "language", "auto") or "auto").strip().lower()
    cached_lang = str(transcript_meta.get("language") or "").strip().lower()
    if req_lang != "auto" and cached_lang and not cached_lang.startswith(req_lang):
        return False
    target_frames = getattr(args, "total_frames", 0) if expected_frames is None else expected_frames
    frames = (manifest.get("visual_evidence") or {}).get("frames") or []
    cached_requested_frames = req_sig.get("frames")
    if target_frames == 0 and (frames or (isinstance(cached_requested_frames, int) and cached_requested_frames > 0)):
        return False
    if target_frames > 0:
        if not frames:
            return False
        if isinstance(cached_requested_frames, int) and cached_requested_frames < target_frames:
            return False
    return True


def resolve_packages(args: argparse.Namespace, specs: list[SegmentSpec]) -> list[tuple[SegmentSpec, Path, dict[str, Any]]]:
    explicit = parse_package_specs(args.segment_package)
    resolved: dict[str, Path] = {}
    cached_candidates: dict[str, Path] = {}
    durations: dict[str, float] = {}
    missing_duration: list[SegmentSpec] = []
    for spec in specs:
        explicit_pkg = spec.package or explicit.get(spec.label)
        if explicit_pkg:
            if not valid_package(explicit_pkg):
                raise RuntimeError(f"Invalid acquisition package for {spec.label}: {explicit_pkg}")
            resolved[spec.label] = explicit_pkg
            durations[spec.label] = float(read_json(explicit_pkg / "manifest.json")["video"].get("duration_seconds") or 0)
            continue
        candidate = None if getattr(args, "refresh", False) else find_cached_package(args.output_root, spec.source)
        if candidate and valid_package(candidate):
            cached_candidates[spec.label] = candidate
            durations[spec.label] = float(read_json(candidate / "manifest.json")["video"].get("duration_seconds") or 0)
        else:
            missing_duration.append(spec)
    if args.offline and missing_duration:
        labels = ", ".join(item.label for item in missing_duration)
        raise RuntimeError(f"Offline mode has no cached package for: {labels}")
    if missing_duration:
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(args.workers, len(missing_duration))) as pool:
            future_map = {pool.submit(metadata_duration, args, item): item for item in missing_duration}
            for future in concurrent.futures.as_completed(future_map):
                item = future_map[future]
                durations[item.label] = future.result()
    frame_counts = allocate_frame_counts([durations[item.label] for item in specs], args.total_frames)
    to_acquire: list[tuple[SegmentSpec, int]] = []
    for item, frames in zip(specs, frame_counts):
        if item.label in resolved:
            continue
        candidate = cached_candidates.get(item.label)
        if candidate and package_matches_request(candidate, args, expected_frames=frames):
            resolved[item.label] = candidate
        else:
            to_acquire.append((item, frames))
    if args.offline and to_acquire:
        labels = ", ".join(item.label for item, _ in to_acquire)
        raise RuntimeError(f"Offline mode has no matching cached package for: {labels}")
    if to_acquire:
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(args.workers, len(to_acquire))) as pool:
            future_map = {
                pool.submit(INGEST.acquire, make_ingest_args(args, item.source, frames)): item
                for item, frames in to_acquire
            }
            for future in concurrent.futures.as_completed(future_map):
                item = future_map[future]
                manifest = future.result()
                resolved[item.label] = Path(manifest["artifacts"]["directory"]).resolve()
    return [(item, resolved[item.label], read_json(resolved[item.label] / "manifest.json")) for item in specs]


def segment_prefix(lecture: str, label: str, study_mode: str = "course") -> str:
    cleaned = lecture.strip().lower()
    if study_mode != "video" and SEGMENT_LABEL_RE.fullmatch(
        cleaned.removeprefix("lecture").removeprefix("lec").strip(" -_")
    ):
        lecture_id = cleaned if cleaned.startswith("lec") else f"lec{normalize_segment_label(cleaned)}"
    else:
        lecture_id = INGEST.safe_component(cleaned, limit=64) or "video"
    return subtitle_prefix(lecture_id, label)


def translation_missing_count(cues: list[dict[str, Any]], cache_path: Path, provider: str, model: str) -> int:
    cache = read_json(cache_path) if cache_path.exists() else {}
    return sum(TRANSLATE.cache_key(cue["text"], provider, model) not in cache for cue in cues)


def translate_packages(
    args: argparse.Namespace,
    resolved: list[tuple[SegmentSpec, Path, dict[str, Any]]],
    combined_dir: Path,
) -> dict[str, list[dict[str, Any]]]:
    plans: list[tuple[SegmentSpec, Path, dict[str, Any], list[dict[str, Any]], Path, str, bool]] = []
    model_key = "en-zh" if args.translation_provider == "argos" else args.translation_model
    translation_mode = getattr(args, "translation_mode", "auto")
    glossary = TRANSLATE.load_glossary(getattr(args, "glossary", None))
    total_missing = 0
    for spec, package, manifest in resolved:
        transcript = read_json(package / "transcript.json")
        cues = TRANSLATE.merge_segments(transcript["segments"], args.target_seconds, args.max_seconds)
        prefix = segment_prefix(args.lecture, spec.label, getattr(args, "study_mode", "course"))
        subtitles = package / "subtitles"
        cache_path = subtitles / f"{prefix}-translation-cache.json"
        skip = TRANSLATE.should_skip_translation(translation_mode, cues)
        if not skip:
            total_missing += translation_missing_count(cues, cache_path, args.translation_provider, model_key)
        plans.append((spec, package, manifest, cues, cache_path, prefix, skip))
    translator = None
    api_key = None
    translation_base_url = args.translation_base_url or args.base_url
    translation_key_env = args.translation_api_key_env or args.api_key_env
    if total_missing:
        offline = bool(getattr(args, "offline", False))
        if args.translation_provider == "argos":
            translator = TRANSLATE.find_argos_translation(
                False if offline else args.install_argos_model,
                getattr(args, "argos_model_file", None),
            )
        else:
            if offline:
                raise RuntimeError(
                    "Offline mode forbids remote OpenAI-compatible translation for uncached cues; "
                    "use --translation-provider argos or --translation-mode none"
                )
            if not translation_base_url:
                raise RuntimeError("--base-url is required for OpenAI-compatible translation")
            api_key = os.environ.get(translation_key_env)
            if not api_key:
                raise RuntimeError(f"Environment variable {translation_key_env} is empty")
    by_segment: dict[str, list[dict[str, Any]]] = {}
    combined_subtitles = combined_dir / "subtitles"
    combined_subtitles.mkdir(parents=True, exist_ok=True)

    def translate_plan(
        plan: tuple[SegmentSpec, Path, dict[str, Any], list[dict[str, Any]], Path, str, bool]
    ) -> tuple[SegmentSpec, Path, dict[str, Any], list[dict[str, Any]], str, int, bool]:
        spec, package, manifest, cues, cache_path, prefix, skip = plan
        package_subtitles = package / "subtitles"
        package_subtitles.mkdir(parents=True, exist_ok=True)
        if skip:
            TRANSLATE.passthrough_cues(cues)
            return spec, package, manifest, cues, prefix, 0, True
        cues, translated_count = TRANSLATE.translate_cues(
            cues,
            cache_path,
            args.translation_provider,
            model_key,
            translator,
            translation_base_url,
            api_key,
            glossary,
            proxy=getattr(args, "proxy", None),
        )
        return spec, package, manifest, cues, prefix, translated_count, False

    if args.translation_provider == "openai-compatible" and sum(not p[6] for p in plans) > 1:
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(args.workers, len(plans))) as pool:
            translated_plans = list(pool.map(translate_plan, plans))
    else:
        translated_plans = [translate_plan(plan) for plan in plans]

    for spec, package, manifest, cues, prefix, translated_count, skipped in translated_plans:
        package_subtitles = package / "subtitles"
        TRANSLATE.write_srt(package_subtitles / f"{prefix}-en.srt", cues, "en")
        TRANSLATE.write_srt(package_subtitles / f"{prefix}-zh.srt", cues, "zh")
        TRANSLATE.write_srt(package_subtitles / f"{prefix}-bilingual.srt", cues, "bilingual")
        TRANSLATE.write_markdown(
            package_subtitles / f"{prefix}-bilingual.md",
            cues,
            f"{args.course} {spec.label} {'transcript' if skipped else 'bilingual transcript'}",
            manifest.get("video", {}).get("url"),
        )
        (package_subtitles / f"{prefix}-bilingual.json").write_text(
            json.dumps({"schema_version": 1, "segment": spec.label, "cues": cues}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        for suffix in ("en.srt", "zh.srt", "bilingual.srt", "bilingual.md", "bilingual.json"):
            copy_file(package_subtitles / f"{prefix}-{suffix}", combined_subtitles / f"{prefix}-{suffix}")
        status = "translation skipped (source language kept)" if skipped else f"{translated_count} newly translated"
        log(f"{spec.label}: {len(cues)} cues, {status}")
        by_segment[spec.label] = cues
    return by_segment


def build_combined_events(
    resolved: list[tuple[SegmentSpec, Path, dict[str, Any]]]
) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    global_offset = 0.0
    for segment_index, (spec, package, manifest) in enumerate(resolved):
        transcript = read_json(package / "transcript.json")
        duration = float(manifest["video"].get("duration_seconds") or 0.0)
        source_url = manifest["video"].get("url") or spec.source
        for cue_index, cue in enumerate(transcript["segments"]):
            start = float(cue["start"])
            end = float(cue.get("end", start))
            events.append(
                {
                    "event_index": len(events),
                    "segment": spec.label,
                    "segment_index": segment_index,
                    "cue_index": cue_index,
                    "local_start": start,
                    "local_end": end,
                    "global_start": global_offset + start,
                    "global_end": global_offset + end,
                    "text": str(cue["text"]),
                    "source_url": source_url,
                    "video_id": manifest["video"].get("id"),
                }
            )
        global_offset += duration
    return events


def event_text(event: dict[str, Any]) -> str:
    return f'[{event["segment"]} {INGEST.format_timestamp(event["local_start"])}] {event["text"]}'


def expand_context(events: list[dict[str, Any]], start: int, end: int, overlap_chars: int) -> tuple[int, int]:
    context_start = start
    used = 0
    while context_start > 0 and used < overlap_chars:
        context_start -= 1
        used += len(event_text(events[context_start])) + 1
    context_end = end
    used = 0
    while context_end < len(events) and used < overlap_chars:
        used += len(event_text(events[context_end])) + 1
        context_end += 1
    return context_start, context_end


def chunk_events(
    events: list[dict[str, Any]], target_chars: int = 24000, overlap_chars: int = 1800
) -> list[dict[str, Any]]:
    if target_chars < 1000:
        raise ValueError("target_chars must be at least 1000")
    chunks: list[dict[str, Any]] = []
    start = 0
    while start < len(events):
        end = start
        used = 0
        while end < len(events):
            size = len(event_text(events[end])) + 1
            if end > start and used + size > target_chars:
                break
            used += size
            end += 1
        context_start, context_end = expand_context(events, start, end, overlap_chars)
        chunks.append(
            {
                "chunk_id": f"chunk-{len(chunks) + 1:03d}",
                "primary_start_index": start,
                "primary_end_index": end,
                "context_start_index": context_start,
                "context_end_index": context_end,
                "first_evidence": {
                    "segment": events[start]["segment"],
                    "seconds": events[start]["local_start"],
                },
                "last_evidence": {
                    "segment": events[end - 1]["segment"],
                    "seconds": events[end - 1]["local_end"],
                },
                "events": events[context_start:context_end],
            }
        )
        start = end
    return chunks


def write_combined_package(
    args: argparse.Namespace,
    combined_dir: Path,
    resolved: list[tuple[SegmentSpec, Path, dict[str, Any]]],
    bilingual: dict[str, list[dict[str, Any]]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    combined_dir.mkdir(parents=True, exist_ok=True)
    events = build_combined_events(resolved)
    segment_rows: list[dict[str, Any]] = []
    frames: list[dict[str, Any]] = []
    for spec, package, manifest in resolved:
        destination = combined_dir / "segments" / spec.label
        for name in ("manifest.json", "transcript.json", "transcript.md"):
            copy_file(package / name, destination / name)
        row = {
            "id": spec.label,
            "source": spec.source,
            "package": str(package),
            "video_id": manifest["video"].get("id"),
            "title": manifest["video"].get("title"),
            "duration_seconds": manifest["video"].get("duration_seconds"),
            "url": manifest["video"].get("url") or spec.source,
            "transcript_segments": manifest.get("transcript", {}).get("segment_count"),
            "bilingual_cues": len(bilingual.get(spec.label, [])),
        }
        segment_rows.append(row)
        for frame in manifest.get("visual_evidence", {}).get("frames", []):
            frames.append({**frame, "segment": spec.label, "url": row["url"]})
    segments_payload = {
        "schema_version": SCHEMA_VERSION,
        "lecture": args.lecture,
        "course": args.course,
        "segments": segment_rows,
    }
    combined_payload = {
        "schema_version": SCHEMA_VERSION,
        "course": args.course,
        "lecture": args.lecture,
        "timeline": "segment-local timestamps are authoritative; global timestamps are for chunk ordering only",
        "event_count": len(events),
        "events": events,
    }
    manifest = {
        "schema_version": SCHEMA_VERSION,
        "pipeline_version": PIPELINE_VERSION,
        "course": args.course,
        "lecture": args.lecture,
        "videos": [
            {
                "segment": item["id"],
                "id": item["video_id"],
                "title": item["title"],
                "duration_seconds": item["duration_seconds"],
                "url": item["url"],
            }
            for item in segment_rows
        ],
        "transcript": {"event_count": len(events), "complete_timeline": True},
        "visual_evidence": {"sampled_frame_count": len(frames), "frames": frames},
        "artifacts": {"directory": str(combined_dir.resolve())},
        "limitations": [
            "Analysis uses the complete timestamped transcript and sampled frames, not exhaustive frame-by-frame viewing.",
            "Translations are study aids; original subtitles remain the evidence baseline.",
        ],
    }
    (combined_dir / "segments.json").write_text(
        json.dumps(segments_payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (combined_dir / "combined-transcript.json").write_text(
        json.dumps(combined_payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (combined_dir / "transcript.json").write_text(
        json.dumps({"schema_version": 1, "segments": events}, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    transcript_lines = [f"# {args.course} {args.lecture} complete transcript", ""]
    transcript_lines.extend(event_text(event) for event in events)
    transcript_text = "\n\n".join(transcript_lines) + "\n"
    (combined_dir / "transcript.md").write_text(transcript_text, encoding="utf-8")
    (combined_dir / "analysis-input.md").write_text(transcript_text, encoding="utf-8")
    (combined_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    chunks = chunk_events(events, args.chunk_chars, args.overlap_chars)
    chunk_dir = combined_dir / "analysis" / "chunks"
    chunk_dir.mkdir(parents=True, exist_ok=True)
    for chunk in chunks:
        (chunk_dir / f'{chunk["chunk_id"]}.input.json').write_text(
            json.dumps(chunk, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    return events, chunks, manifest


class PipelineState:
    def __init__(self, path: Path, signature: str):
        self.path = path
        if path.exists():
            current = read_json(path)
        else:
            current = {}
        if current.get("signature") != signature:
            preserved_stages: dict[str, Any] = {}
            existing_pub = (current.get("stages") or {}).get("publication")
            if isinstance(existing_pub, dict) and existing_pub.get("status") == "complete":
                preserved_stages["publication"] = existing_pub
            current = {
                "schema_version": SCHEMA_VERSION,
                "pipeline_version": PIPELINE_VERSION,
                "signature": signature,
                "created_at": utc_now(),
                "stages": preserved_stages,
            }
        self.payload = current
        self.write()

    def write(self) -> None:
        self.payload["updated_at"] = utc_now()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text(json.dumps(self.payload, ensure_ascii=False, indent=2), encoding="utf-8")
        temporary.replace(self.path)

    def mark(self, stage: str, status: str, **details: Any) -> None:
        self.payload.setdefault("stages", {})[stage] = {
            "status": status,
            "updated_at": utc_now(),
            **details,
        }
        self.write()


def chat_completions_endpoint(base_url: str) -> str:
    endpoint = base_url.rstrip("/")
    return endpoint if endpoint.endswith("/chat/completions") else endpoint + "/chat/completions"


def content_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(
            str(item.get("text") or "") if isinstance(item, dict) else str(item)
            for item in content
        )
    return str(content or "")


def extract_json_object(value: str) -> dict[str, Any]:
    text = value.strip()
    fence = JSON_FENCE_RE.search(text)
    if fence:
        text = fence.group(1).strip()
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        decoder = json.JSONDecoder()
        for index, character in enumerate(text):
            if character != "{":
                continue
            try:
                parsed, _ = decoder.raw_decode(text[index:])
                break
            except json.JSONDecodeError:
                continue
        else:
            raise RuntimeError("Provider response did not contain a JSON object")
    if not isinstance(parsed, dict):
        raise RuntimeError("Provider response JSON was not an object")
    return parsed


class ResponseTruncatedError(RuntimeError):
    """Raised when the provider stops with finish_reason='length' so callers do not blindly burn retries."""


def strip_markdown_fence(text: str) -> str:
    stripped = text.strip()
    match = re.fullmatch(r"```(?:markdown|md)?\s*\n([\s\S]*?)\n```", stripped, re.I)
    return match.group(1).strip() if match else stripped


def _build_chat_request(
    base_url: str,
    api_key: str,
    model: str,
    system_prompt: str,
    user_prompt: str,
    max_tokens: int | None = None,
    token_param: str = "max_tokens",
) -> urllib.request.Request:
    body: dict[str, Any] = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
    }
    if max_tokens is not None:
        body[token_param] = max_tokens
    return urllib.request.Request(
        chat_completions_endpoint(base_url),
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        method="POST",
    )


def complete_text(
    base_url: str,
    api_key: str,
    model: str,
    system_prompt: str,
    user_prompt: str,
    timeout: int = 240,
    max_tokens: int | None = None,
    proxy: str | None = None,
) -> tuple[str, dict[str, Any]]:
    token_param = "max_tokens"
    switched_token_param = False
    request = _build_chat_request(base_url, api_key, model, system_prompt, user_prompt, max_tokens, token_param)
    opener = build_url_opener(proxy) if proxy else None
    last_error: Exception | None = None
    for attempt in range(3):
        try:
            response_ctx = opener.open(request, timeout=timeout) if opener else urllib.request.urlopen(request, timeout=timeout)
            with response_ctx as response:
                payload = json.loads(response.read().decode("utf-8"))
            choices = payload.get("choices") or []
            if not choices:
                raise RuntimeError("Provider returned no choices")
            choice = choices[0]
            content = content_text(choice.get("message", {}).get("content"))
            if choice.get("finish_reason") == "length":
                raise ResponseTruncatedError(
                    "Provider response was truncated (finish_reason=length); "
                    "pass a larger --analysis-max-tokens or use --fast-analysis"
                )
            if not content.strip():
                raise RuntimeError("Provider returned an empty message")
            return content, payload.get("usage") or {}
        except ResponseTruncatedError:
            raise
        except urllib.error.HTTPError as exc:
            error_body = ""
            try:
                error_body = exc.read().decode("utf-8", errors="ignore")
            except Exception:
                pass
            if (
                exc.code == 400
                and max_tokens is not None
                and not switched_token_param
                and "max_completion_tokens" in error_body
            ):
                switched_token_param = True
                token_param = "max_completion_tokens"
                request = _build_chat_request(
                    base_url, api_key, model, system_prompt, user_prompt, max_tokens, token_param
                )
                continue
            if 400 <= exc.code < 500 and exc.code != 429:
                raise RuntimeError(f"OpenAI-compatible request failed with HTTP {exc.code}: {exc}") from exc
            last_error = exc
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, RuntimeError) as exc:
            last_error = exc
        if attempt < 2:
            time.sleep(2**attempt)
    raise RuntimeError(f"OpenAI-compatible request failed after 3 attempts: {last_error}")


def complete_json(
    base_url: str,
    api_key: str,
    model: str,
    system_prompt: str,
    user_prompt: str,
    timeout: int = 240,
    max_tokens: int | None = None,
    proxy: str | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    last_error: Exception | None = None
    for attempt in range(2):
        content, usage = complete_text(
            base_url, api_key, model, system_prompt, user_prompt, timeout=timeout, max_tokens=max_tokens, proxy=proxy
        )
        try:
            return extract_json_object(content), usage
        except (json.JSONDecodeError, RuntimeError) as exc:
            last_error = exc
            if attempt == 0:
                time.sleep(1)
    raise RuntimeError(f"Provider did not return a valid JSON object after 2 attempts: {last_error}")


def chunk_prompt(chunk: dict[str, Any], domain: str = "cs") -> str:
    dom = domain_profile(domain)
    schema = {
        "coverage": [{"segment": "02.1", "start_seconds": 0, "end_seconds": 60}],
        "teaching_sequences": [
            {
                "title": "sequence title",
                "motivation": "question or tension",
                "first_example": "first concrete example",
                "generalization": "rule derived from the example",
                "harder_case_or_limit": "counterexample, harder case, or boundary",
                "conclusion": "durable conclusion",
                "transition": "why the instructor moves next",
                "evidence": [
                    {"segment": "02.1", "seconds": 12.0, "quote": "short exact transcript quote"}
                ],
            }
        ],
        "concepts": [
            {
                "id": "normalized-id",
                "term": "Term",
                "brief_definition": "definition",
                "why_it_matters": "role",
                "prerequisite_ids": [],
                "evidence": [{"segment": "02.1", "seconds": 12.0}],
            }
        ],
        "misconceptions": ["misconception and correction"],
        "omitted_or_low_value": [{"segment": "02.1", "start_seconds": 0, "end_seconds": 5, "reason": "logistics"}],
    }
    transcript = "\n".join(event_text(item) for item in chunk["events"])
    return (
        f"Extract the instructor's teaching logic from this consecutive {dom['subject']} transcript chunk. "
        "Analyze the primary range; surrounding events are context and may overlap another chunk. Preserve examples, "
        "reasoning, limitations, and transitions rather than producing a topic list. Direct claims require exact "
        "segment-local timestamps. Mark uncertainty instead of inventing intent. Return only one JSON object matching "
        f"this shape:\n{json.dumps(schema, ensure_ascii=False)}\n\n"
        f"Primary event indexes: {chunk['primary_start_index']}..{chunk['primary_end_index'] - 1}\n\n{transcript}"
    )


def analyze_chunks(
    args: argparse.Namespace,
    combined_dir: Path,
    chunks: list[dict[str, Any]],
    api_key: str,
) -> list[dict[str, Any]]:
    analysis_dir = combined_dir / "analysis" / "chunks"
    analysis_dir.mkdir(parents=True, exist_ok=True)
    domain = getattr(args, "domain", "cs")
    dom = domain_profile(domain)

    def analyze_one(chunk: dict[str, Any]) -> dict[str, Any]:
        prompt = chunk_prompt(chunk, domain=domain)
        signature = sha256_json(
            {
                "version": CHUNK_PROMPT_VERSION,
                "domain": domain,
                "model": args.analysis_model,
                "base_url": args.base_url,
                "prompt": prompt,
            }
        )
        cache_path = analysis_dir / f'{chunk["chunk_id"]}.{signature[:16]}.result.json'
        if cache_path.exists() and not args.refresh_analysis:
            return read_json(cache_path)
        if getattr(args, "offline", False):
            raise RuntimeError("Offline mode forbids remote analysis API calls; use --prepare-only or --render-only")
        result, usage = complete_json(
            args.base_url,
            api_key,
            args.analysis_model,
            f"You are {dom['chunk_role']}. Output valid JSON only.",
            prompt,
            args.analysis_timeout,
            max_tokens=getattr(args, "analysis_max_tokens", None),
            proxy=getattr(args, "proxy", None),
        )
        payload = {"schema_version": 1, "signature": signature, "usage": usage, "result": result}
        cache_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        return payload

    with concurrent.futures.ThreadPoolExecutor(max_workers=min(args.analysis_workers, len(chunks))) as pool:
        return list(pool.map(analyze_one, chunks))


def synthesis_prompt(
    args: argparse.Namespace,
    full_transcript: str,
    chunk_results: list[dict[str, Any]],
    manifest: dict[str, Any],
) -> str:
    schema = {
        "title": "article title",
        "thirty_second_review": ["dense point"],
        "learning_objectives": ["objective"],
        "course_map": ["prerequisite -> mechanism -> consequence"],
        "timeline": [{"segment": "02.1", "start_seconds": 0, "end_seconds": 120, "role": "teaching role"}],
        "concepts": [
            {
                "id": "normalized-id",
                "term": "中文名（English term）",
                "brief_definition": "one sentence",
                "importance": "core",
                "why_it_matters": "system role",
                "mechanism": "concrete mechanism",
                "analogy": "analogy and exact boundary",
                "misconception": "common error and correction",
                "prerequisite_ids": [],
                "depth": 0,
                "status": "new",
                "evidence": [{"segment": "02.1", "seconds": 12.0, "url": "source URL"}],
            }
        ],
        "arguments": ["argument with evidence citation"],
        "misconceptions": ["misconception and correction"],
        "memory_anchors": ["contrast or causal chain"],
        "recall_questions": [{"question": "question", "answer": "answer"}],
        "transfer_questions": ["new application question"],
        "omitted_ledger": [{"segment": "02.1", "start_seconds": 0, "end_seconds": 5, "reason": "logistics"}],
    }
    extracted = [item["result"] for item in chunk_results]
    fast_mode = bool(getattr(args, "fast_analysis", False))
    source_evidence = (
        "FAST MODE: use the validated structured chunk extractions below as the authoritative evidence index. "
        "The complete transcript is intentionally omitted to reduce latency; do not invent claims or timestamps."
        if fast_mode
        else "COMPLETE ORIGINAL TRANSCRIPT (authoritative evidence; read it in full):\n" + full_transcript
    )
    dom = domain_profile(getattr(args, "domain", "cs"))
    study_mode = getattr(args, "study_mode", "course")
    concept_range = "1-15" if study_mode == "video" else "5-20"
    return (
        f"Synthesize the structured study metadata for {args.course} {args.lecture} (the long narrative Markdown "
        "article will be generated in a separate step, so do NOT include article_markdown in this JSON). "
        f"Extract {concept_range} core concepts proportional to the video's density. {dom['perspective']} "
        "Cover every video segment, preserve causal links between concepts, and use "
        "exact segment-local evidence timestamps such as [02.1 00:02:31](https://www.youtube.com/watch?v=ID&t=151s). "
        f"Return only one JSON object matching this shape:\n{json.dumps(schema, ensure_ascii=False)}\n\n"
        f"SOURCE MANIFEST:\n{json.dumps(manifest, ensure_ascii=False)}\n\n"
        f"STRUCTURED CHUNK EXTRACTIONS:\n{json.dumps(extracted, ensure_ascii=False)}\n\n"
        + source_evidence
    )


def article_prompt(
    args: argparse.Namespace,
    full_transcript: str,
    chunk_results: list[dict[str, Any]],
    manifest: dict[str, Any],
    metadata: dict[str, Any],
) -> str:
    dom = domain_profile(getattr(args, "domain", "cs"))
    extracted = [item["result"] for item in chunk_results]
    fast_mode = bool(getattr(args, "fast_analysis", False))
    source_evidence = (
        "FAST MODE: use the validated structured chunk extractions and metadata below as the authoritative evidence index. "
        "Do not invent claims or timestamps."
        if fast_mode
        else "COMPLETE ORIGINAL TRANSCRIPT (authoritative evidence; read it in full):\n" + full_transcript
    )
    outline = {
        "title": metadata.get("title"),
        "learning_objectives": metadata.get("learning_objectives", []),
        "course_map": metadata.get("course_map", []),
        "timeline": metadata.get("timeline", []),
        "concepts": [
            {"id": c.get("id"), "term": c.get("term"), "brief_definition": c.get("brief_definition")}
            for c in metadata.get("concepts", [])
            if isinstance(c, dict)
        ],
    }
    return (
        f"Write the primary lecture-replacement article for {args.course} {args.lecture} in plain Simplified Chinese "
        "Markdown (output Markdown directly, NOT JSON and NOT wrapped in a code fence). The learner wants to recover "
        f"about 90% of durable knowledge by reading. Write a {dom['article_style']}, not a transcript "
        "dump, outline, glossary, or timestamp tour. Reconstruct each teaching sequence as motivation -> first example "
        f"-> generalization -> harder case/limit -> conclusion -> transition. {dom['perspective']} Every "
        "statement attributed to the video needs a segment-local timestamp link such as "
        "[02.1 00:02:31](https://www.youtube.com/watch?v=ID&t=151s). Mark model-created clarification as '补充解释' "
        "and uncertain connection as '辅助推断'. Cover every video segment.\n\n"
        f"APPROVED METADATA & CONCEPT LIST:\n{json.dumps(outline, ensure_ascii=False)}\n\n"
        f"SOURCE MANIFEST:\n{json.dumps(manifest, ensure_ascii=False)}\n\n"
        f"STRUCTURED CHUNK EXTRACTIONS:\n{json.dumps(extracted, ensure_ascii=False)}\n\n"
        + source_evidence
    )


def validate_synthesis(
    result: dict[str, Any],
    segment_labels: list[str],
    transcript_chars: int,
    study_mode: str = "course",
    segment_durations: dict[str, float] | None = None,
) -> None:
    article = result.get("article_markdown")
    if study_mode == "video":
        min_chars = min(500, max(120, transcript_chars // 4)) if transcript_chars < 2000 else min(8000, max(500, transcript_chars // 8))
        min_concepts, max_concepts = 1, 15
    else:
        min_chars = max(2500, min(12000, transcript_chars // 10))
        min_concepts, max_concepts = 5, 20
    if not isinstance(article, str) or len(article.strip()) < min_chars:
        raise RuntimeError("Synthesis article is too short for the source transcript")
    for label in segment_labels:
        limit = (segment_durations or {}).get(label)
        for hh, mm, ss in re.findall(rf"\[{re.escape(label)}\s+(\d{{2}}):(\d{{2}}):(\d{{2}})\]", article):
            if int(mm) >= 60 or int(ss) >= 60:
                raise RuntimeError(f"Synthesis article contains invalid timestamp [{label} {hh}:{mm}:{ss}]")
            seconds = int(hh) * 3600 + int(mm) * 60 + int(ss)
            if limit is not None and limit > 0 and seconds > limit + 2:
                raise RuntimeError(
                    f"Synthesis article cites out-of-range timestamp [{label} {hh}:{mm}:{ss}] (duration {int(limit)}s)"
                )
    missing = [
        label
        for label in segment_labels
        if not re.search(rf"\[{re.escape(label)}\s+\d{{2}}:[0-5]\d:[0-5]\d\]", article)
    ]
    if missing:
        raise RuntimeError(
            "Synthesis article has no segment-local timestamp citation from: " + ", ".join(missing)
        )
    concepts = result.get("concepts")
    if not isinstance(concepts, list) or not min_concepts <= len(concepts) <= max_concepts:
        raise RuntimeError(f"Synthesis must contain {min_concepts}-{max_concepts} core concepts")
    for idx, concept in enumerate(concepts):
        if not isinstance(concept, dict) or not str(concept.get("id") or "").strip() or not str(concept.get("term") or "").strip():
            raise RuntimeError(f"Synthesis concept[{idx}] must have non-empty id and term")
    required_lists = (
        "thirty_second_review",
        "learning_objectives",
        "course_map",
        "timeline",
        "arguments",
        "misconceptions",
        "memory_anchors",
        "recall_questions",
        "omitted_ledger",
    )
    missing_lists = [name for name in required_lists if not isinstance(result.get(name), list)]
    if missing_lists:
        raise RuntimeError(f"Synthesis is missing list fields: {', '.join(missing_lists)}")
    for field in ("thirty_second_review", "learning_objectives", "course_map"):
        if not any(isinstance(item, str) and item.strip() for item in result[field]):
            raise RuntimeError(f"Synthesis {field} must contain at least one non-empty point")


def normalized_concept_id(value: str) -> str:
    normalized = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    return normalized or hashlib.sha256(value.encode("utf-8")).hexdigest()[:12]


def edge_creates_cycle(graph: dict[str, list[str]], node: str, prerequisite: str) -> bool:
    pending = [prerequisite]
    seen: set[str] = set()
    while pending:
        current = pending.pop()
        if current == node:
            return True
        if current in seen:
            continue
        seen.add(current)
        pending.extend(graph.get(current, []))
    return False


def normalize_synthesis(result: dict[str, Any], manifest: dict[str, Any]) -> dict[str, Any]:
    videos = {
        str(item["segment"]): {
            "duration": float(item.get("duration_seconds") or 0),
            "url": item.get("url"),
        }
        for item in manifest.get("videos", [])
        if isinstance(item, dict) and item.get("segment")
    }
    concepts: list[dict[str, Any]] = []
    used_ids: set[str] = set()
    alias_ids: dict[str, str] = {}
    for raw in result.get("concepts", []):
        if not isinstance(raw, dict) or not str(raw.get("term") or "").strip():
            continue
        term = str(raw["term"]).strip()
        requested = normalized_concept_id(str(raw.get("id") or term))
        concept_id = requested
        suffix = 2
        while concept_id in used_ids:
            concept_id = f"{requested}-{suffix}"
            suffix += 1
        used_ids.add(concept_id)
        alias_ids[str(raw.get("id") or requested)] = concept_id
        evidence: list[dict[str, Any]] = []
        for item in raw.get("evidence", []):
            if not isinstance(item, dict):
                continue
            label = str(item.get("segment") or "")
            if label not in videos:
                continue
            seconds = float(item.get("seconds") or 0)
            if seconds < 0 or (videos[label]["duration"] and seconds > videos[label]["duration"] + 1):
                continue
            evidence.append(
                {
                    "segment": label,
                    "seconds": round(seconds, 3),
                    "url": item.get("url") or videos[label]["url"],
                }
            )
        if not evidence:
            continue
        concepts.append(
            {
                **raw,
                "id": concept_id,
                "term": term,
                "brief_definition": str(raw.get("brief_definition") or "").strip(),
                "importance": raw.get("importance") if raw.get("importance") in {"core", "support"} else "core",
                "depth": 0,
                "status": raw.get("status") if raw.get("status") in {"new", "understood", "unclear"} else "new",
                "evidence": evidence,
            }
        )
    known = {item["id"] for item in concepts}
    graph: dict[str, list[str]] = {}
    for concept in concepts:
        prerequisites: list[str] = []
        for raw_id in concept.get("prerequisite_ids", []):
            prerequisite = alias_ids.get(str(raw_id), normalized_concept_id(str(raw_id)))
            if prerequisite not in known or prerequisite == concept["id"] or prerequisite in prerequisites:
                continue
            trial = {**graph, concept["id"]: prerequisites}
            if not edge_creates_cycle(trial, concept["id"], prerequisite):
                prerequisites.append(prerequisite)
        concept["prerequisite_ids"] = prerequisites
        graph[concept["id"]] = prerequisites
    normalized = {**result, "concepts": concepts}
    return normalized


def evidence_text(item: dict[str, Any]) -> str:
    label = str(item.get("segment") or "?")
    seconds = float(item.get("seconds") or item.get("start_seconds") or 0)
    return f"{label} {INGEST.format_timestamp(seconds)}"


def render_notes(args: argparse.Namespace, result: dict[str, Any]) -> str:
    lines = [f"# {args.course} {args.lecture} 课程笔记", "", "## 30 秒回顾", ""]
    lines.extend(f"- {item}" for item in result["thirty_second_review"])
    lines.extend(["", "## 学习目标", ""])
    lines.extend(f"- {item}" for item in result["learning_objectives"])
    lines.extend(["", "## 课程地图", ""])
    lines.extend(f"- {item}" for item in result["course_map"])
    lines.extend(["", "## 完整时间线", ""])
    for item in result["timeline"]:
        lines.append(f"- {evidence_text(item)}：{item.get('role', '')}")
    lines.extend(["", "## 核心概念", ""])
    for item in result["concepts"]:
        evidence = "、".join(evidence_text(row) for row in item.get("evidence", []))
        lines.append(f"- **{item['term']}**：{item['brief_definition']}（{evidence}）")
    lines.extend(["", "## 关键论证", ""])
    lines.extend(f"- {item}" for item in result["arguments"])
    lines.extend(["", "## 常见误区", ""])
    lines.extend(f"- {item}" for item in result["misconceptions"])
    lines.extend(["", "## 压缩内容账本", ""])
    for item in result["omitted_ledger"]:
        lines.append(f"- {evidence_text(item)}：{item.get('reason', '')}")
    return "\n".join(lines) + "\n"


def render_review(args: argparse.Namespace, result: dict[str, Any]) -> str:
    lines = [f"# {args.course} {args.lecture} 主动回忆", "", "## 记忆锚点", ""]
    lines.extend(f"- {item}" for item in result["memory_anchors"])
    lines.extend(["", "## 自测", ""])
    for item in result["recall_questions"]:
        lines.extend([f"### {item['question']}", "", "<details><summary>答案</summary>", "", str(item["answer"]), "", "</details>", ""])
    lines.extend(["## 迁移问题", ""])
    lines.extend(f"- {item}" for item in result.get("transfer_questions", []))
    return "\n".join(lines) + "\n"


def publish_analysis(
    args: argparse.Namespace,
    combined_dir: Path,
    result: dict[str, Any],
) -> list[str]:
    artifacts = {
        "lecture-article.md": result["article_markdown"].rstrip() + "\n",
        "course-notes.md": render_notes(args, result),
        "review.md": render_review(args, result),
        "concepts.json": json.dumps(
            {"schema_version": 1, "concepts": result["concepts"]}, ensure_ascii=False, indent=2
        ) + "\n",
    }
    protected: list[str] = []
    for name, content in artifacts.items():
        path = combined_dir / name
        if path.exists() and not args.overwrite_analysis:
            protected.append(name)
            continue
        temporary = path.with_suffix(path.suffix + ".tmp")
        temporary.write_text(content, encoding="utf-8")
        temporary.replace(path)
    return protected


def analyze_course(
    args: argparse.Namespace,
    combined_dir: Path,
    chunks: list[dict[str, Any]],
    manifest: dict[str, Any],
) -> tuple[dict[str, Any], list[str]]:
    if not args.base_url:
        raise RuntimeError("--base-url is required for course analysis")
    api_key = os.environ.get(args.api_key_env)
    if not api_key:
        raise RuntimeError(f"Environment variable {args.api_key_env} is empty")
    chunk_results = analyze_chunks(args, combined_dir, chunks, api_key)
    study_mode = getattr(args, "study_mode", "course")
    domain = getattr(args, "domain", "cs")
    dom = domain_profile(domain)
    full_transcript = (combined_dir / "analysis-input.md").read_text(encoding="utf-8")
    transcript_sha256 = text_sha256(full_transcript)
    prompt = synthesis_prompt(args, full_transcript, chunk_results, manifest)
    signature = sha256_json(
        {
            "version": SYNTHESIS_PROMPT_VERSION,
            "study_mode": study_mode,
            "domain": domain,
            "model": args.analysis_model,
            "base_url": args.base_url,
            "prompt": prompt,
        }
    )
    cache_path = combined_dir / "analysis" / f"synthesis-{signature[:16]}.json"
    meta_cache_path = combined_dir / "analysis" / f"metadata-{signature[:16]}.json"
    if cache_path.exists() and not args.refresh_analysis:
        cached = read_json(cache_path)
        result = cached["result"]
    else:
        max_tokens = getattr(args, "analysis_max_tokens", None)
        if meta_cache_path.exists() and not args.refresh_analysis:
            meta_cached = read_json(meta_cache_path)
            result = meta_cached["result"]
            meta_usage = meta_cached.get("usage") or {}
        else:
            if getattr(args, "offline", False):
                raise RuntimeError("Offline mode forbids remote analysis API calls; use --prepare-only or --render-only")
            result, meta_usage = complete_json(
                args.base_url,
                api_key,
                args.analysis_model,
                f"You synthesize {dom['meta_role']}. Output valid JSON only.",
                prompt,
                args.analysis_timeout,
                max_tokens=max_tokens,
                proxy=getattr(args, "proxy", None),
            )
            meta_cache_path.parent.mkdir(parents=True, exist_ok=True)
            meta_cache_path.write_text(
                json.dumps(
                    {"schema_version": 1, "signature": signature, "usage": meta_usage, "result": result},
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )
        article_usage: dict[str, Any] = {}
        if not isinstance(result.get("article_markdown"), str) or not result["article_markdown"].strip():
            if getattr(args, "offline", False):
                raise RuntimeError("Offline mode forbids remote analysis API calls; use --prepare-only or --render-only")
            narrative_prompt = article_prompt(args, full_transcript, chunk_results, manifest, result)
            article_raw, article_usage = complete_text(
                args.base_url,
                api_key,
                args.analysis_model,
                f"You write {dom['article_role']} in plain Markdown.",
                narrative_prompt,
                args.analysis_timeout,
                max_tokens=max_tokens,
                proxy=getattr(args, "proxy", None),
            )
            result = {**result, "article_markdown": strip_markdown_fence(article_raw)}
        usage = {"metadata": meta_usage, "article": article_usage} if article_usage else meta_usage
        cached = {
            "schema_version": 1,
            "signature": signature,
            "transcript_sha256": transcript_sha256,
            "study_mode": study_mode,
            "domain": domain,
            "usage": usage,
            "result": result,
        }
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(json.dumps(cached, ensure_ascii=False, indent=2), encoding="utf-8")
    result = normalize_synthesis(result, manifest)
    durations = {item["segment"]: float(item.get("duration_seconds") or 0) for item in manifest.get("videos", [])}
    validate_synthesis(
        result,
        [item["segment"] for item in manifest["videos"]],
        len(full_transcript),
        study_mode=study_mode,
        segment_durations=durations,
    )
    return result, publish_analysis(args, combined_dir, result)


def render_cached_analysis(
    args: argparse.Namespace,
    combined_dir: Path,
    manifest: dict[str, Any],
) -> tuple[dict[str, Any], list[str]]:
    """Publish an already accepted synthesis without making any model calls.

    This is intentionally separate from ``analyze_course``: changing Markdown
    layout or rebuilding an Obsidian Vault should never require sending the
    complete transcript to the provider again.
    """
    analysis_dir = combined_dir / "analysis"
    candidates = sorted(analysis_dir.glob("synthesis-*.json"), key=lambda path: path.stat().st_mtime, reverse=True)
    if not candidates:
        raise RuntimeError("No cached synthesis found; run one normal analysis first")
    study_mode = getattr(args, "study_mode", "course")
    domain = getattr(args, "domain", "cs")
    input_path = combined_dir / "analysis-input.md"
    full_transcript = input_path.read_text(encoding="utf-8")
    input_mtime = input_path.stat().st_mtime
    transcript_sha256 = text_sha256(full_transcript)
    durations = {item["segment"]: float(item.get("duration_seconds") or 0) for item in manifest.get("videos", [])}
    for path in candidates:
        try:
            payload = read_json(path)
            if payload.get("domain", "cs") != domain:
                continue
            if payload.get("study_mode", "course") != study_mode:
                continue
            cached_hash = payload.get("transcript_sha256")
            if cached_hash:
                if cached_hash != transcript_sha256:
                    continue
            elif path.stat().st_mtime < input_mtime:
                continue
            result = normalize_synthesis(payload["result"], manifest)
            validate_synthesis(
                result,
                [item["segment"] for item in manifest["videos"]],
                len(full_transcript),
                study_mode=study_mode,
                segment_durations=durations,
            )
            return result, publish_analysis(args, combined_dir, result)
        except (KeyError, OSError, TypeError, ValueError, RuntimeError):
            continue
    raise RuntimeError("No valid cached synthesis could be rendered")


def pipeline_signature(args: argparse.Namespace, specs: list[SegmentSpec]) -> str:
    return sha256_json(
        {
            "pipeline_version": PIPELINE_VERSION,
            "course": args.course,
            "lecture": args.lecture,
            "study_mode": getattr(args, "study_mode", "course"),
            "domain": getattr(args, "domain", "cs"),
            "segments": [dataclasses.asdict(item) | {"package": str(item.package) if item.package else None} for item in specs],
            "translation_mode": getattr(args, "translation_mode", "auto"),
            "translation_provider": args.translation_provider,
            "translation_model": args.translation_model,
            "translation_base_url": args.translation_base_url or args.base_url,
            "analysis_model": args.analysis_model,
            "chunk_chars": args.chunk_chars,
            "overlap_chars": args.overlap_chars,
        }
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--segment", action="append", default=[], metavar="LABEL=URL")
    parser.add_argument("--segment-package", action="append", default=[], metavar="LABEL=PATH")
    parser.add_argument("--video", metavar="URL_OR_FILE", help="Single learning video shortcut (implies --study-mode video)")
    parser.add_argument("--playlist", help="Playlist URL; matching numbered lecture snippets are discovered")
    parser.add_argument(
        "--playlist-pattern",
        help="Optional regex whose first capture group extracts the lecture/segment number from playlist titles",
    )
    parser.add_argument("--profile", help="Course profile folder name under course-profiles/ (loads defaults)")
    parser.add_argument("--profiles-dir", type=Path, help="Optional explicit path to course-profiles/")
    parser.add_argument("--study-mode", choices=STUDY_MODES, default="course", help="course (full lecture) or video (single learning video)")
    parser.add_argument("--domain", choices=tuple(DOMAIN_PROFILES), default="cs", help="Explanation perspective: cs, stem, humanities, or general")
    parser.add_argument("--course", default="course")
    parser.add_argument("--tag-prefix", help="Obsidian tag namespace (defaults to profile tag_prefix or --course slug)")
    parser.add_argument("--lecture", default="lec01")
    parser.add_argument("--output-root", type=Path, default=Path("course-study"))
    parser.add_argument("--combined-dir", type=Path)
    parser.add_argument("--vault", type=Path)
    parser.add_argument("--no-vault", action="store_true", help="Skip Vault sync even when --profile sets paths.vault")
    parser.add_argument("--prepare-only", action="store_true")
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--proxy")
    parser.add_argument("--cookies-from-browser", choices=("chrome", "edge", "firefox"))
    parser.add_argument("--language", default="auto")
    parser.add_argument("--whisper-model", default="small")
    parser.add_argument("--force-whisper", action="store_true")
    parser.add_argument("--total-frames", type=int, default=36)
    parser.add_argument("--scene-threshold", type=float, default=0.28)
    parser.add_argument("--socket-timeout", type=int, default=20)
    parser.add_argument("--retries", type=int, default=1)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--refresh", action="store_true")
    parser.add_argument(
        "--translation-mode",
        choices=TRANSLATION_MODES,
        default="auto",
        help="auto skips translation for Chinese captions; translate forces translation; none keeps source text",
    )
    parser.add_argument("--translation-provider", choices=("argos", "openai-compatible"), default="argos")
    parser.add_argument("--translation-model", default="gpt-5-mini")
    parser.add_argument("--translation-base-url", help="Optional translation-only OpenAI-compatible base URL")
    parser.add_argument("--translation-api-key-env", help="Optional translation-only API key environment variable")
    parser.add_argument("--install-argos-model", action="store_true")
    parser.add_argument("--argos-model-file", type=Path, help="Local .argosmodel path (defaults to profile or ARGOS_MODEL_FILE)")
    parser.add_argument(
        "--glossary",
        help="Course terminology JSON, or a bundled name such as computer-architecture "
        "(see translation.glossary in the course profile); default: none",
    )
    parser.add_argument("--target-seconds", type=float, default=9.0)
    parser.add_argument("--max-seconds", type=float, default=12.0)
    parser.add_argument("--base-url", help="OpenAI-compatible base URL, including /v1 when required")
    parser.add_argument("--api-key-env", default="OPENAI_API_KEY")
    parser.add_argument("--analysis-model", default="gpt-5")
    parser.add_argument("--analysis-workers", type=int, default=4)
    parser.add_argument("--analysis-timeout", type=int, default=240)
    parser.add_argument(
        "--analysis-max-tokens",
        type=int,
        help="Optional max_tokens cap passed to the OpenAI-compatible analysis endpoint",
    )
    parser.add_argument("--chunk-chars", type=int, default=24000)
    parser.add_argument("--overlap-chars", type=int, default=1800)
    parser.add_argument(
        "--fast-analysis",
        action="store_true",
        help="Omit the duplicate full transcript from synthesis; rely on validated chunk evidence",
    )
    parser.add_argument("--refresh-analysis", action="store_true")
    parser.add_argument("--overwrite-analysis", action="store_true")
    parser.add_argument(
        "--render-only",
        action="store_true",
        help="Publish the newest valid cached synthesis without calling an AI provider",
    )
    return parser


def _flag_was_passed(argv: list[str], flag: str) -> bool:
    return any(token == flag or token.startswith(flag + "=") for token in argv)


def apply_profile_defaults(args: argparse.Namespace, raw_argv: list[str]) -> dict[str, Any] | None:
    """Fill unset CLI options from the merged course-profile so profile.json is the single source of truth."""
    if not getattr(args, "profile", None):
        return None
    profile = load_profile(
        args.profile,
        vault=args.vault if _flag_was_passed(raw_argv, "--vault") else None,
        profiles=getattr(args, "profiles_dir", None),
    )
    if not _flag_was_passed(raw_argv, "--course") and profile.get("course"):
        args.course = profile["course"]
    if not _flag_was_passed(raw_argv, "--tag-prefix") and profile.get("tag_prefix"):
        args.tag_prefix = profile["tag_prefix"]
    if not _flag_was_passed(raw_argv, "--output-root") and profile.get("workspace"):
        args.output_root = Path(profile["workspace"])
    if not _flag_was_passed(raw_argv, "--vault") and not getattr(args, "no_vault", False) and profile.get("vault"):
        args.vault = Path(profile["vault"])
    if not _flag_was_passed(raw_argv, "--study-mode") and profile.get("study_mode"):
        if profile["study_mode"] not in STUDY_MODES:
            raise ValueError(f"Invalid study_mode in profile: {profile['study_mode']!r}")
        args.study_mode = profile["study_mode"]
    if not _flag_was_passed(raw_argv, "--domain") and profile.get("domain"):
        if profile["domain"] not in DOMAIN_PROFILES:
            raise ValueError(f"Invalid domain in profile: {profile['domain']!r}")
        args.domain = profile["domain"]
    translation = profile.get("translation") or {}
    if not _flag_was_passed(raw_argv, "--translation-mode") and translation.get("mode"):
        if translation["mode"] not in TRANSLATION_MODES:
            raise ValueError(f"Invalid translation.mode in profile: {translation['mode']!r}")
        args.translation_mode = translation["mode"]
    if not _flag_was_passed(raw_argv, "--translation-provider") and translation.get("provider") in (
        "argos",
        "openai-compatible",
    ):
        args.translation_provider = translation["provider"]
    if not _flag_was_passed(raw_argv, "--glossary") and translation.get("glossary"):
        args.glossary = translation["glossary"]
    if not _flag_was_passed(raw_argv, "--argos-model-file") and translation.get("argos_model_file"):
        args.argos_model_file = Path(translation["argos_model_file"])
    return profile


def main(argv: list[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    parser = build_parser()
    args = parser.parse_args(raw_argv)
    try:
        apply_profile_defaults(args, raw_argv)
        TRANSLATE.load_glossary(args.glossary)
    except ValueError as exc:
        parser.error(str(exc))
    if args.video:
        if args.segment or args.segment_package or args.playlist:
            parser.error("--video cannot be combined with --segment, --segment-package, or --playlist")
        if _flag_was_passed(raw_argv, "--study-mode") and args.study_mode != "video":
            parser.error("--video requires --study-mode video (omit --study-mode or pass --study-mode video)")
        args.study_mode = "video"
        args.segment = [f"01={args.video}"]
    args.output_root = args.output_root.expanduser().resolve()
    state: PipelineState | None = None
    try:
        if args.render_only and not (args.segment or args.segment_package or args.playlist):
            args.lecture = normalize_lecture_id(
                args.lecture,
                study_mode=args.study_mode,
                video_source=None,
                lecture_explicit=_flag_was_passed(raw_argv, "--lecture"),
            )
            combined_dir = (
                args.combined_dir.expanduser().resolve()
                if args.combined_dir
                else args.output_root / f"{INGEST.safe_component(args.course)}-{args.lecture}-study"
            )
            manifest_path = combined_dir / "manifest.json"
            if not manifest_path.exists():
                raise RuntimeError(f"--render-only requires an existing prepared package at {combined_dir}")
            manifest = read_json(manifest_path)
            _, protected = render_cached_analysis(args, combined_dir, manifest)
            if args.vault:
                exit_code = VAULT.build_package(
                    combined_dir,
                    args.vault.expanduser().resolve(),
                    args.course,
                    args.lecture,
                    None,
                    overwrite_article=args.overwrite_analysis,
                    tag_prefix=getattr(args, "tag_prefix", None) or VAULT.derive_tag_prefix(args.course),
                )
                if exit_code:
                    raise RuntimeError(f"Vault synchronization failed with exit code {exit_code}")
            print(
                json.dumps(
                    {
                        "schema_version": 1,
                        "package": str(combined_dir),
                        "segments": len(manifest.get("videos", [])),
                        "render_only": True,
                        "protected_existing_files": protected,
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 0
        specs = parse_segment_specs(args.segment)
        packages = parse_package_specs(args.segment_package)
        if args.playlist:
            if args.offline:
                raise RuntimeError(
                    "Offline mode forbids remote playlist discovery; pass --segment-package or cached --segment inputs"
                )
            discovered = discover_playlist_segments(
                args.playlist,
                args.lecture,
                args.proxy,
                args.cookies_from_browser,
                args.playlist_pattern,
            )
            by_label = {item.label: item for item in [*discovered, *specs]}
            specs = sorted(by_label.values(), key=lambda item: tuple(int(part) for part in item.label.split(".")))
        if packages:
            existing = {item.label for item in specs}
            for label, package in packages.items():
                if label not in existing:
                    if not valid_package(package):
                        raise RuntimeError(f"Invalid acquisition package for {label}: {package}")
                    source = str(read_json(package / "manifest.json")["video"].get("url") or package)
                    specs.append(SegmentSpec(label=label, source=source, package=package))
            specs.sort(key=lambda item: tuple(int(part) for part in item.label.split(".")))
        if not specs:
            parser.error("provide --video or at least one --segment, --segment-package, or --playlist")
        args.lecture = normalize_lecture_id(
            args.lecture,
            study_mode=args.study_mode,
            video_source=args.video or (specs[0].source if args.study_mode == "video" and specs else None),
            lecture_explicit=_flag_was_passed(raw_argv, "--lecture"),
        )
        combined_dir = (
            args.combined_dir.expanduser().resolve()
            if args.combined_dir
            else args.output_root / f"{INGEST.safe_component(args.course)}-{args.lecture}-study"
        )
        if args.render_only and (combined_dir / "manifest.json").exists() and (combined_dir / "analysis-input.md").exists():
            manifest = read_json(combined_dir / "manifest.json")
            _, protected = render_cached_analysis(args, combined_dir, manifest)
            if args.vault:
                exit_code = VAULT.build_package(
                    combined_dir,
                    args.vault.expanduser().resolve(),
                    args.course,
                    args.lecture,
                    None,
                    overwrite_article=args.overwrite_analysis,
                    tag_prefix=getattr(args, "tag_prefix", None) or VAULT.derive_tag_prefix(args.course),
                )
                if exit_code:
                    raise RuntimeError(f"Vault synchronization failed with exit code {exit_code}")
            print(
                json.dumps(
                    {
                        "schema_version": 1,
                        "package": str(combined_dir),
                        "segments": len(manifest.get("videos", [])),
                        "render_only": True,
                        "protected_existing_files": protected,
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 0
        state = PipelineState(combined_dir / "pipeline-manifest.json", pipeline_signature(args, specs))
        state.mark("acquisition", "running")
        resolved = resolve_packages(args, specs)
        state.mark(
            "acquisition",
            "complete",
            packages={item.label: str(package) for item, package, _ in resolved},
        )
        state.mark("translation", "running")
        bilingual = translate_packages(args, resolved, combined_dir)
        state.mark("translation", "complete", cues=sum(len(value) for value in bilingual.values()))
        state.mark("preparation", "running")
        events, chunks, manifest = write_combined_package(args, combined_dir, resolved, bilingual)
        state.mark("preparation", "complete", events=len(events), chunks=len(chunks))
        if args.prepare_only:
            state.mark("analysis", "skipped", reason="prepare-only")
        elif args.render_only:
            _, protected = render_cached_analysis(args, combined_dir, manifest)
            state.mark("analysis", "complete", mode="render-only", protected_existing_files=protected)
        else:
            state.mark("analysis", "running")
            _, protected = analyze_course(args, combined_dir, chunks, manifest)
            state.mark("analysis", "complete", protected_existing_files=protected)
        if args.vault:
            if args.prepare_only:
                state.mark("vault", "skipped", reason="analysis artifacts are not available in prepare-only mode")
            else:
                exit_code = VAULT.build_package(
                    combined_dir,
                    args.vault.expanduser().resolve(),
                    args.course,
                    args.lecture,
                    None,
                    overwrite_article=args.overwrite_analysis,
                    tag_prefix=getattr(args, "tag_prefix", None) or VAULT.derive_tag_prefix(args.course),
                )
                if exit_code:
                    raise RuntimeError(f"Vault synchronization failed with exit code {exit_code}")
                state.mark("vault", "complete", path=str(args.vault.expanduser().resolve()))
        print(
            json.dumps(
                {
                    "schema_version": 1,
                    "package": str(combined_dir),
                    "segments": len(resolved),
                    "events": len(events),
                    "chunks": len(chunks),
                    "prepare_only": args.prepare_only,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0
    except SystemExit:
        raise
    except Exception as exc:
        if state is not None:
            for stage, details in state.payload.get("stages", {}).items():
                if details.get("status") == "running":
                    state.mark(stage, "failed", error=str(exc))
        log(str(exc))
        print(json.dumps({"schema_version": 1, "error": str(exc)}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
