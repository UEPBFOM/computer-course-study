# computer-course-study

[![CI](https://github.com/UEPBFOM/computer-course-study/actions/workflows/ci.yml/badge.svg)](https://github.com/UEPBFOM/computer-course-study/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

**English** | [简体中文](README.zh-CN.md)

A Codex skill and deterministic Python toolkit that turns computer-science lectures (and general learning videos) into evidence-linked Chinese study packages: a coherent "lecture-replacement" article, outline notes, active-recall questions, original/Chinese/bilingual subtitles, sampled key frames, and an Obsidian vault where concepts accumulate across lectures.

The agent-facing instructions are in [SKILL.md](SKILL.md); detailed contracts live in [references/](references/).

## CS61C demo · Is the base register x4 or x2?

**[▶ Watch the demo · From a YouTube link to an Obsidian graph · 1:19](docs/demo/walkthrough.mp4)**

The video recreates the chat and tool calls, then follows an English sample note in Obsidian. The animated graph traces links between Lectures 7 and 11. Music only.

The captions say x4 at 03:06. Can you spot two clues in the slide that identify the register actually used?

[![UC Berkeley CS61C · Garcia & Nikolić · CC BY-NC-SA · S-Format Example](docs/demo/cs61c-sw.jpg)](docs/demo/README.md)

**[Explore the Chinese walkthrough, bilingual captions, and self-test →](docs/demo/README.md)** · [CS61C 11.5 · 03:31](https://www.youtube.com/watch?v=JmxA8jF-LME&t=211s)

## Pipeline

```mermaid
flowchart LR
    A["Video URL / Local Media"] --> B["ingest_video<br/>Captions or faster-whisper + ffmpeg frames"]
    B --> C["translate_transcript<br/>8-12s cues + Argos / API<br/>(auto skips Chinese)"]
    C --> D["study_course<br/>Chunks + cache + 2-step synthesis<br/>(metadata JSON + plain Markdown)"]
    D --> E["build_obsidian_vault<br/>Managed blocks + link validation"]
    P["course-profiles/<course><br/>4-layer config + glossary + JSON specs"] -.-> D
    P -.-> F["publish_course / inspect_context<br/>Session publishing & frame inspection"]
    F --> E
```

| Stage | Script |
|---|---|
| Acquire captions (or transcribe with faster-whisper) and sample frames | `scripts/ingest_video.py` |
| Merge caption events into cues and translate (offline Argos or an OpenAI-compatible API) | `scripts/translate_transcript.py` |
| Prepare multi-clip lectures, chunk transcripts, run or cache analysis | `scripts/study_course.py` |
| Publish session-authored lectures from a course profile into the vault | `scripts/publish_course.py` |
| List frames / print caption windows around chosen figures | `scripts/inspect_context.py` |
| Render and validate the Obsidian vault | `scripts/build_obsidian_vault.py` |

## Course profiles

How a course should be converted is data, not code. A study workspace holds `course-profiles/`:

```
course-profiles/
├── _defaults/          optional personal overrides of profiles/_defaults in this skill
└── <course>/
    ├── requirements.md how you understand the course and what you want from the notes
    ├── profile.json    course name, vault path, tag prefix, lecture batches
    ├── lectures/       per-lecture teaching specs and reviewed caption corrections
    └── checks/         course-specific verification
```

Start a new course by copying [profiles/_new-course](profiles/_new-course). Profile JSON is deep-merged in this order: `profiles/_defaults` → workspace `_defaults` → course `profile.json` → untracked `profile.local.json`. The Chinese wording of generated vault blocks (key-frame blocks, navigation, subtitle pages, index entries) lives under `style` in [profiles/_defaults/profile.json](profiles/_defaults/profile.json).

Subtitle terminology is also per course: set `translation.glossary` to a bundled glossary from [profiles/_glossaries](profiles/_glossaries) (for example `computer-architecture`, written for CS61C) or to your own JSON file, and pass it to the pipeline with `--glossary`. No glossary is applied by default.

### General learning videos

The pipeline defaults to full computer-science lectures (`--study-mode course --domain cs --translation-mode auto`), and exposes three orthogonal options for any other learning video:

- `--translation-mode auto|translate|none`: `auto` detects Chinese captions (excluding Japanese/Korean text that shares Kanji) and skips translation without touching the translation cache.
- `--study-mode course|video`: `video` (or `--video <url-or-file>`) relaxes concept/length minimums for standalone talks or tutorials and derives a collision-safe slug instead of forcing `lecNN`.
- `--domain cs|stem|humanities|general`: adapts the teaching perspective in prompts without altering the evidence-first workflow.

```bash
cd <workspace>
python <skill>/scripts/study_course.py --profile <course> --lecture lec15 --segment 15.1=<url> --prepare-only
python <skill>/scripts/inspect_context.py <course> frames 15
python <skill>/scripts/publish_course.py <course> 15
python <skill>/scripts/publish_course.py <course> 15 --vault <copy-of-vault> --republish
```

Published lectures are skipped unless `--republish` is given, so hand edits made in the vault are not overwritten by accident.

## Setup

```powershell
scripts\setup.ps1                      # Windows
```

```bash
scripts/setup.sh                       # macOS / Linux / WSL
```

creates `.venv` and installs `scripts/requirements.txt`. `ffmpeg`/`ffprobe` must be on `PATH` for frame sampling; the setup scripts warn when they are missing. `openai-whisper` (a fallback transcriber that pulls in PyTorch) is optional: add `-WithOpenAIWhisper` / `--with-openai-whisper` to install `scripts/requirements-optional.txt`. For offline translation without re-downloading, set `ARGOS_MODEL_FILE` to a local `translate-en_zh-*.argosmodel`; the skill installs it into Argos on first use.

## Tests

```powershell
.venv\Scripts\python.exe -m unittest discover -s tests
```

## License

[MIT](LICENSE). The license covers this repository's code and documentation only; notes, subtitles and frames generated from a course remain subject to that course's own terms.
