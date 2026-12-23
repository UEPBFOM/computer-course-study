#!/usr/bin/env python3
"""Translate a timestamped transcript and emit original, Chinese, and bilingual subtitles."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import time
import urllib.request
from pathlib import Path
from typing import Callable, Iterable, NamedTuple

from .common import build_url_opener, clock_time, read_json, timestamp_link, write_json
from .profile import SKILL_PROFILES

CJK_RE = re.compile(r"[\u4e00-\u9fff]")
KANA_RE = re.compile(r"[\u3040-\u30ff]")
HANGUL_RE = re.compile(r"[\uac00-\ud7af]")


def is_predominantly_chinese(texts: Iterable[str]) -> bool:
    """Return True when the text is mostly Chinese (and not Japanese/Korean sharing Kanji)."""
    joined = "".join(re.sub(r"\s+", "", item) for item in texts if item)
    if not joined:
        return False
    if len(KANA_RE.findall(joined)) / len(joined) >= 0.05:
        return False
    if len(HANGUL_RE.findall(joined)) / len(joined) >= 0.05:
        return False
    cjk_count = len(CJK_RE.findall(joined))
    return cjk_count >= 4 and (cjk_count / len(joined)) >= 0.30


def should_skip_translation(mode: str, cues: list[dict]) -> bool:
    if mode == "none":
        return True
    if mode == "translate":
        return False
    return is_predominantly_chinese(cue.get("text", "") for cue in cues)


def passthrough_cues(cues: list[dict]) -> list[dict]:
    """Copy source text into translation without touching any translation cache."""
    for cue in cues:
        cue["translation"] = clean_text(cue.get("text", ""))
    return cues


TERMINAL_RE = re.compile(r"[.!?][\"')\]]?$")
SPEAKER_RE = re.compile(r"^[A-Z][A-Z .'-]{1,30}:\s")
GLOSSARY_DIR = SKILL_PROFILES / "_glossaries"


class Glossary(NamedTuple):
    """Course terminology: Chinese output fixes plus English-term -> canonical Chinese pairs."""

    replacements: tuple[tuple[str, str], ...] = ()
    terms: tuple[tuple[re.Pattern[str], str], ...] = ()


EMPTY_GLOSSARY = Glossary()


def resolve_glossary_path(value: str | Path) -> Path:
    """A bare name such as 'computer-architecture' means profiles/_glossaries/<name>.json in this skill."""
    text = str(value)
    if not text.lower().endswith(".json") and "/" not in text and "\\" not in text:
        return GLOSSARY_DIR / f"{text}.json"
    return Path(text).expanduser()


def load_glossary(value: str | Path | None) -> Glossary:
    """Load a glossary JSON; no value means no course-specific terminology."""
    if not value:
        return EMPTY_GLOSSARY
    path = resolve_glossary_path(value)
    if not path.is_file():
        bundled = ", ".join(sorted(item.stem for item in GLOSSARY_DIR.glob("*.json"))) or "none"
        raise ValueError(f"Glossary not found: {path} (bundled glossaries: {bundled})")
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    replacements = data.get("replacements", {})
    terms = data.get("terms", [])
    if not isinstance(replacements, dict) or not isinstance(terms, list):
        raise ValueError(f"{path}: 'replacements' must be an object and 'terms' a list")
    compiled = []
    for index, item in enumerate(terms):
        if not isinstance(item, dict) or not item.get("source") or not item.get("target"):
            raise ValueError(f"{path}: terms[{index}] needs non-empty 'source' and 'target'")
        try:
            compiled.append((re.compile(item["source"], re.I), str(item["target"])))
        except re.error as exc:
            raise ValueError(f"{path}: terms[{index}] has an invalid regex: {exc}") from exc
    return Glossary(tuple((str(old), str(new)) for old, new in replacements.items()), tuple(compiled))


def clean_text(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip()


def merge_segments(segments: list[dict], target_seconds: float = 9.0, max_seconds: float = 12.0) -> list[dict]:
    """Merge caption fragments without changing their total text order."""
    merged: list[dict] = []
    current: dict | None = None
    for raw in segments:
        text = clean_text(str(raw.get("text", "")))
        if not text:
            continue
        start = float(raw["start"])
        end = max(start + 0.05, float(raw.get("end", start + 0.05)))
        if current is None:
            current = {"start": start, "end": end, "parts": [text]}
            continue

        duration_if_added = end - current["start"]
        gap = start - current["end"]
        speaker_change = bool(SPEAKER_RE.match(text))
        current_duration = current["end"] - current["start"]
        should_break = (
            gap > 1.75
            or duration_if_added > max_seconds
            or (speaker_change and current_duration >= 3.0)
            or (current_duration >= target_seconds and TERMINAL_RE.search(current["parts"][-1]))
        )
        if should_break:
            merged.append({
                "start": current["start"],
                "end": current["end"],
                "text": clean_text(" ".join(current["parts"])),
            })
            current = {"start": start, "end": end, "parts": [text]}
        else:
            current["parts"].append(text)
            current["end"] = max(current["end"], end)

    if current:
        merged.append({
            "start": current["start"],
            "end": current["end"],
            "text": clean_text(" ".join(current["parts"])),
        })
    return merged


def srt_time(seconds: float) -> str:
    milliseconds = max(0, round(seconds * 1000))
    hours, milliseconds = divmod(milliseconds, 3_600_000)
    minutes, milliseconds = divmod(milliseconds, 60_000)
    secs, milliseconds = divmod(milliseconds, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{milliseconds:03d}"


def write_srt(path: Path, cues: list[dict], mode: str) -> None:
    lines: list[str] = []
    for index, cue in enumerate(cues, 1):
        if mode == "en":
            body = cue["text"]
        elif mode == "zh":
            body = cue["translation"]
        else:
            body = (
                cue["text"]
                if cue["translation"].strip() == cue["text"].strip()
                else f'{cue["text"]}\n{cue["translation"]}'
            )
        lines.extend([
            str(index),
            f'{srt_time(cue["start"])} --> {srt_time(cue["end"])}',
            body,
            "",
        ])
    path.write_text("\n".join(lines), encoding="utf-8-sig")


def write_markdown(path: Path, cues: list[dict], title: str, source_url: str | None) -> None:
    single_lang = all(cue["translation"].strip() == cue["text"].strip() for cue in cues)
    header_note = (
        f"共 {len(cues)} 个连续字幕块。保留原语言字幕作为证据基准。"
        if single_lang
        else f"共 {len(cues)} 个连续字幕块。中文是辅助翻译，原文是证据基准。"
    )
    lines = [f"# {title}", "", header_note, ""]
    for cue in cues:
        stamp = timestamp_link(cue["start"], source_url)
        if cue["translation"].strip() == cue["text"].strip():
            lines.extend([f"## {stamp}", "", cue["text"], ""])
        else:
            lines.extend([f"## {stamp}", "", cue["text"], "", cue["translation"], ""])
    path.write_text("\n".join(lines), encoding="utf-8")


def normalize_terms(text: str, glossary: Glossary = EMPTY_GLOSSARY) -> str:
    result = clean_text(text)
    for old, new in glossary.replacements:
        result = result.replace(old, new)
    return result


def enforce_glossary(source: str, translation: str, glossary: Glossary = EMPTY_GLOSSARY) -> str:
    """Normalize terms; annotate a translated term once in place, append only terms that are truly absent.

    Idempotent, so it is safe to re-apply to cached translations.
    """
    result = normalize_terms(translation, glossary)
    missing = []
    for pattern, canonical in glossary.terms:
        if not pattern.search(source) or canonical in result:
            continue
        core = canonical.split("（", 1)[0].strip()
        if core and core != canonical and core in result:
            result = result.replace(core, canonical, 1)
        elif core not in result:
            missing.append(canonical)
    if missing:
        result += "【术语：" + "；".join(dict.fromkeys(missing)) + "】"
    return result


def find_argos_translation(install_model: bool, model_file: str | Path | None = None):
    """Use the installed en->zh package, else install a local .argosmodel, else download.

    model_file defaults to $ARGOS_MODEL_FILE, so one shared offline copy serves every
    course instead of each workspace keeping (or re-splitting) its own download.
    """
    try:
        import argostranslate.package as package
        import argostranslate.translate as translate
    except ImportError as exc:
        raise RuntimeError("Argos Translate is not installed. Run scripts/setup.ps1 first.") from exc

    def resolve():
        installed = translate.get_installed_languages()
        source = next((item for item in installed if item.code == "en"), None)
        target = next((item for item in installed if item.code == "zh"), None)
        if source and target:
            try:
                return source.get_translation(target)
            except Exception:
                return None
        return None

    translation = resolve()
    model_file = model_file or os.environ.get("ARGOS_MODEL_FILE")
    if translation is None and model_file and Path(model_file).is_file():
        package.install_from_path(Path(model_file))
        translation = resolve()
    if translation is None and install_model:
        package.update_package_index()
        available = package.get_available_packages()
        candidate = next((item for item in available if item.from_code == "en" and item.to_code == "zh"), None)
        if candidate is None:
            raise RuntimeError("No Argos en -> zh package is available in the package index.")
        package.install_from_path(candidate.download())
        translation = resolve()
    if translation is None:
        raise RuntimeError("Argos en -> zh model is missing. Re-run with --install-model.")
    return lambda value: clean_text(translation.translate(value))


def translate_openai_compatible(
    texts: list[str],
    base_url: str,
    api_key: str,
    model: str,
    proxy: str | None = None,
) -> list[str]:
    endpoint = base_url.rstrip("/")
    if not endpoint.endswith("/chat/completions"):
        endpoint += "/chat/completions"
    prompt = (
        "Translate each English computer-course subtitle into concise Simplified Chinese. "
        "Preserve technical terms and speaker names. Return only a JSON array of strings in identical order.\n\n"
        + json.dumps(texts, ensure_ascii=False)
    )
    request = urllib.request.Request(
        endpoint,
        data=json.dumps(
            {
                "model": model,
                "messages": [{"role": "user", "content": prompt}],
            },
            ensure_ascii=False,
        ).encode("utf-8"),
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        method="POST",
    )
    opener = build_url_opener(proxy)
    with opener.open(request, timeout=120) as response:
        payload = json.loads(response.read().decode("utf-8"))
    content = payload["choices"][0]["message"]["content"].strip()
    match = re.search(r"\[[\s\S]*\]", content)
    if not match:
        raise RuntimeError("OpenAI-compatible provider did not return a JSON array.")
    translated = json.loads(match.group(0))
    if not isinstance(translated, list) or len(translated) != len(texts):
        raise RuntimeError("Translation response count did not match the request count.")
    return [clean_text(str(item)) for item in translated]


def cache_key(text: str, provider: str, model: str) -> str:
    raw = f"v3\0{provider}\0{model}\0{clean_text(text)}".encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def translate_cues(
    cues: list[dict],
    cache_path: Path,
    provider: str,
    model: str,
    translator: Callable[[str], str] | None,
    base_url: str | None,
    api_key: str | None,
    glossary: Glossary = EMPTY_GLOSSARY,
    proxy: str | None = None,
) -> tuple[list[dict], int]:
    cache = read_json(cache_path) if cache_path.exists() else {}
    missing: list[tuple[int, str, str]] = []
    for index, cue in enumerate(cues):
        key = cache_key(cue["text"], provider, model)
        if key in cache:
            # The cache holds glossary-processed text; re-applying is a no-op unless the glossary gained terms.
            cue["translation"] = enforce_glossary(cue["text"], cache[key], glossary)
        else:
            missing.append((index, key, cue["text"]))

    translated_count = 0
    if provider == "argos":
        if missing and translator is None:
            raise RuntimeError("Argos translator is required for uncached cues")
        for position, (index, key, source) in enumerate(missing, 1):
            value = enforce_glossary(source, translator(source), glossary)
            cues[index]["translation"] = value
            cache[key] = value
            translated_count += 1
            if position % 25 == 0:
                cache_path.write_text(json.dumps(cache, ensure_ascii=False, indent=2), encoding="utf-8")
                print(f"Translated {position}/{len(missing)} uncached cues")
    else:
        if missing and (not base_url or not api_key):
            raise RuntimeError("Base URL and API key are required for uncached provider cues")
        batch_size = 20
        for offset in range(0, len(missing), batch_size):
            batch = missing[offset:offset + batch_size]
            last_error: Exception | None = None
            for attempt in range(3):
                try:
                    values = translate_openai_compatible(
                        [item[2] for item in batch], base_url, api_key, model, proxy=proxy
                    )
                    for (index, key, source), value in zip(batch, values):
                        value = enforce_glossary(source, value, glossary)
                        cues[index]["translation"] = value
                        cache[key] = value
                        translated_count += 1
                    last_error = None
                    break
                except Exception as exc:
                    last_error = exc
                    time.sleep(2 ** attempt)
            if last_error:
                raise last_error
            cache_path.write_text(json.dumps(cache, ensure_ascii=False, indent=2), encoding="utf-8")
            print(f"Translated {min(offset + batch_size, len(missing))}/{len(missing)} uncached cues")

    cache_path.write_text(json.dumps(cache, ensure_ascii=False, indent=2), encoding="utf-8")
    return cues, translated_count


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("transcript_json", type=Path)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--prefix", default="transcript")
    parser.add_argument("--title", default="Bilingual transcript")
    parser.add_argument("--source-url")
    parser.add_argument("--provider", choices=("argos", "openai-compatible"), default="argos")
    parser.add_argument(
        "--mode",
        choices=("auto", "translate", "none"),
        default="auto",
        help="auto skips translation when captions are already predominantly Chinese",
    )
    parser.add_argument("--install-model", action="store_true")
    parser.add_argument("--argos-model-file", type=Path, help="Local .argosmodel path (overrides ARGOS_MODEL_FILE)")
    parser.add_argument("--proxy")
    parser.add_argument("--base-url", help="OpenAI-compatible base URL, including /v1 when required")
    parser.add_argument("--api-key-env", default="OPENAI_API_KEY")
    parser.add_argument("--model", default="gpt-5-mini")
    parser.add_argument("--target-seconds", type=float, default=9.0)
    parser.add_argument("--max-seconds", type=float, default=12.0)
    parser.add_argument(
        "--glossary",
        help="course terminology JSON, or a bundled name such as computer-architecture; default: none",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        glossary = load_glossary(args.glossary)
    except ValueError as exc:
        raise SystemExit(str(exc))
    payload = read_json(args.transcript_json)
    cues = merge_segments(payload["segments"], args.target_seconds, args.max_seconds)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    cache_path = args.output_dir / f"{args.prefix}-translation-cache.json"

    if should_skip_translation(args.mode, cues):
        passthrough_cues(cues)
        translated_count = 0
    else:
        translator = None
        api_key = None
        model_key = args.model
        if args.provider == "argos":
            translator = find_argos_translation(args.install_model, args.argos_model_file)
            model_key = "en-zh"
        else:
            if not args.base_url:
                raise SystemExit("--base-url is required for openai-compatible translation")
            api_key = os.environ.get(args.api_key_env)
            if not api_key:
                raise SystemExit(f"Environment variable {args.api_key_env} is empty")

        cues, translated_count = translate_cues(
            cues, cache_path, args.provider, model_key, translator, args.base_url, api_key, glossary, proxy=args.proxy
        )
    write_srt(args.output_dir / f"{args.prefix}-en.srt", cues, "en")
    write_srt(args.output_dir / f"{args.prefix}-zh.srt", cues, "zh")
    write_srt(args.output_dir / f"{args.prefix}-bilingual.srt", cues, "bilingual")
    write_markdown(
        args.output_dir / f"{args.prefix}-bilingual.md", cues, args.title, args.source_url
    )
    (args.output_dir / f"{args.prefix}-bilingual.json").write_text(
        json.dumps({"schema_version": 1, "cues": cues}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"Wrote {len(cues)} cues; translated {translated_count} uncached cues to {args.output_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
