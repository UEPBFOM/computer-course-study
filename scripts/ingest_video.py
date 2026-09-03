#!/usr/bin/env python3
"""Acquire timestamped transcripts and sampled frames for course-study skills."""

from __future__ import annotations

import argparse
import hashlib
import html
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path
from typing import Any, Iterable


SCHEMA_VERSION = 1
CAPTION_FORMAT_PRIORITY = ("json3", "vtt")


def log(message: str) -> None:
    print(f"[course-ingest] {message}", file=sys.stderr, flush=True)


def compact_space(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip()


def safe_component(value: str, limit: int = 64) -> str:
    value = re.sub(r"[<>:\"/\\|?*\x00-\x1f]", "-", value)
    value = re.sub(r"\s+", "-", value.strip()).strip(".-")
    value = re.sub(r"-+", "-", value)
    return (value or "course")[:limit].rstrip(".-")


def format_timestamp(seconds: float) -> str:
    seconds = max(0, int(round(seconds)))
    hours, remainder = divmod(seconds, 3600)
    minutes, secs = divmod(remainder, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


def parse_timestamp(value: str) -> float:
    parts = value.replace(",", ".").split(":")
    if len(parts) == 2:
        minutes, seconds = parts
        return float(minutes) * 60 + float(seconds)
    if len(parts) == 3:
        hours, minutes, seconds = parts
        return float(hours) * 3600 + float(minutes) * 60 + float(seconds)
    raise ValueError(f"Unsupported timestamp: {value}")


def clean_caption_text(value: str) -> str:
    value = re.sub(r"<[^>]+>", "", value)
    return compact_space(html.unescape(value).replace("\u200b", ""))


def dedupe_segments(segments: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for segment in segments:
        text = clean_caption_text(str(segment.get("text", "")))
        if not text:
            continue
        item = {
            "start": round(float(segment.get("start", 0.0)), 3),
            "end": round(float(segment.get("end", segment.get("start", 0.0))), 3),
            "text": text,
        }
        if result and result[-1]["text"] == item["text"]:
            result[-1]["end"] = max(result[-1]["end"], item["end"])
            continue
        result.append(item)
    return result


def parse_json3(payload: str) -> list[dict[str, Any]]:
    data = json.loads(payload)
    segments = []
    for event in data.get("events", []):
        text = "".join(part.get("utf8", "") for part in event.get("segs", []))
        start = float(event.get("tStartMs", 0)) / 1000
        duration = float(event.get("dDurationMs", 0)) / 1000
        segments.append({"start": start, "end": start + duration, "text": text})
    return dedupe_segments(segments)


def parse_vtt(payload: str) -> list[dict[str, Any]]:
    lines = payload.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    timing = re.compile(
        r"(?P<start>\d{1,2}:\d{2}(?::\d{2})?[.,]\d{3})\s+-->\s+"
        r"(?P<end>\d{1,2}:\d{2}(?::\d{2})?[.,]\d{3})"
    )
    segments: list[dict[str, Any]] = []
    index = 0
    while index < len(lines):
        match = timing.search(lines[index])
        if not match:
            index += 1
            continue
        index += 1
        text_lines = []
        while index < len(lines) and lines[index].strip():
            text_lines.append(lines[index].strip())
            index += 1
        segments.append(
            {
                "start": parse_timestamp(match.group("start")),
                "end": parse_timestamp(match.group("end")),
                "text": " ".join(text_lines),
            }
        )
    return dedupe_segments(segments)


def language_order(info: dict[str, Any], requested: str, available: Iterable[str]) -> list[str]:
    languages = list(available)
    if not languages:
        return []
    if requested != "auto":
        prefixes = [requested, requested.split("-")[0]]
    else:
        original = str(info.get("language") or "")
        prefixes = [original, original.split("-")[0] if original else "", "en", "zh"]
    ordered = []
    for prefix in prefixes:
        if not prefix:
            continue
        for language in languages:
            if language == prefix or language.startswith(prefix + "-"):
                if language not in ordered:
                    ordered.append(language)
    ordered.extend(language for language in languages if language not in ordered)
    return ordered


def best_caption_format(formats: list[dict[str, Any]]) -> dict[str, Any] | None:
    for extension in CAPTION_FORMAT_PRIORITY:
        for item in formats:
            if item.get("ext") == extension and item.get("url"):
                return item
    return next((item for item in formats if item.get("url")), None)


def pick_caption_track(
    info: dict[str, Any], requested: str
) -> tuple[str, str, dict[str, Any]] | None:
    manual = info.get("subtitles") or {}
    automatic = info.get("automatic_captions") or {}

    if requested != "auto":
        combined_languages = list(dict.fromkeys([*manual.keys(), *automatic.keys()]))
        preferred = language_order(info, requested, combined_languages)
        requested_matches = [
            language
            for language in preferred
            if language == requested or language.startswith(requested.split("-")[0] + "-")
        ]
        for language in requested_matches:
            for source, pool in (("caption", manual), ("auto_caption", automatic)):
                selected = best_caption_format(pool.get(language, []))
                if selected:
                    return source, language, selected

    for source, pool in (("caption", manual), ("auto_caption", automatic)):
        for language in language_order(info, requested, pool.keys()):
            selected = best_caption_format(pool.get(language, []))
            if selected:
                return source, language, selected
    return None


def fetch_caption(track: dict[str, Any], proxy: str | None = None) -> list[dict[str, Any]]:
    request = urllib.request.Request(
        str(track["url"]), headers={"User-Agent": "Mozilla/5.0 course-study/1.0"}
    )
    handlers = []
    if proxy:
        handlers.append(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
    opener = urllib.request.build_opener(*handlers)
    with opener.open(request, timeout=30) as response:
        payload = response.read().decode("utf-8", errors="replace")
    extension = str(track.get("ext") or "")
    if extension == "json3" or payload.lstrip().startswith("{"):
        return parse_json3(payload)
    return parse_vtt(payload)


def command_version(command: str, args: list[str]) -> str | None:
    path = shutil.which(command)
    if not path:
        return None
    try:
        result = subprocess.run(
            [path, *args], capture_output=True, text=True, timeout=15, check=False
        )
    except (OSError, subprocess.SubprocessError):
        return None
    output = (result.stdout or result.stderr).splitlines()
    return output[0].strip() if output else path


def environment_report() -> dict[str, Any]:
    packages: dict[str, str | None] = {}
    try:
        import yt_dlp

        packages["yt_dlp"] = getattr(yt_dlp.version, "__version__", "installed")
    except ImportError:
        packages["yt_dlp"] = None
    try:
        import faster_whisper

        packages["faster_whisper"] = getattr(faster_whisper, "__version__", "installed")
    except ImportError:
        packages["faster_whisper"] = None
    try:
        import whisper

        packages["openai_whisper"] = getattr(whisper, "__version__", "installed")
    except ImportError:
        packages["openai_whisper"] = None
    return {
        "python": sys.version.split()[0],
        "packages": packages,
        "commands": {
            "ffmpeg": command_version("ffmpeg", ["-version"]),
            "ffprobe": command_version("ffprobe", ["-version"]),
            "nvidia_smi": command_version("nvidia-smi", ["--query-gpu=name", "--format=csv,noheader"]),
        },
        "ready_for_captions": bool(packages["yt_dlp"]),
        "ready_for_transcription": bool(
            packages["yt_dlp"]
            and (packages["faster_whisper"] or packages["openai_whisper"])
        ),
        "ready_for_frames": bool(shutil.which("ffmpeg") and shutil.which("ffprobe")),
    }


def ydl_options(args: argparse.Namespace) -> dict[str, Any]:
    options: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "socket_timeout": args.socket_timeout,
        "retries": args.retries,
        "extractor_retries": args.retries,
        "fragment_retries": args.retries,
    }
    if args.proxy:
        options["proxy"] = args.proxy
    if args.cookies_from_browser:
        options["cookiesfrombrowser"] = (args.cookies_from_browser, None, None, None)
    return options


def extract_remote_info(source: str, args: argparse.Namespace) -> dict[str, Any]:
    try:
        import yt_dlp
    except ImportError as exc:
        raise RuntimeError("yt-dlp is missing; run scripts/setup.ps1") from exc
    with yt_dlp.YoutubeDL(ydl_options(args)) as ydl:
        info = ydl.extract_info(source, download=False)
    if not isinstance(info, dict):
        raise RuntimeError("yt-dlp returned no video metadata")
    return info


def ffprobe_duration(path: Path) -> float:
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        return 0.0
    result = subprocess.run(
        [
            ffprobe,
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(path),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    try:
        return float(result.stdout.strip())
    except ValueError:
        return 0.0


def local_info(path: Path) -> dict[str, Any]:
    return {
        "id": hashlib.sha256(str(path.resolve()).encode("utf-8")).hexdigest()[:12],
        "title": path.stem,
        "uploader": "local file",
        "duration": ffprobe_duration(path),
        "webpage_url": str(path.resolve()),
        "language": None,
        "subtitles": {},
        "automatic_captions": {},
    }


def find_download(directory: Path, stem: str) -> Path:
    candidates = [
        path
        for path in directory.glob(f"{stem}.*")
        if path.is_file() and path.suffix not in {".part", ".ytdl"}
    ]
    if not candidates:
        raise RuntimeError(f"yt-dlp did not create the expected {stem} file")
    return max(candidates, key=lambda item: item.stat().st_mtime)


def download_media(
    source: str, directory: Path, kind: str, args: argparse.Namespace
) -> Path:
    try:
        import yt_dlp
    except ImportError as exc:
        raise RuntimeError("yt-dlp is missing; run scripts/setup.ps1") from exc
    directory.mkdir(parents=True, exist_ok=True)
    options = ydl_options(args)
    options["outtmpl"] = str(directory / f"{kind}.%(ext)s")
    if kind == "audio":
        options["format"] = "bestaudio/best"
    else:
        options["format"] = "bestvideo[height<=720]/best[height<=720]/bestvideo/best"
    with yt_dlp.YoutubeDL(options) as ydl:
        ydl.download([source])
    return find_download(directory, kind)


def configure_huggingface_tls() -> None:
    """Use the Windows trust store without weakening certificate validation."""
    try:
        import ssl

        import httpx
        import truststore
        from huggingface_hub import set_client_factory
    except ImportError:
        return

    truststore.inject_into_ssl()

    def make_client() -> httpx.Client:
        context = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        return httpx.Client(verify=context, follow_redirects=True)

    set_client_factory(make_client)


def transcribe_openai_whisper(
    media_path: Path, model_name: str, language: str
) -> tuple[list[dict[str, Any]], str, dict[str, Any]]:
    try:
        import torch
        import whisper
    except ImportError as exc:
        raise RuntimeError(
            "Neither a downloadable faster-whisper model nor openai-whisper is available"
        ) from exc
    device = "cuda" if torch.cuda.is_available() else "cpu"
    language_hint = None if language == "auto" else language
    log(f"Loading official OpenAI Whisper model {model_name} on {device}")
    model = whisper.load_model(model_name, device=device)
    result = model.transcribe(
        str(media_path),
        language=language_hint,
        fp16=device == "cuda",
        condition_on_previous_text=True,
    )
    segments = dedupe_segments(
        {
            "start": segment.get("start", 0.0),
            "end": segment.get("end", 0.0),
            "text": segment.get("text", ""),
        }
        for segment in result.get("segments", [])
    )
    detected = str(result.get("language") or language_hint or "unknown")
    return segments, detected, {
        "engine": "openai-whisper",
        "model": model_name,
        "device": device,
    }


def transcribe_local(
    media_path: Path, model_name: str, language: str
) -> tuple[list[dict[str, Any]], str, dict[str, Any]]:
    try:
        from faster_whisper import WhisperModel
    except ImportError as exc:
        raise RuntimeError("faster-whisper is missing; run scripts/setup.ps1") from exc

    configure_huggingface_tls()
    language_hint = None if language == "auto" else language
    attempts = []
    if shutil.which("nvidia-smi"):
        attempts.append(("cuda", "float16"))
    attempts.append(("cpu", "int8"))
    last_error: Exception | None = None
    for device, compute_type in attempts:
        try:
            log(f"Loading Whisper model {model_name} on {device}/{compute_type}")
            model = WhisperModel(model_name, device=device, compute_type=compute_type)
            raw_segments, info = model.transcribe(
                str(media_path),
                language=language_hint,
                beam_size=5,
                vad_filter=True,
                condition_on_previous_text=True,
            )
            segments = dedupe_segments(
                {
                    "start": segment.start,
                    "end": segment.end,
                    "text": segment.text,
                }
                for segment in raw_segments
            )
            detected = str(getattr(info, "language", None) or language_hint or "unknown")
            details = {
                "engine": "faster-whisper",
                "model": model_name,
                "device": device,
                "compute_type": compute_type,
                "language_probability": getattr(info, "language_probability", None),
            }
            return segments, detected, details
        except Exception as exc:  # GPU runtime failures need a CPU fallback.
            last_error = exc
            log(f"Whisper {device} attempt failed: {exc}")
            error_text = str(exc)
            if "HfHub" in error_text or "locate the files on the Hub" in error_text:
                break
    log("Falling back to the official OpenAI Whisper model source")
    try:
        return transcribe_openai_whisper(media_path, model_name, language)
    except Exception as fallback_error:
        raise RuntimeError(
            f"Local Whisper transcription failed. faster-whisper: {last_error}; "
            f"openai-whisper: {fallback_error}"
        ) from fallback_error


def scene_change_times(video_path: Path, threshold: float) -> list[float]:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return []
    filter_value = f"select=gt(scene\\,{threshold}),showinfo"
    result = subprocess.run(
        [
            ffmpeg,
            "-hide_banner",
            "-loglevel",
            "info",
            "-i",
            str(video_path),
            "-an",
            "-vf",
            filter_value,
            "-vsync",
            "vfr",
            "-f",
            "null",
            os.devnull,
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    return sorted(
        {
            round(float(match), 3)
            for match in re.findall(r"pts_time:([0-9]+(?:\.[0-9]+)?)", result.stderr)
        }
    )


def choose_frame_times(duration: float, candidates: list[float], count: int) -> list[float]:
    if duration <= 0 or count <= 0:
        return []
    lower = min(3.0, duration * 0.05)
    upper = max(lower, duration - lower)
    valid = sorted({value for value in candidates if lower <= value <= upper})
    targets = [(index + 1) * duration / (count + 1) for index in range(count)]
    selected: list[float] = []
    unused = set(valid)
    for target in targets:
        if unused:
            nearest = min(unused, key=lambda value: abs(value - target))
            max_distance = max(30.0, duration / max(1, count))
            if abs(nearest - target) <= max_distance:
                selected.append(nearest)
                unused.remove(nearest)
                continue
        selected.append(min(upper, max(lower, target)))
    return sorted({round(value, 3) for value in selected})


def extract_frames(
    video_path: Path, output_dir: Path, duration: float, count: int, threshold: float
) -> list[dict[str, Any]]:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("ffmpeg is not available")
    output_dir.mkdir(parents=True, exist_ok=True)
    log("Scanning scene changes for frame candidates")
    candidates = scene_change_times(video_path, threshold)
    times = choose_frame_times(duration or ffprobe_duration(video_path), candidates, count)
    frames = []
    for index, seconds in enumerate(times, start=1):
        path = output_dir / f"frame-{index:03d}-{int(seconds):06d}s.jpg"
        result = subprocess.run(
            [
                ffmpeg,
                "-hide_banner",
                "-loglevel",
                "error",
                "-ss",
                f"{seconds:.3f}",
                "-i",
                str(video_path),
                "-frames:v",
                "1",
                "-vf",
                "scale=1280:-2:force_original_aspect_ratio=decrease",
                "-q:v",
                "2",
                "-y",
                str(path),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode == 0 and path.exists():
            reason = "scene_change" if any(abs(seconds - item) < 0.01 for item in candidates) else "timeline_coverage"
            frames.append(
                {
                    "seconds": seconds,
                    "timestamp": format_timestamp(seconds),
                    "path": str(path.resolve()),
                    "selection_reason": reason,
                }
            )
        else:
            log(f"Frame extraction failed at {seconds:.1f}s: {result.stderr.strip()}")
    return frames


def write_transcript(
    course_dir: Path,
    segments: list[dict[str, Any]],
    source: str,
    language: str,
) -> tuple[Path, Path]:
    json_path = course_dir / "transcript.json"
    markdown_path = course_dir / "transcript.md"
    payload = {
        "schema_version": SCHEMA_VERSION,
        "source": source,
        "language": language,
        "segments": segments,
    }
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    lines = [f"# Transcript\n", f"Source: `{source}`  ", f"Language: `{language}`\n"]
    lines.extend(f"[{format_timestamp(item['start'])}] {item['text']}" for item in segments)
    markdown_path.write_text("\n\n".join(lines) + "\n", encoding="utf-8")
    return json_path, markdown_path


def request_signature(args: argparse.Namespace) -> dict[str, Any]:
    return {
        "language": args.language,
        "force_whisper": args.force_whisper,
        "whisper_model": args.whisper_model,
        "frames": 0 if args.no_frames else args.frames,
        "scene_threshold": args.scene_threshold,
    }


def cached_manifest(course_dir: Path, signature: dict[str, Any]) -> dict[str, Any] | None:
    path = course_dir / "manifest.json"
    if not path.exists():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if payload.get("request") != signature:
        return None
    transcript_path = payload.get("artifacts", {}).get("transcript_json")
    if not transcript_path or not Path(transcript_path).exists():
        return None
    return payload


def acquire(args: argparse.Namespace) -> dict[str, Any]:
    supplied = Path(args.input).expanduser()
    is_local = supplied.exists() and supplied.is_file()
    source = str(supplied.resolve()) if is_local else args.input
    log("Reading video metadata")
    info = local_info(supplied) if is_local else extract_remote_info(source, args)
    video_id = safe_component(str(info.get("id") or hashlib.sha256(source.encode()).hexdigest()[:12]))
    title = compact_space(str(info.get("title") or video_id))
    course_dir = Path(args.output_dir).expanduser().resolve() / f"{safe_component(title, 56)}-{video_id}"
    course_dir.mkdir(parents=True, exist_ok=True)
    signature = request_signature(args)
    if not args.refresh:
        cached = cached_manifest(course_dir, signature)
        if cached:
            log(f"Using cached acquisition: {course_dir}")
            return cached

    media_dir = course_dir / ".media"
    transcript_source = ""
    transcript_language = args.language
    transcript_details: dict[str, Any] = {}
    segments: list[dict[str, Any]] = []
    downloaded_audio: Path | None = None
    downloaded_video: Path | None = None

    if not args.force_whisper and not is_local:
        selected = pick_caption_track(info, args.language)
        if selected:
            transcript_source, transcript_language, track = selected
            try:
                log(f"Fetching {transcript_source} track ({transcript_language})")
                segments = fetch_caption(track, args.proxy)
            except Exception as exc:
                log(f"Caption retrieval failed; falling back to Whisper: {exc}")

    if not segments:
        transcript_source = "whisper_local"
        if is_local:
            transcription_input = supplied.resolve()
        else:
            log("Downloading audio for local transcription")
            downloaded_audio = download_media(source, media_dir, "audio", args)
            transcription_input = downloaded_audio
        segments, transcript_language, transcript_details = transcribe_local(
            transcription_input, args.whisper_model, args.language
        )
    if not segments:
        raise RuntimeError("No transcript segments were produced")

    duration = float(info.get("duration") or 0.0)
    if duration <= 0 and segments:
        duration = max(float(item["end"]) for item in segments)
    transcript_json, transcript_markdown = write_transcript(
        course_dir, segments, transcript_source, transcript_language
    )

    frames: list[dict[str, Any]] = []
    frame_error: str | None = None
    if not args.no_frames and args.frames > 0:
        try:
            if is_local:
                frame_input = supplied.resolve()
            else:
                log("Downloading a video stream for visual evidence")
                downloaded_video = download_media(source, media_dir, "video", args)
                frame_input = downloaded_video
            frames = extract_frames(
                frame_input,
                course_dir / "frames",
                duration,
                args.frames,
                args.scene_threshold,
            )
        except Exception as exc:
            frame_error = str(exc)
            log(f"Visual evidence extraction skipped: {exc}")

    manifest = {
        "schema_version": SCHEMA_VERSION,
        "request": signature,
        "video": {
            "id": video_id,
            "title": title,
            "author": info.get("uploader") or info.get("channel") or "unknown",
            "duration_seconds": duration,
            "duration": format_timestamp(duration),
            "url": info.get("webpage_url") or source,
            "extractor": info.get("extractor_key") or ("local" if is_local else "unknown"),
        },
        "transcript": {
            "source": transcript_source,
            "language": transcript_language,
            "segment_count": len(segments),
            "details": transcript_details,
        },
        "visual_evidence": {
            "sampled_frame_count": len(frames),
            "sampling": "scene changes selected for timeline coverage",
            "error": frame_error,
            "frames": frames,
        },
        "artifacts": {
            "directory": str(course_dir),
            "transcript_json": str(transcript_json.resolve()),
            "transcript_markdown": str(transcript_markdown.resolve()),
            "manifest": str((course_dir / "manifest.json").resolve()),
        },
        "limitations": [
            "The transcript may contain recognition or caption errors.",
            "Frames are sampled visual evidence, not an exhaustive viewing of every frame.",
        ],
    }
    manifest_path = course_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    if not args.keep_media:
        for generated in (downloaded_audio, downloaded_video):
            if generated and generated.exists():
                generated.unlink()
        if media_dir.exists() and not any(media_dir.iterdir()):
            media_dir.rmdir()
    return manifest


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Acquire timestamped transcripts and visual samples for course-study notes."
    )
    parser.add_argument("input", nargs="?", help="Video URL or local media file")
    parser.add_argument("--output-dir", default="course-study", help="Package output root")
    parser.add_argument("--language", default="auto", help="Caption/Whisper language or auto")
    parser.add_argument("--whisper-model", default="small", help="faster-whisper model name")
    parser.add_argument("--force-whisper", action="store_true", help="Ignore available captions")
    parser.add_argument("--frames", type=int, default=18, help="Maximum sampled frames")
    parser.add_argument("--no-frames", action="store_true", help="Skip video download and frames")
    parser.add_argument("--scene-threshold", type=float, default=0.28, help="ffmpeg scene threshold")
    parser.add_argument(
        "--cookies-from-browser",
        choices=("chrome", "edge", "firefox"),
        help="Use browser cookies for a video the user can access",
    )
    parser.add_argument("--proxy", help="Proxy URL for yt-dlp, for example http://127.0.0.1:7890")
    parser.add_argument("--socket-timeout", type=int, default=20, help="Network timeout in seconds")
    parser.add_argument("--retries", type=int, default=1, help="yt-dlp network retries")
    parser.add_argument("--keep-media", action="store_true", help="Keep downloaded audio/video")
    parser.add_argument("--refresh", action="store_true", help="Ignore a compatible cache")
    parser.add_argument("--check", action="store_true", help="Print environment readiness")
    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    if args.check:
        print(json.dumps(environment_report(), ensure_ascii=False, indent=2))
        return 0
    if not args.input:
        parser.error("input is required unless --check is used")
    if args.frames < 0 or args.frames > 60:
        parser.error("--frames must be between 0 and 60")
    if not 0 < args.scene_threshold < 1:
        parser.error("--scene-threshold must be between 0 and 1")
    if args.socket_timeout < 5 or args.socket_timeout > 300:
        parser.error("--socket-timeout must be between 5 and 300")
    if args.retries < 0 or args.retries > 10:
        parser.error("--retries must be between 0 and 10")
    try:
        manifest = acquire(args)
    except Exception as exc:
        print(json.dumps({"schema_version": SCHEMA_VERSION, "error": str(exc)}, ensure_ascii=False))
        log(str(exc))
        return 1
    print(json.dumps(manifest, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
