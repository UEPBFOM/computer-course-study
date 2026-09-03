# Study Package Contract

Read this reference when creating a complete package or expanding a concept.

## Package layout

The ingestion script creates a video-specific directory containing:

```text
manifest.json
transcript.json
transcript.md
frames/
```

Add the learning artifacts beside those files:

```text
course-notes.md
lecture-article.md
review.md
concepts.json
```

Do not overwrite the acquisition artifacts. Paths in `manifest.json` are absolute so frames can be inspected directly.

For a lecture split across multiple videos, keep each acquisition package intact and add a `segments.json` manifest to the combined lecture directory. Store subtitle artifacts with segment-qualified prefixes such as `lec02-1-bilingual.md`; do not concatenate SRT timelines from independent videos into one ambiguous clock.

`lecture-article.md` is required when the learner asks the assistant to replace watching the lecture. Read `references/lecture-article.md` for its contract.

## Evidence syntax

Use timestamp links when the manifest contains a webpage URL:

```markdown
[00:12:34](https://www.youtube.com/watch?v=VIDEO_ID&t=754s)
```

For local media, use plain `[00:12:34]`. A range may be written as `[00:12:34-00:13:08]`.

Every direct course claim needs at least one timestamp. Keep the three source labels visible:

- **Course content**: evidence-backed statement.
- **Assisted inference**: interpretation added to connect evidence.
- **Supplementary example**: new teaching material generated for comprehension.

## `course-notes.md`

Use this order when it fits the material:

1. Title and acquisition limitations.
2. 30-second review: five to ten dense bullets.
3. Learning objectives.
4. Course map: prerequisites and dependency flow.
5. Timeline chapters covering the entire recording.
6. Core concepts.
7. Important arguments and demonstrations.
8. Common misconceptions.
9. Visual evidence.
10. Omitted-content ledger.

The omitted-content ledger records compressed ranges and reasons, for example `logistics`, `repetition`, or `off-topic`. It is an audit trail, not a full reproduction.

## `review.md`

Optimize for repeated review rather than completeness:

- memory anchors: short contrasts, invariants, and causal chains;
- five-minute review;
- active-recall questions with answers collapsed below them where supported;
- transfer questions that require applying the idea to a new case;
- a short list of concepts the learner marked as understood or unclear.

Avoid trivia unless the course treats it as an assessed fact.

## `concepts.json`

Store a stable concept graph:

```json
{
  "schema_version": 1,
  "concepts": [
    {
      "id": "normalized-term",
      "term": "Display term",
      "brief_definition": "One-sentence definition",
      "importance": "core",
      "evidence_seconds": [754.0],
      "prerequisite_ids": [],
      "depth": 0,
      "status": "new"
    }
  ]
}
```

Allowed status values are `new`, `understood`, and `unclear`. Keep IDs normalized and reject an edge that points to an ancestor.

## Expanded concept contract

An expanded concept should contain:

- course statement and evidence;
- role in the larger computer system;
- concrete behavior;
- operating mechanism;
- abstract model;
- analogy and analogy boundary;
- code or pseudocode when useful;
- common misconception;
- two active-recall questions;
- zero to five next-level prerequisites.

At depth three, omit next-level prerequisites.

## Information-value rubric

Use importance scoring as a decision aid, not as a visible numeric grade:

- High: required to explain later material, changes how a system behaves, or is explicitly emphasized or demonstrated.
- Medium: clarifies a high-value idea, supplies a reusable example, or establishes useful context.
- Low: repetition without a new distinction, social filler, administrative detail, or an isolated aside.

When uncertain, retain a short timestamped note rather than deleting the material.
