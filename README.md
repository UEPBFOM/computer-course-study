# computer-course-study

A Codex skill that turns computer-science lecture videos into evidence-linked Chinese study packages: a coherent "lecture-replacement" article, outline notes, active-recall questions, original/Chinese/bilingual subtitles, sampled key frames, and an Obsidian vault where concepts accumulate across lectures.

The agent-facing instructions are in [SKILL.md](SKILL.md); detailed contracts live in [references/](references/).

## Pipeline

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

```bash
cd <workspace>
python <skill>/scripts/inspect_context.py <course> frames 15
python <skill>/scripts/publish_course.py <course> 15
python <skill>/scripts/publish_course.py <course> 15 --vault <copy-of-vault> --republish
```

Published lectures are skipped unless `--republish` is given, so hand edits made in the vault are not overwritten by accident.

## Setup

```powershell
scripts\setup.ps1
```

creates `.venv` and installs `scripts/requirements.txt`. For offline translation without re-downloading, set `ARGOS_MODEL_FILE` to a local `translate-en_zh-*.argosmodel`; the skill installs it into Argos on first use.

## Tests

```powershell
.venv\Scripts\python.exe -m unittest discover -s tests
```
