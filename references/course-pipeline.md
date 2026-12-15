# Course Pipeline

Read this reference when preparing or generating a complete lecture package with `scripts/study_course.py`.

## What the pipeline does

The pipeline separates deterministic work from model judgment:

1. Resolve explicit segment URLs, playlist entries, or existing acquisition packages.
2. Reuse caption, Whisper, frame, and translation caches before doing network or model work.
3. Preserve a separate timestamp namespace for every numbered video.
4. Merge the complete lecture into consecutive chunks whose primary ranges cover every subtitle event exactly once; overlap is context only.
5. Extract teaching sequences from chunks in parallel.
6. Give the synthesis model both the structured extractions and the complete original transcript.
7. Validate article coverage, timestamp evidence, concept evidence, and graph edges before publishing Markdown.
8. Optionally synchronize the validated package into one Obsidian course Vault.

`pipeline-manifest.json` records stage status. Chunk extraction and synthesis use content-addressed caches, so a failed or interrupted run resumes from valid results instead of paying for completed model calls again.

## Prepare without an API

Use explicit numbered sources:

```powershell
<python> <skill>\scripts\study_course.py `
  --course CS61C --lecture lec02 `
  --segment "02.1=https://www.youtube.com/watch?v=VIDEO1" `
  --segment "02.2=https://www.youtube.com/watch?v=VIDEO2" `
  --output-root "<workspace>\course-study" `
  --proxy "http://127.0.0.1:7890" `
  --prepare-only
```

Use `--segment-package "02.1=C:\absolute\package"` to perform a fully offline rebuild from an existing acquisition package. In `--offline` mode, a missing package is an error rather than an implicit network request.

For a playlist, pass `--playlist URL`. The script selects titles matching `Lecture NN.X` for the requested `--lecture`; inspect `segments.json` after preparation before paying for analysis.

Preparation writes:

```text
pipeline-manifest.json
segments.json
manifest.json
combined-transcript.json
analysis-input.md
analysis/chunks/*.input.json
segments/<segment>/manifest.json
segments/<segment>/transcript.json
subtitles/<lecture>-<segment>-en.srt
subtitles/<lecture>-<segment>-zh.srt
subtitles/<lecture>-<segment>-bilingual.srt
subtitles/<lecture>-<segment>-bilingual.md
```

## Generate the learning package

Put keys in environment variables, never command arguments or generated notes. The same interface works with the official OpenAI endpoint or an OpenAI-compatible relay:

```powershell
$env:COURSE_ANALYSIS_KEY = "..."

<python> <skill>\scripts\study_course.py `
  --course CS61C --lecture lec02 `
  --segment "02.1=https://www.youtube.com/watch?v=VIDEO1" `
  --segment "02.2=https://www.youtube.com/watch?v=VIDEO2" `
  --output-root "<workspace>\course-study" `
  --translation-provider argos `
  --glossary computer-architecture `
  --base-url "https://api.openai.com/v1" `
  --api-key-env COURSE_ANALYSIS_KEY `
  --analysis-model gpt-5 `
  --vault "<workspace>\CS61C"
```

For relay translation, select `--translation-provider openai-compatible` and set `--translation-model`. Use `--translation-base-url` and `--translation-api-key-env` only when translation uses a different endpoint or credential from analysis.

`--glossary` takes the course profile's `translation.glossary`: a bundled name from `profiles/_glossaries/` or a path to a JSON file with `replacements` (Chinese output fixes) and `terms` (`{"source": "<English regex>", "target": "<canonical Chinese>"}`). Omit it for courses without a glossary. It is applied to new translations and re-applied to cached ones, so adding a term takes effect on the next run without re-translating; removing a term does not undo text already in the cache.

For a faster first-pass synthesis on a slow relay, add `--fast-analysis`. Chunk extraction
still sees the complete timestamped transcript in parallel, while the final synthesis request
uses its validated evidence index instead of sending the full transcript a second time. Omit
this flag when maximum transcript-level cross-checking is more important than latency.

Do not add provider-specific parameters such as DeepSeek `thinking` to another provider's request. The pipeline deliberately sends the shared Chat Completions subset: model and messages.

## Publication and overwrite behavior

Model responses are cached under `analysis/` before publication. A synthesis is rejected when it is too short for the transcript, omits a segment-local timestamp citation, produces fewer than 5 or more than 20 usable concepts, cites evidence outside a segment, or creates a cyclic prerequisite edge.

Existing `lecture-article.md` files are protected by default in both the package and Vault. Use `--overwrite-analysis` only after intentionally changing the prompt/model and reviewing the cached synthesis. A failed model call or rejected response must not replace the last accepted article.

When only the Markdown layout, review questions, or Obsidian organization changes, use
`--render-only --overwrite-analysis` after a valid synthesis exists. This reads the newest
validated `analysis/synthesis-*.json` and publishes the artifacts without contacting the
provider or resending the transcript.

`--prepare-only` never calls the analysis provider and never fabricates placeholder notes. It may still translate uncached subtitles according to the selected translation provider.
