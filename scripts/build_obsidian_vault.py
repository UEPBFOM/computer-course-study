#!/usr/bin/env python3
"""Build or update an Obsidian course vault from a study package."""

from __future__ import annotations

import argparse
import json
import re
import shutil
from pathlib import Path


# Obsidian tag namespace; callers set it per course (main() derives it from --course).
TAG_PREFIX = "cs61c"
OCCURRENCES_START = "<!-- occurrences:start -->"
OCCURRENCES_END = "<!-- occurrences:end -->"
INVALID_FILENAME = re.compile(r'[<>:"/\\|?*]')
WIKI_LINK_RE = re.compile(r"(?<!!)\[\[([^\]]+)\]\]")
OBSIDIAN_EMBED_RE = re.compile(r"!\[\[([^\]]+)\]\]")
IMAGE_LINK_RE = re.compile(r"!\[[^\]]*\]\(([^)]+)\)")


def safe_filename(value: str) -> str:
    cleaned = INVALID_FILENAME.sub("-", value).strip().rstrip(".")
    return cleaned or "Untitled"


def clock_time(seconds: float) -> str:
    whole = max(0, int(seconds))
    hours, rest = divmod(whole, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


def timestamp_link(seconds: float, source_url: str | None) -> str:
    stamp = clock_time(seconds)
    if not source_url:
        return f"[{stamp}]"
    separator = "&" if "?" in source_url else "?"
    return f"[{stamp}]({source_url}{separator}t={int(seconds)}s)"


def concept_path(term: str) -> str:
    return f"concepts/{safe_filename(term)}"


def concept_link(concept: dict) -> str:
    return f'[[{concept_path(concept["term"])}|{concept["term"]}]]'


def concept_evidence_links(concept: dict, source_url: str | None) -> list[str]:
    evidence = concept.get("evidence", [])
    if evidence:
        links: list[str] = []
        for item in evidence:
            seconds = float(item["seconds"])
            url = item.get("url")
            if not url and item.get("video_id"):
                url = f'https://www.youtube.com/watch?v={item["video_id"]}'
            label = item.get("segment")
            link = timestamp_link(seconds, url)
            links.append(f"{label} {link}" if label else link)
        return links
    return [timestamp_link(float(item), source_url) for item in concept.get("evidence_seconds", [])]


def extract_occurrences(existing: str) -> list[str]:
    if OCCURRENCES_START not in existing or OCCURRENCES_END not in existing:
        return []
    body = existing.split(OCCURRENCES_START, 1)[1].split(OCCURRENCES_END, 1)[0]
    return [line for line in body.splitlines() if line.strip().startswith("-")]


def render_concept_note(
    concept: dict,
    by_id: dict[str, dict],
    used_by: dict[str, list[str]],
    lecture: str,
    source_url: str | None,
    existing: str = "",
    lecture_artifact: str = "notes",
) -> str:
    prerequisites = [by_id[item] for item in concept.get("prerequisite_ids", []) if item in by_id]
    dependents = [by_id[item] for item in used_by.get(concept["id"], []) if item in by_id]
    aliases = [concept["term"]]
    if "(" in concept["term"]:
        aliases.append(concept["term"].split("(", 1)[0].strip())
    occurrence = (
        f'- [[lectures/{lecture}/{lecture}-{lecture_artifact}|{lecture}]]: '
        + ", ".join(concept_evidence_links(concept, source_url))
    )
    occurrences = extract_occurrences(existing)
    lecture_prefix = f'- [[lectures/{lecture}/'
    occurrences = [item for item in occurrences if not item.startswith(lecture_prefix)]
    occurrences.append(occurrence)

    lines = [
        "---",
        f'concept_id: "{concept["id"]}"',
        "aliases:",
        *[f'  - "{item}"' for item in aliases],
        "tags:",
        f"  - {TAG_PREFIX}/concept",
        f'status: "{concept.get("status", "new")}"',
        "---",
        "",
        f'# {concept["term"]}',
        "",
        "## 一句话定义",
        "",
        concept["brief_definition"],
        "",
        "## 为什么重要",
        "",
        concept.get("why_it_matters", "它是理解本课程后续系统取舍的一个连接点。"),
        "",
        "## 工作机制",
        "",
        concept.get("mechanism", "结合下方课程证据和相关概念继续补充。"),
        "",
        "## 类比与边界",
        "",
        concept.get("analogy", "类比待补充；不能用类比替代精确的接口、状态和时序定义。"),
        "",
        "## 常见误区",
        "",
        concept.get("misconception", "不要把术语名称当成机制解释；应能说明输入、状态变化、输出和适用条件。"),
        "",
        "## 在系统中的位置",
        "",
        "这是一个跨 lecture 复用的稳定概念节点。下方关系表示课程中的先修或依赖，不代表所有可能的学术关系。",
        "",
        "## 先修概念",
        "",
        *( [f"- {concept_link(item)}" for item in prerequisites] if prerequisites else ["- 无显式先修节点"] ),
        "",
        "## 被这些概念使用",
        "",
        *( [f"- {concept_link(item)}" for item in dependents] if dependents else ["- 当前课程图中暂无下游节点"] ),
        "",
        "## 课程出现位置",
        "",
        OCCURRENCES_START,
        *occurrences,
        OCCURRENCES_END,
        "",
        "## 主动回忆",
        "",
        f"- 不看定义，用自己的话解释 {concept['term']} 解决了什么问题。",
        f"- 它与上游概念的关系是什么？在哪种条件下它不再适用？",
        "",
        "## 我的补充",
        "",
        "- ",
        "",
    ]
    return "\n".join(lines)


def add_lecture_frontmatter(
    notes: str,
    lecture: str,
    concepts: list[dict],
    article_available: bool = False,
) -> str:
    navigation = "\n".join(f"- {concept_link(item)}" for item in concepts)
    article_link = (
        f"[[lectures/{lecture}/{lecture}-lecture-article|阅读代听课长文]] · "
        if article_available
        else ""
    )
    header = "\n".join([
        "---",
        f'lecture_id: "{lecture}"',
        "tags:",
        f"  - {TAG_PREFIX}/lecture",
        "---",
        "",
        f"> {article_link}[[00-Course-Map|课程地图]] · [[indexes/Concept Index|概念索引]] · [[indexes/Lecture Index|讲次索引]]",
        "",
        "## 概念导航",
        "",
        navigation,
        "",
    ])
    return header + notes.replace("](frames/", "](assets/frames/")


def choose_cue(cues: list[dict], seconds: float) -> int:
    for index, cue in enumerate(cues):
        if float(cue["start"]) <= seconds <= float(cue["end"]):
            return index
    return min(range(len(cues)), key=lambda index: abs(float(cues[index]["start"]) - seconds))


def render_visual_context(
    manifest: dict,
    cues: list[dict],
    descriptions: dict,
    by_id: dict[str, dict],
    lecture: str,
    frame_subdirectory: str = "",
) -> str:
    source_url = manifest.get("video", {}).get("url")
    lines = [
        f"# {lecture} 关键帧与字幕上下文",
        "",
        "> 画面来自场景采样，不代表逐帧观看。原文是证据基准；中文是辅助翻译；“辅助推断”不会冒充讲师原意。",
        "",
    ]
    frames = manifest.get("visual_evidence", {}).get("frames", [])
    for number, frame in enumerate(frames, 1):
        filename = Path(frame["path"]).name
        relative_frame = f"{frame_subdirectory}/{filename}" if frame_subdirectory else filename
        descriptor = descriptions.get(filename, {})
        seconds = float(frame["seconds"])
        cue_index = choose_cue(cues, seconds)
        cue = cues[cue_index]
        before = cues[max(0, cue_index - 1)]
        after = cues[min(len(cues) - 1, cue_index + 1)]
        concept_links = [
            concept_link(by_id[item]) for item in descriptor.get("concept_ids", []) if item in by_id
        ]
        value = descriptor.get("learning_value", "support")
        lines.extend([
            f"## {number:02d}. {clock_time(seconds)} · {value}",
            "",
            f"![[lectures/{lecture}/assets/frames/{relative_frame}]]",
            "",
            f"- **来源时间**：{timestamp_link(seconds, source_url)}",
            f"- **画面可见内容**：{descriptor.get('visible', '未提供人工画面说明。')}",
            f"- **对应原文字幕**：{cue['text']}",
            f"- **对应中文字幕**：{cue['translation']}",
            f"- **前文**（{clock_time(before['start'])}）：{before['text']} / {before['translation']}",
            f"- **后文**（{clock_time(after['start'])}）：{after['text']} / {after['translation']}",
            f"- **为什么重要**：{descriptor.get('why', '该帧用于恢复视频当时的视觉上下文。')}",
            f"- **辅助推断**：{descriptor.get('inference', '无。')}",
            f"- **关联概念**：{' · '.join(concept_links) if concept_links else '无'}",
            "",
        ])
    return "\n".join(lines)


def write_indexes(vault: Path, course: str, lecture: str, concepts: list[dict], manifest: dict) -> None:
    indexes = vault / "indexes"
    indexes.mkdir(parents=True, exist_ok=True)
    lecture_index = indexes / "Lecture Index.md"
    existing = lecture_index.read_text(encoding="utf-8") if lecture_index.exists() else f"# {course} Lecture Index\n\n"
    article_path = vault / "lectures" / lecture / f"{lecture}-lecture-article.md"
    article_link = (
        f"[[lectures/{lecture}/{lecture}-lecture-article|{lecture} 代听课长文]] · "
        if article_path.exists()
        else ""
    )
    entry = (
        f"- {article_link}[[lectures/{lecture}/{lecture}-notes|提纲与复习]] · "
        f"[[lectures/{lecture}/{lecture}-review|主动回忆]] · "
        f"[[lectures/{lecture}/{lecture}-visual-context|关键帧]]"
    )
    rows = [line for line in existing.splitlines() if line.strip() and not line.startswith("#") and not line.startswith(f"- [[lectures/{lecture}/")]
    lecture_index.write_text(f"# {course} Lecture Index\n\n" + "\n".join([*rows, entry]) + "\n", encoding="utf-8")

    concept_index = indexes / "Concept Index.md"
    existing_concepts = concept_index.read_text(encoding="utf-8") if concept_index.exists() else ""
    current_paths = {concept_path(item["term"]) for item in concepts}
    preserved_concepts = [
        line
        for line in existing_concepts.splitlines()
        if line.startswith("- [[") and not any(f"[[{path}|" in line for path in current_paths)
    ]
    concept_lines = [*preserved_concepts, *[f"- {concept_link(item)}：{item['brief_definition']}" for item in concepts]]
    (indexes / "Concept Index.md").write_text(
        f"# {course} Concept Index\n\n" + "\n".join(concept_lines) + "\n",
        encoding="utf-8",
    )

    source_url = manifest.get("video", {}).get("url")
    source_urls = [
        item["url"]
        for item in manifest.get("videos", [])
        if isinstance(item, dict) and item.get("url")
    ]
    if source_url and source_url not in source_urls:
        source_urls.insert(0, source_url)
    roots = [item for item in concepts if not item.get("prerequisite_ids")]
    lecture_entries: list[str] = []
    for lecture_dir in sorted((vault / "lectures").glob("lec*")):
        lecture_id = lecture_dir.name
        article = lecture_dir / f"{lecture_id}-lecture-article.md"
        notes = lecture_dir / f"{lecture_id}-notes.md"
        if article.exists():
            lecture_entries.append(
                f"- [[lectures/{lecture_id}/{lecture_id}-lecture-article|{lecture_id} 代听课长文]]"
            )
        elif notes.exists():
            lecture_entries.append(f"- [[lectures/{lecture_id}/{lecture_id}-notes|{lecture_id} 主笔记]]")

    existing_map_path = vault / "00-Course-Map.md"
    existing_map = existing_map_path.read_text(encoding="utf-8") if existing_map_path.exists() else ""
    existing_root_rows: list[str] = []
    root_match = re.search(r"## (?:本讲根概念|课程根概念)\s+(.*?)(?=\n## |\Z)", existing_map, re.S)
    if root_match:
        existing_root_rows = [line for line in root_match.group(1).splitlines() if line.startswith("- [[")]
    current_root_rows = [f"- {concept_link(item)}" for item in roots]
    root_rows = list(dict.fromkeys([*existing_root_rows, *current_root_rows]))
    map_lines = [
        f"# {course} Course Map",
        "",
        f"> 当前课程库：{course}。本图谱会随后续 lecture 增量更新。",
        "",
        "## 入口",
        "",
        f"- [[indexes/Lecture Index|全部讲次]]",
        f"- [[indexes/Concept Index|全部概念]]",
        *lecture_entries,
        "",
        "## 课程根概念",
        "",
        *root_rows,
        "",
        "## 图谱使用",
        "",
        "打开 Obsidian 的 Graph View，使用过滤器 `path:concepts OR path:lectures OR file:00-Course-Map`。点击概念节点可看到它的先修、下游和所有 lecture 出现位置。",
        "",
    ]
    existing_sources = []
    for line in existing_map.splitlines():
        if line.startswith("- 原视频："):
            existing_sources.append(line)
        elif line.startswith("原视频："):
            existing_sources.append(f"- {line}")
    current_sources = [f"- 原视频：{url}" for url in source_urls]
    source_rows = list(dict.fromkeys([*existing_sources, *current_sources]))
    if source_rows:
        map_lines.extend(["## 课程来源", "", *source_rows, ""])
    existing_map_path.write_text("\n".join(map_lines), encoding="utf-8")


def validate_vault(vault: Path) -> list[str]:
    errors: list[str] = []
    markdown_files = list(vault.rglob("*.md"))
    by_stem: dict[str, list[Path]] = {}
    for path in markdown_files:
        by_stem.setdefault(path.stem.lower(), []).append(path)

    for path in markdown_files:
        content = path.read_text(encoding="utf-8")
        for raw in WIKI_LINK_RE.findall(content):
            target = raw.split("|", 1)[0].split("#", 1)[0].strip()
            if not target:
                continue
            explicit = vault / (target if target.lower().endswith(".md") else target + ".md")
            if explicit.exists() or Path(target).name.lower() in by_stem:
                continue
            errors.append(f"Broken Wiki Link in {path.relative_to(vault)}: {target}")
        for raw in OBSIDIAN_EMBED_RE.findall(content):
            target = raw.split("|", 1)[0].split("#", 1)[0].strip()
            embedded = vault / target
            if not embedded.exists():
                errors.append(f"Broken Obsidian embed in {path.relative_to(vault)}: {target}")
        for raw in IMAGE_LINK_RE.findall(content):
            if raw.startswith(("http://", "https://")):
                continue
            image = (path.parent / raw).resolve()
            if not image.exists():
                errors.append(f"Broken image link in {path.relative_to(vault)}: {raw}")
    return errors


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source_package", type=Path)
    parser.add_argument("--vault", type=Path, required=True)
    parser.add_argument("--course", default="CS61C")
    parser.add_argument("--lecture", default="lec01")
    parser.add_argument("--visual-descriptions", type=Path)
    parser.add_argument(
        "--overwrite-article",
        action="store_true",
        help="Replace an existing lecture article with the package article",
    )
    return parser.parse_args()


def copy_if_changed(source: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists() and source.stat().st_size == destination.stat().st_size:
        if source.read_bytes() == destination.read_bytes():
            return
    shutil.copy2(source, destination)


def subtitle_prefix(lecture: str, segment: str) -> str:
    minor = segment.split(".", 1)[1] if "." in segment else "1"
    return f"{lecture}-{minor}"


def load_descriptions(path: Path | None) -> dict:
    if not path:
        return {}
    return json.loads(path.read_text(encoding="utf-8-sig"))


def sync_single_source(
    source: Path,
    source_dir: Path,
    subtitles_dir: Path,
    frames_dir: Path,
    lecture: str,
    manifest: dict,
) -> tuple[list[tuple[dict, list[dict], dict, str]], list[str]]:
    for name in ("manifest.json", "transcript.json", "transcript.md", "concepts.json"):
        copy_if_changed(source / name, source_dir / name)
    for frame in manifest.get("visual_evidence", {}).get("frames", []):
        copy_if_changed(Path(frame["path"]), frames_dir / Path(frame["path"]).name)
    expected = [
        f"{lecture}-en.srt",
        f"{lecture}-zh.srt",
        f"{lecture}-bilingual.srt",
        f"{lecture}-bilingual.md",
        f"{lecture}-bilingual.json",
    ]
    for name in expected:
        candidate = source / "subtitles" / name
        if not candidate.exists():
            raise RuntimeError(f"Missing subtitle artifact: {candidate}")
        copy_if_changed(candidate, subtitles_dir / name)
    bilingual = json.loads(
        (source / "subtitles" / f"{lecture}-bilingual.json").read_text(encoding="utf-8-sig")
    )
    return [(manifest, bilingual["cues"], {}, "")], expected


def sync_combined_source(
    source: Path,
    source_dir: Path,
    subtitles_dir: Path,
    frames_dir: Path,
    lecture: str,
    manifest: dict,
) -> tuple[list[tuple[dict, list[dict], dict, str]], list[str]]:
    segments_payload = json.loads((source / "segments.json").read_text(encoding="utf-8-sig"))
    for name in ("manifest.json", "transcript.json", "transcript.md", "segments.json", "concepts.json"):
        copy_if_changed(source / name, source_dir / name)
    visual_inputs: list[tuple[dict, list[dict], dict, str]] = []
    subtitle_names: list[str] = []
    for row in segments_payload.get("segments", []):
        label = str(row["id"])
        segment_source = source / "segments" / label
        destination = source_dir / label
        for name in ("manifest.json", "transcript.json", "transcript.md"):
            copy_if_changed(segment_source / name, destination / name)
        segment_manifest = json.loads((segment_source / "manifest.json").read_text(encoding="utf-8-sig"))
        for frame in segment_manifest.get("visual_evidence", {}).get("frames", []):
            copy_if_changed(
                Path(frame["path"]),
                frames_dir / label / Path(frame["path"]).name,
            )
        prefix = subtitle_prefix(lecture, label)
        expected = [
            f"{prefix}-en.srt",
            f"{prefix}-zh.srt",
            f"{prefix}-bilingual.srt",
            f"{prefix}-bilingual.md",
            f"{prefix}-bilingual.json",
        ]
        for name in expected:
            candidate = source / "subtitles" / name
            if not candidate.exists():
                raise RuntimeError(f"Missing subtitle artifact: {candidate}")
            copy_if_changed(candidate, subtitles_dir / name)
        subtitle_names.extend(expected)
        bilingual = json.loads(
            (source / "subtitles" / f"{prefix}-bilingual.json").read_text(encoding="utf-8-sig")
        )
        visual_inputs.append((segment_manifest, bilingual["cues"], {}, label))
    if not visual_inputs:
        raise RuntimeError("segments.json contains no usable segments")
    return visual_inputs, subtitle_names


def build_package(
    source: Path,
    vault: Path,
    course: str,
    lecture: str,
    visual_descriptions: Path | None = None,
    overwrite_article: bool = False,
) -> int:
    source = source.resolve()
    vault = vault.resolve()
    lecture_dir = vault / "lectures" / lecture
    subtitles_dir = lecture_dir / "subtitles"
    frames_dir = lecture_dir / "assets" / "frames"
    source_dir = lecture_dir / "source"
    for directory in (subtitles_dir, frames_dir, source_dir, vault / "concepts", vault / ".obsidian"):
        directory.mkdir(parents=True, exist_ok=True)

    manifest = json.loads((source / "manifest.json").read_text(encoding="utf-8-sig"))
    graph = json.loads((source / "concepts.json").read_text(encoding="utf-8-sig"))
    concepts = graph["concepts"]
    by_id = {item["id"]: item for item in concepts}
    used_by: dict[str, list[str]] = {}
    for item in concepts:
        for prerequisite in item.get("prerequisite_ids", []):
            used_by.setdefault(prerequisite, []).append(item["id"])

    if (source / "segments.json").exists():
        visual_inputs, _ = sync_combined_source(
            source, source_dir, subtitles_dir, frames_dir, lecture, manifest
        )
    else:
        visual_inputs, _ = sync_single_source(
            source, source_dir, subtitles_dir, frames_dir, lecture, manifest
        )

    article_source = source / "lecture-article.md"
    article_destination = lecture_dir / f"{lecture}-lecture-article.md"
    if article_source.exists() and (overwrite_article or not article_destination.exists()):
        copy_if_changed(article_source, article_destination)
    article_available = article_destination.exists()

    notes = (source / "course-notes.md").read_text(encoding="utf-8")
    (lecture_dir / f"{lecture}-notes.md").write_text(
        add_lecture_frontmatter(notes, lecture, concepts, article_available), encoding="utf-8"
    )
    review = (source / "review.md").read_text(encoding="utf-8")
    (lecture_dir / f"{lecture}-review.md").write_text(
        f"---\ntags:\n  - {TAG_PREFIX}/review\n---\n\n[[lectures/{lecture}/{lecture}-notes|返回主笔记]]\n\n" + review,
        encoding="utf-8",
    )

    source_url = manifest.get("video", {}).get("url")
    for concept in concepts:
        path = vault / "concepts" / f'{safe_filename(concept["term"])}.md'
        existing = path.read_text(encoding="utf-8") if path.exists() else ""
        path.write_text(
            render_concept_note(
                concept,
                by_id,
                used_by,
                lecture,
                source_url,
                existing,
                "lecture-article" if article_available else "notes",
            ),
            encoding="utf-8",
        )

    descriptions = load_descriptions(visual_descriptions)
    visual_parts: list[str] = []
    for segment_manifest, cues, _, label in visual_inputs:
        per_segment = descriptions.get(label, descriptions) if label else descriptions
        rendered = render_visual_context(
            segment_manifest,
            cues,
            per_segment,
            by_id,
            lecture,
            frame_subdirectory=label,
        )
        if label:
            rendered = rendered.replace(
                f"# {lecture} 关键帧与字幕上下文",
                f"## Segment {label}",
                1,
            )
        visual_parts.append(rendered)
    visual = "\n\n".join(visual_parts)
    (lecture_dir / f"{lecture}-visual-context.md").write_text(visual, encoding="utf-8")

    write_indexes(vault, course, lecture, concepts, manifest)
    (vault / ".obsidian" / "graph.json").write_text(
        json.dumps({"search": "path:concepts OR path:lectures OR file:00-Course-Map", "showTags": True}, indent=2),
        encoding="utf-8",
    )
    errors = validate_vault(vault)
    if errors:
        print("\n".join(errors))
        return 2
    print(f"Built {course} vault at {vault}; {len(concepts)} concept nodes; all links valid")
    return 0


def main() -> int:
    global TAG_PREFIX
    args = parse_args()
    TAG_PREFIX = re.sub(r"\s+", "-", args.course.strip().lower())
    try:
        return build_package(
            args.source_package,
            args.vault,
            args.course,
            args.lecture,
            args.visual_descriptions,
            args.overwrite_article,
        )
    except (OSError, ValueError, KeyError, RuntimeError, json.JSONDecodeError) as exc:
        print(str(exc))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
