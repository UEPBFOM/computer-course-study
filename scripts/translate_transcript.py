#!/usr/bin/env python3
"""Translate a timestamped transcript and emit original, Chinese, and bilingual subtitles."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import time
from pathlib import Path
from typing import Callable


TERMINAL_RE = re.compile(r"[.!?][\"')\]]?$")
SPEAKER_RE = re.compile(r"^[A-Z][A-Z .'-]{1,30}:\s")
TERM_REPLACEMENTS = {
    "摩尔法则": "摩尔定律",
    "阿姆达尔法则": "阿姆达尔定律",
    "安达尔定律": "阿姆达尔定律",
    "指令集体系结构": "指令集架构",
    "指令集结构": "指令集架构",
    "记忆层次": "存储层次",
    "内存层次结构": "存储层次",
    "局部原则": "局部性原理",
    "延时": "延迟",
    "吞吐率": "吞吐量",
    "地方和记忆等级原则": "局部性原理和存储层次",
    "地方原则": "局部性原理",
    "记忆等级": "存储层次",
    "数据层面并行": "数据级并行",
    "耐久和吞吐量": "延迟和吞吐量",
    "暂时性": "延迟",
    "多余的计算": "冗余计算",
    "组装器": "汇编器",
    "机器代码": "机器码",
}

SOURCE_GLOSSARY = [
    (re.compile(r"\binstruction set architecture\b", re.I), "指令集架构（ISA）"),
    (re.compile(r"\bassembly language\b", re.I), "汇编语言"),
    (re.compile(r"\bassembler\b", re.I), "汇编器"),
    (re.compile(r"\bmachine code\b|\bmachine language\b", re.I), "机器码"),
    (re.compile(r"\babstraction\b", re.I), "抽象"),
    (re.compile(r"\bMoore'?s law\b", re.I), "摩尔定律"),
    (re.compile(r"\bDennard scaling\b", re.I), "Dennard 缩放"),
    (re.compile(r"\bprinciple of locality\b|\blocality\b", re.I), "局部性（locality）"),
    (re.compile(r"\bmemory hierarchy\b", re.I), "存储层次"),
    (re.compile(r"\bdata-level parallelism\b", re.I), "数据级并行"),
    (re.compile(r"\bthread-level parallelism\b", re.I), "线程级并行"),
    (re.compile(r"\binstruction-level parallelism\b", re.I), "指令级并行"),
    (re.compile(r"\bpipelining\b|\bpipeline\b", re.I), "流水线"),
    (re.compile(r"\bAmdahl'?s law\b", re.I), "Amdahl 定律"),
    (re.compile(r"\blatency\b", re.I), "延迟（latency）"),
    (re.compile(r"\bthroughput\b", re.I), "吞吐量（throughput）"),
    (re.compile(r"\bdependability\b", re.I), "可依赖性（dependability）"),
    (re.compile(r"\bredundancy\b|\bredundant\b", re.I), "冗余（redundancy）"),
    (re.compile(r"\bRAID\b", re.I), "RAID"),
    (re.compile(r"\bECC(?: memory)?\b", re.I), "ECC 内存"),
    (re.compile(r"\bdomain-specific\b", re.I), "领域专用"),
    (re.compile(r"\bheterogeneous\b", re.I), "异构"),
    (re.compile(r"\bRISC-?V\b", re.I), "RISC-V"),
    (re.compile(r"\bbit flips?\b", re.I), "位翻转"),
]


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


def clock_time(seconds: float) -> str:
    whole = max(0, int(seconds))
    hours, rest = divmod(whole, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


def write_srt(path: Path, cues: list[dict], mode: str) -> None:
    lines: list[str] = []
    for index, cue in enumerate(cues, 1):
        if mode == "en":
            body = cue["text"]
        elif mode == "zh":
            body = cue["translation"]
        else:
            body = f'{cue["text"]}\n{cue["translation"]}'
        lines.extend([
            str(index),
            f'{srt_time(cue["start"])} --> {srt_time(cue["end"])}',
            body,
            "",
        ])
    path.write_text("\n".join(lines), encoding="utf-8-sig")


def write_markdown(path: Path, cues: list[dict], title: str, source_url: str | None) -> None:
    lines = [f"# {title}", "", f"共 {len(cues)} 个连续字幕块。中文是辅助翻译，原文是证据基准。", ""]
    for cue in cues:
        timestamp = clock_time(cue["start"])
        if source_url:
            separator = "&" if "?" in source_url else "?"
            stamp = f"[{timestamp}]({source_url}{separator}t={int(cue['start'])}s)"
        else:
            stamp = f"[{timestamp}]"
        lines.extend([f"## {stamp}", "", cue["text"], "", cue["translation"], ""])
    path.write_text("\n".join(lines), encoding="utf-8")


def normalize_terms(text: str) -> str:
    result = clean_text(text)
    for old, new in TERM_REPLACEMENTS.items():
        result = result.replace(old, new)
    return result


def enforce_glossary(source: str, translation: str) -> str:
    result = normalize_terms(translation)
    missing = []
    for pattern, canonical in SOURCE_GLOSSARY:
        if pattern.search(source) and canonical not in result:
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
    return lambda value: normalize_terms(translation.translate(value))


def translate_openai_compatible(texts: list[str], base_url: str, api_key: str, model: str) -> list[str]:
    import requests

    endpoint = base_url.rstrip("/")
    if not endpoint.endswith("/chat/completions"):
        endpoint += "/chat/completions"
    prompt = (
        "Translate each English computer-course subtitle into concise Simplified Chinese. "
        "Preserve technical terms and speaker names. Return only a JSON array of strings in identical order.\n\n"
        + json.dumps(texts, ensure_ascii=False)
    )
    response = requests.post(
        endpoint,
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        json={
            "model": model,
            "messages": [{"role": "user", "content": prompt}],
        },
        timeout=120,
    )
    response.raise_for_status()
    payload = response.json()
    content = payload["choices"][0]["message"]["content"].strip()
    match = re.search(r"\[[\s\S]*\]", content)
    if not match:
        raise RuntimeError("OpenAI-compatible provider did not return a JSON array.")
    translated = json.loads(match.group(0))
    if not isinstance(translated, list) or len(translated) != len(texts):
        raise RuntimeError("Translation response count did not match the request count.")
    return [normalize_terms(str(item)) for item in translated]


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
) -> tuple[list[dict], int]:
    cache = json.loads(cache_path.read_text(encoding="utf-8")) if cache_path.exists() else {}
    missing: list[tuple[int, str, str]] = []
    for index, cue in enumerate(cues):
        key = cache_key(cue["text"], provider, model)
        if key in cache:
            cue["translation"] = cache[key]
        else:
            missing.append((index, key, cue["text"]))

    translated_count = 0
    if provider == "argos":
        if missing and translator is None:
            raise RuntimeError("Argos translator is required for uncached cues")
        for position, (index, key, source) in enumerate(missing, 1):
            value = enforce_glossary(source, translator(source))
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
                    values = translate_openai_compatible([item[2] for item in batch], base_url, api_key, model)
                    for (index, key, source), value in zip(batch, values):
                        value = enforce_glossary(source, value)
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
    parser.add_argument("--install-model", action="store_true")
    parser.add_argument("--proxy")
    parser.add_argument("--base-url", help="OpenAI-compatible base URL, including /v1 when required")
    parser.add_argument("--api-key-env", default="OPENAI_API_KEY")
    parser.add_argument("--model", default="gpt-5-mini")
    parser.add_argument("--target-seconds", type=float, default=9.0)
    parser.add_argument("--max-seconds", type=float, default=12.0)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if args.proxy:
        os.environ["HTTP_PROXY"] = args.proxy
        os.environ["HTTPS_PROXY"] = args.proxy
    payload = json.loads(args.transcript_json.read_text(encoding="utf-8-sig"))
    cues = merge_segments(payload["segments"], args.target_seconds, args.max_seconds)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    cache_path = args.output_dir / f"{args.prefix}-translation-cache.json"

    translator = None
    api_key = None
    model_key = args.model
    if args.provider == "argos":
        translator = find_argos_translation(args.install_model)
        model_key = "en-zh"
    else:
        if not args.base_url:
            raise SystemExit("--base-url is required for openai-compatible translation")
        api_key = os.environ.get(args.api_key_env)
        if not api_key:
            raise SystemExit(f"Environment variable {args.api_key_env} is empty")

    cues, translated_count = translate_cues(
        cues, cache_path, args.provider, model_key, translator, args.base_url, api_key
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
