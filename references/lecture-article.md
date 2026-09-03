# Lecture-Replacement Article Contract

Use this reference when the learner wants to acquire the lecture by reading one coherent article.

## Purpose

The article should feel like a carefully edited technical lecture or strong engineering blog post, not a transcript dump, chapter index, or glossary. It should preserve the instructor's reasoning while removing pauses, repeated phrases, screen-management talk, and low-value social filler.

Aim to preserve roughly 90% of durable technical knowledge. This is a coverage target, not a claim that every sentence or frame was reviewed. State the actual evidence boundary: complete timestamped transcript plus sampled frames.

## Narrative unit

For each meaningful teaching sequence, recover:

1. the question or tension that motivates the topic;
2. the first concrete example;
3. how the instructor generalizes it;
4. a harder example, counterexample, or limitation;
5. the conclusion the learner should retain;
6. why the lecture moves to the next topic.

Do not isolate definitions from the examples that made them intelligible. Use transitions that expose causality, such as “more transistors do not remove data latency, so the lecture next turns to locality.”

## Coverage

- Build a timeline coverage ledger before writing and assign every interval to a narrative section or a clearly marked compressed appendix.
- Explain all core and support intervals in proportion to learning value.
- Repetition may be merged into the first complete explanation.
- Logistics may be compressed, but describe the course-design or historical role when it helps the learner understand why the segment exists.
- Do not let visually dependent diagrams become one-line captions. Explain how to read the axes, layers, arrows, or examples that carry the claim.
- For a numbered multi-video lecture, keep a coverage row for every interval in every segment. Cite timestamps with the segment identity so identical clock times from different clips are never ambiguous.

## Writing

- Organize by the intellectual argument, not by minute marks.
- Cite timestamps at the ends of relevant paragraphs; timestamps are evidence, not headings.
- Keep original English terms on first use and when terminology is ambiguous.
- Add small code, equations, tables, and analogies when they recover reasoning omitted by speech.
- Mark model-added clarification as `Supplementary explanation` and course-context interpretation as `Assisted inference`.
- End with the connected mental model that the lecture constructed, followed by a brief coverage ledger.

For a 45-60 minute technical lecture, a typical article may be 12,000-25,000 Chinese characters depending on density. Do not enforce length mechanically; use argument coverage and reading coherence as the completion criteria.
