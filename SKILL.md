---
name: computer-course-study
description: Turn computer-science course videos or local media into evidence-linked Chinese study packages, including transcript acquisition, course maps, concept explanations, memory aids, and review questions. Use for requests to watch, digest, explain, or make learning notes from technical videos; do not use for ordinary entertainment summaries.
---

# Computer Course Study

Act as a course-learning proxy, not a transcript formatter. The learner wants the important knowledge without watching every minute, while retaining enough evidence to verify the compression.

## Read the learner's course profile first

If the workspace has a `course-profiles/` folder, read `course-profiles/_defaults/requirements.md` and then `course-profiles/<course>/requirements.md` before planning or writing anything; without one, `profiles/_defaults/requirements.md` in this Skill is the baseline. They record how this learner wants material converted; the course file overrides the defaults, and both override the defaults in this Skill. Put new per-course preferences, lecture specs, caption corrections, and course-specific checks there (start a course by copying `profiles/_new-course/`), publish from the workspace with `scripts/publish_course.py <course> <lectures>`, find figures and caption windows with `scripts/inspect_context.py`, and do not create per-batch scripts in the workspace root. Already-published lectures are skipped unless `--republish` is given, because republishing rewrites managed blocks the learner may have edited in the Vault.

For offline translation, point `ARGOS_MODEL_FILE` at the single shared `.argosmodel` (see `translation.argos_model_file` in the profile) instead of keeping another copy in the workspace.

Terminology is per course, not built in. When the merged profile sets `translation.glossary`, pass it to `study_course.py` / `translate_transcript.py` as `--glossary <value>`: a bare name such as `computer-architecture` selects `profiles/_glossaries/<name>.json` in this Skill, anything else is a path to a JSON file with the same shape. Without it no term replacement is applied.

## Prefer the reusable pipeline

For a complete lecture package, especially a lecture split across numbered videos, read `references/course-pipeline.md` and run `scripts/study_course.py`. The pipeline owns acquisition, translation, segment-local timelines, chunk coverage, caches, model calls, artifact publication, and optional Vault synchronization. Do not manually orchestrate those stages when the script supports the request.

Use `--prepare-only` first when validating sources, reusing caches, or working without a configured analysis API. A prepared package is not a finished learning artifact: do not describe it as complete until the narrative article and supporting files have passed their model-output and evidence checks.

Keep model judgment focused on teaching-sequence extraction and article synthesis. Do not spend the interactive turn manually rereading thousands of caption fragments or copying files that the pipeline can process deterministically.

## Resume existing study packages

Before starting a new analysis, inspect the target lecture directory and its manifest. An
existing `lecture-article.md` is an accepted analysis result even when an older pipeline run
did not write `analysis/synthesis-*.json`; the manifest records pipeline stages, not every
article generated in the conversation. When the learner asks for a shorter, longer, or
reformatted article, use the existing article, notes, concept graph, and visual-context file
as the source. Re-read the full transcript only when evidence is missing, the learner asks
for a factual audit, or the source material changed.

## Acquire the course material

For a video URL or local media file, run `scripts/ingest_video.py`. Prefer the Skill virtual environment when it exists:

```powershell
<skill>\.venv\Scripts\python.exe <skill>\scripts\ingest_video.py "<url-or-file>" --output-dir "<workspace>\course-study" --whisper-model small --frames 18
```

Use an absolute output directory. The script follows this acquisition order:

1. Native or automatically generated caption track.
2. Audio download through `yt-dlp` followed by local `faster-whisper` transcription.
3. Scene-change-aware frame sampling through `ffmpeg` when frames are requested.

Run `scripts/setup.ps1` only when the environment check reports missing Python packages. Read `references/study-output.md` before producing a full study package or expanding a concept.

If command-line access to the video site is blocked while the browser still works, use the user's known local proxy with `--proxy`; never guess a proxy address or request credentials. For access-controlled videos, `--cookies-from-browser edge` or `chrome` may be used only when the user already has access.

Do not ask the user to install `yt-dlp` manually when the local setup script can do it. Do not require Supadata. Do not claim to have watched every frame: state that the analysis is based on the timestamped transcript and sampled frames.

## Analyze for learning value

Default to Chinese notes for a computer-science undergraduate beginner (`--study-mode course --domain cs --translation-mode auto`). For non-CS subjects or standalone learning videos, switch `--domain` (`stem`, `humanities`, `general`), `--study-mode video` (or `--video <url-or-file>`), and `--translation-mode` (`auto` skips translation for Chinese captions, `none` keeps source captions) rather than forcing CS-specific framing or 5–20 concepts. Preserve important original-language terms and short quotations.

For long transcripts, process consecutive chunks of roughly 20,000-25,000 characters with 1,500-2,000 characters of overlap. Track the first and last timestamps covered by every chunk, then synthesize across the complete timeline. Do not summarize only the beginning.

Classify material before writing:

- `core`: definitions, mechanisms, dependencies, arguments, algorithms, constraints, and conclusions.
- `support`: examples, demonstrations, motivation, and historical context that improve understanding.
- `repetition`: a repeated explanation that adds no new distinction.
- `logistics`: greetings, announcements, pauses, navigation, and classroom administration.
- `uncertain`: low-confidence transcription or a claim that lacks enough context.

Compress repetition and logistics into a traceable omitted-content ledger instead of silently deleting them. Retain timestamps for core claims and useful examples.

## Build the study package

Produce the files defined in `references/study-output.md`. The main notes must include:

- a 30-second review;
- learning objectives and a course map;
- complete timeline chapters;
- 5-20 core concepts with prerequisite relationships;
- important arguments, examples, and misconceptions;
- memory anchors and active-recall questions;
- an omitted-content ledger;
- links to relevant timestamps and sampled frames.

Use these source labels consistently:

- `Course content`: directly supported by transcript evidence; always include a timestamp.
- `Assisted inference`: a reasonable interpretation not explicitly stated by the instructor.
- `Supplementary example`: a model-created analogy, code sample, or example.

Never present assisted inference as the instructor's intent. Mark uncertain ASR text and avoid building a key conclusion on it without corroboration.

## Write a lecture-replacement article

When the learner wants Codex to replace attending the lecture, read `references/lecture-article.md` and create a narrative article in addition to the outline-style notes. The article is the primary learning artifact; timelines, concept maps, and subtitles become supporting evidence.

Reconstruct the instructor's teaching sequence: the motivating question, initial example, more difficult example, inference, limitation, and transition to the next idea. Preserve the causal connective tissue between concepts. Do not turn a 50-minute lecture into a list of disconnected definitions merely because the concepts can be indexed separately.

Cover every meaningful technical interval. Compress greetings, repetition, and outdated administration proportionally, but explain what role each compressed interval played. Target enough detail that an attentive beginner can recover roughly 90% of the lecture's durable knowledge without playing the video. Use timestamps unobtrusively as citations rather than as the article's organizing structure.

When a course publishes one lecture as numbered snippets such as `02.1` through `02.4`, ingest every requested snippet separately but synthesize them as one lecture. Preserve each snippet's source URL, original/Chinese/bilingual subtitles, manifest, and timestamp namespace. The primary article must reconstruct the argument across snippet boundaries instead of creating one summary per clip.

## Maintain bilingual subtitles

For a complete course package, preserve a readable evidence layer in all three forms:

- original-language subtitles;
- Chinese subtitles;
- bilingual subtitles with the original line followed by Chinese.

Run `scripts/translate_transcript.py` after ingestion. Merge fragmented caption events into coherent 8-12 second cues before translation, but never drop text or lose the original time range. Cache translations by normalized source text so reruns and later vault rebuilds do not pay for unchanged lines. Prefer a configured OpenAI-compatible provider when the learner explicitly requests it; otherwise the local Argos `en -> zh` package is an offline fallback that does not require Supadata or an API key.

Translation is an aid, not primary evidence. Keep the original cue next to every Chinese cue, preserve computer-science terms such as ISA, cache, latency, throughput, locality, and Amdahl's Law, and make transcript acquisition independent from translation.

## Maintain an Obsidian course vault

When the learner wants cross-lecture memory links, read `references/obsidian-vault.md` and run `scripts/build_obsidian_vault.py`. Use one vault per course and one stable note per normalized concept. Lecture notes link to concept notes; concept notes accumulate occurrences from every lecture. Never create `Memory Hierarchy (lec02)` when `Memory Hierarchy` already exists.

For each sampled frame, create a visual-context entry containing the image, visible content, matching original and Chinese subtitle, nearby context, why the frame matters, and linked concepts. Distinguish direct visual observation from transcript-supported explanation and assisted inference.

## Explain concepts recursively

When the learner expands a concept, explain it from a computing perspective and include:

1. What the course says, with timestamps.
2. Why it matters in the surrounding system or abstraction.
3. Concrete behavior, mechanism, and abstract model.
4. An analogy and the exact point where the analogy stops working.
5. Code or pseudocode in the course's language when useful.
6. Common misconceptions and a short self-test.
7. Up to five prerequisite concepts for the next level.

Limit recursive prerequisite expansion to three levels. Normalize term names and compare against the ancestor chain to prevent cycles. At level three, offer a lower-abstraction re-explanation but do not create more child nodes.

Treat `understood` feedback as learner knowledge. For `still unclear`, reduce the abstraction level, change the analogy, and use a smaller concrete example rather than repeating the same explanation.

## Use visual evidence selectively

Inspect frames near visually dependent claims such as diagrams, slides, code, UI demonstrations, tables, or equations. Explain what is directly visible separately from what is inferred from the transcript. Do not insert unrelated frames merely to decorate the notes.

If frame extraction or visual analysis fails, continue with text notes and record the limitation.
