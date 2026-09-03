# Obsidian Course Vault Contract

Use this reference when a course should become a durable, cross-lecture knowledge graph.

## Layout

```text
<COURSE>/
  00-Course-Map.md
  lectures/
    lec01/
      lec01-notes.md
      lec01-review.md
      lec01-visual-context.md
      subtitles/
        lec01-en.srt
        lec01-zh.srt
        lec01-bilingual.srt
        lec01-bilingual.md
      assets/frames/
  concepts/
    Abstraction.md
    Memory Hierarchy.md
  indexes/
    Lecture Index.md
    Concept Index.md
```

## Stable concept identity

- Use the normalized concept ID from `concepts.json` as stable identity.
- Use a single human-readable concept filename for the entire course.
- Put `concept_id` and aliases in YAML front matter.
- Link lecture notes to `[[concepts/Concept Name|Concept Name]]`.
- Add every occurrence to the concept note as `[[lectures/lecNN/lecNN-notes|lecNN]]` plus evidence timestamps.
- Keep prerequisite and related-concept edges as Wiki Links. Obsidian backlinks then supply the reverse edge automatically.
- On a repeated concept, update the existing note with new evidence or distinctions. Do not create a lecture-specific duplicate.

## Visual context

Each useful frame entry contains, in this order:

1. embedded local image;
2. timestamped source link;
3. `Visible content`: only what can be directly read or observed in the image;
4. `Original subtitle`: the cue overlapping the frame;
5. `Chinese subtitle`: its paired translation;
6. `Before and after`: enough nearby transcript to reconstruct the claim;
7. `Why it matters`: its role in the course architecture;
8. `Related concepts`: Wiki Links.

If a sampled frame is administrative or redundant, retain a short entry and mark it `low learning value`; do not pretend it is a key concept.

## Graph behavior

The course map links lectures, indexes, and the highest-value concepts. The lecture index links all lecture notes. The concept index links all concept notes. This produces one connected graph without requiring a community plugin. The learner can open Obsidian Graph View and filter with:

```text
path:concepts OR path:lectures OR file:00-Course-Map
```

Do not generate fake reciprocal links solely to make the graph dense. A concept edge must represent a prerequisite, contrast, mechanism, application, or repeated course occurrence.
