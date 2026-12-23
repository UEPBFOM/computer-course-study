import json
import tempfile
import unittest
from pathlib import Path

from course_study import build_obsidian_vault as MODULE


class ObsidianVaultTests(unittest.TestCase):
    def test_safe_filename(self):
        self.assertEqual(MODULE.safe_filename("Cache/Memory"), "Cache-Memory")

    def test_occurrence_update_is_idempotent(self):
        concept = {
            "id": "cache",
            "term": "Cache",
            "brief_definition": "Fast storage.",
            "evidence_seconds": [10],
            "prerequisite_ids": [],
        }
        first = MODULE.render_concept_note(concept, {"cache": concept}, {}, "lec01", "https://example.test/v")
        second = MODULE.render_concept_note(concept, {"cache": concept}, {}, "lec01", "https://example.test/v", first)
        self.assertEqual(second.count("[[lectures/lec01/lec01-notes|lec01]]:"), 1)

    def test_validate_wiki_and_image_links(self):
        with tempfile.TemporaryDirectory() as directory:
            vault = Path(directory)
            (vault / "concepts").mkdir()
            (vault / "assets").mkdir()
            (vault / "concepts" / "Cache.md").write_text("# Cache", encoding="utf-8")
            (vault / "assets" / "cache.jpg").write_bytes(b"image")
            (vault / "index.md").write_text(
                "[[concepts/Cache|Cache]]\n![[assets/cache.jpg]]", encoding="utf-8"
            )
            self.assertEqual(MODULE.validate_vault(vault), [])

    def test_indexes_prefer_lecture_article_when_present(self):
        with tempfile.TemporaryDirectory() as directory:
            vault = Path(directory)
            lecture_dir = vault / "lectures" / "lec01"
            lecture_dir.mkdir(parents=True)
            (lecture_dir / "lec01-lecture-article.md").write_text("# Article", encoding="utf-8")
            concepts = [
                {
                    "id": "abstraction",
                    "term": "Abstraction",
                    "brief_definition": "Hide detail behind an interface.",
                    "prerequisite_ids": [],
                }
            ]

            MODULE.write_indexes(
                vault,
                "CS61C",
                "lec01",
                concepts,
                {"video": {"url": "https://example.test/v"}},
            )

            lecture_index = (vault / "indexes" / "Lecture Index.md").read_text(encoding="utf-8")
            course_map = (vault / "00-Course-Map.md").read_text(encoding="utf-8")
            self.assertIn("[[lectures/lec01/lec01-lecture-article|lec01 代听课长文]]", lecture_index)
            self.assertIn("[[lectures/lec01/lec01-lecture-article|lec01 代听课长文]]", course_map)

    def test_notes_link_back_to_article(self):
        rendered = MODULE.add_lecture_frontmatter("# Notes", "lec01", [], article_available=True)
        self.assertIn("[[lectures/lec01/lec01-lecture-article|阅读代听课长文]]", rendered)

    def test_concept_evidence_supports_multiple_videos(self):
        concept = {
            "id": "encoding",
            "term": "Encoding",
            "brief_definition": "Maps values to bits.",
            "evidence": [
                {"segment": "02.1", "seconds": 12, "video_id": "first"},
                {"segment": "02.4", "seconds": 40, "video_id": "last"},
            ],
            "prerequisite_ids": [],
        }
        rendered = MODULE.render_concept_note(
            concept,
            {"encoding": concept},
            {},
            "lec02",
            None,
            lecture_artifact="lecture-article",
        )
        self.assertIn("[[lectures/lec02/lec02-lecture-article|lec02]]", rendered)
        self.assertIn("02.1 [00:00:12](https://www.youtube.com/watch?v=first&t=12s)", rendered)
        self.assertIn("02.4 [00:00:40](https://www.youtube.com/watch?v=last&t=40s)", rendered)

    def test_indexes_preserve_prior_concepts_and_lectures(self):
        with tempfile.TemporaryDirectory() as directory:
            vault = Path(directory)
            (vault / "indexes").mkdir(parents=True)
            (vault / "lectures" / "lec01").mkdir(parents=True)
            (vault / "lectures" / "lec02").mkdir(parents=True)
            (vault / "lectures" / "lec01" / "lec01-lecture-article.md").write_text("# 1", encoding="utf-8")
            (vault / "lectures" / "lec02" / "lec02-lecture-article.md").write_text("# 2", encoding="utf-8")
            (vault / "indexes" / "Concept Index.md").write_text(
                "# CS61C Concept Index\n\n- [[concepts/Abstraction|Abstraction]]：Old.\n",
                encoding="utf-8",
            )
            (vault / "00-Course-Map.md").write_text(
                "# CS61C Course Map\n\n## 课程根概念\n\n- [[concepts/Abstraction|Abstraction]]\n",
                encoding="utf-8",
            )
            concept = {
                "id": "bits",
                "term": "Bits",
                "brief_definition": "Binary states.",
                "prerequisite_ids": [],
            }

            MODULE.write_indexes(vault, "CS61C", "lec02", [concept], {"video": {"url": "https://example.test/2"}})

            concept_index = (vault / "indexes" / "Concept Index.md").read_text(encoding="utf-8")
            course_map = (vault / "00-Course-Map.md").read_text(encoding="utf-8")
            self.assertIn("[[concepts/Abstraction|Abstraction]]", concept_index)
            self.assertIn("[[concepts/Bits|Bits]]", concept_index)
            self.assertIn("[[lectures/lec01/lec01-lecture-article|lec01 代听课长文]]", course_map)
            self.assertIn("[[lectures/lec02/lec02-lecture-article|lec02 代听课长文]]", course_map)
            self.assertIn("[[concepts/Abstraction|Abstraction]]", course_map)
            self.assertIn("[[concepts/Bits|Bits]]", course_map)

    def test_combined_package_preserves_existing_article_and_segment_timeline(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "combined"
            segment = source / "segments" / "02.1"
            subtitles = source / "subtitles"
            vault = root / "vault"
            segment.mkdir(parents=True)
            subtitles.mkdir()
            (source / "manifest.json").write_text(
                json.dumps(
                    {
                        "videos": [{"segment": "02.1", "url": "https://example.test/1"}],
                        "visual_evidence": {"frames": []},
                    }
                ),
                encoding="utf-8",
            )
            (source / "segments.json").write_text(
                json.dumps({"segments": [{"id": "02.1"}]}), encoding="utf-8"
            )
            (source / "transcript.json").write_text(json.dumps({"segments": []}), encoding="utf-8")
            (source / "transcript.md").write_text("# Combined", encoding="utf-8")
            (source / "concepts.json").write_text(
                json.dumps(
                    {
                        "concepts": [
                            {
                                "id": "bits",
                                "term": "Bits",
                                "brief_definition": "Binary states.",
                                "prerequisite_ids": [],
                                "evidence": [
                                    {
                                        "segment": "02.1",
                                        "seconds": 1,
                                        "url": "https://example.test/1",
                                    }
                                ],
                            }
                        ]
                    }
                ),
                encoding="utf-8",
            )
            (source / "course-notes.md").write_text("# Notes", encoding="utf-8")
            (source / "review.md").write_text("# Review", encoding="utf-8")
            (source / "lecture-article.md").write_text("new article", encoding="utf-8")
            segment_manifest = {
                "video": {"url": "https://example.test/1"},
                "visual_evidence": {"frames": []},
            }
            (segment / "manifest.json").write_text(json.dumps(segment_manifest), encoding="utf-8")
            (segment / "transcript.json").write_text(json.dumps({"segments": []}), encoding="utf-8")
            (segment / "transcript.md").write_text("# 02.1", encoding="utf-8")
            cue_payload = json.dumps(
                {
                    "cues": [
                        {
                            "start": 0,
                            "end": 2,
                            "text": "Bits encode values.",
                            "translation": "比特编码数值。",
                        }
                    ]
                }
            )
            for suffix in ("en.srt", "zh.srt", "bilingual.srt", "bilingual.md"):
                (subtitles / f"lec02-1-{suffix}").write_text("subtitle", encoding="utf-8")
            (subtitles / "lec02-1-bilingual.json").write_text(cue_payload, encoding="utf-8")
            article = vault / "lectures" / "lec02" / "lec02-lecture-article.md"
            article.parent.mkdir(parents=True)
            article.write_text("existing article", encoding="utf-8")

            code = MODULE.build_package(source, vault, "CS61C", "lec02")

            self.assertEqual(code, 0)
            self.assertEqual(article.read_text(encoding="utf-8"), "existing article")
            self.assertTrue((vault / "lectures" / "lec02" / "source" / "02.1" / "transcript.json").exists())
            self.assertTrue((vault / "lectures" / "lec02" / "subtitles" / "lec02-1-bilingual.srt").exists())
            visual = (vault / "lectures" / "lec02" / "lec02-visual-context.md").read_text(encoding="utf-8")
            self.assertIn("Segment 02.1", visual)

    def test_default_tag_prefix_is_generic(self):
        self.assertEqual(MODULE.TAG_PREFIX, "course")
        self.assertEqual(MODULE.derive_tag_prefix("CS 186"), "cs-186")
        self.assertEqual(MODULE.derive_tag_prefix("   "), "course")

    def test_concept_update_preserves_hand_edits_with_managed_block(self):
        concept = {
            "id": "cache",
            "term": "Cache",
            "brief_definition": "Fast storage.",
            "mechanism": "Exploits locality.",
            "analogy": "Desk vs bookshelf.",
            "misconception": "Not main memory.",
            "evidence_seconds": [10],
            "prerequisite_ids": [],
        }
        first = MODULE.render_concept_note(
            concept, {"cache": concept}, {}, "lec01", "https://example.test/1", tag_prefix="demo"
        )
        self.assertIn("  - demo/concept", first)
        edited = first + "\nMy custom reflection on cache misses.\n"
        second = MODULE.render_concept_note(
            {**concept, "brief_definition": "Updated in lec02.", "evidence_seconds": [20]},
            {"cache": concept},
            {},
            "lec02",
            "https://example.test/2",
            edited,
            tag_prefix="demo",
        )
        self.assertIn("My custom reflection on cache misses.", second)
        self.assertIn("[[lectures/lec01/lec01-notes|lec01]]:", second)
        self.assertIn("[[lectures/lec02/lec02-notes|lec02]]:", second)
        self.assertIn("<!-- study-lec02:start -->", second)
        self.assertIn("Updated in lec02.", second)

    def test_styled_indexes_preserve_edits_and_sort_blocks(self):
        style = {
            "index_entry": "- [[lectures/{lecture}/{lecture}-notes|{lecture}]]",
            "indexes": {
                "lecture_index_header": "# {course} Lecture Index\n",
                "concept_index_header": "# {course} Concept Index\n",
                "course_map_header": "# {course} Course Map\n",
                "course_map_block": "## {lecture}：{title}\n\n",
            },
        }
        concept = {"id": "c1", "term": "C1", "brief_definition": "Def 1.", "prerequisite_ids": []}
        with tempfile.TemporaryDirectory() as directory:
            vault = Path(directory)
            (vault / "00-Course-Map.md").write_text("# DEMO Course Map\n\nCustom intro.\n", encoding="utf-8")
            MODULE.write_indexes(
                vault, "DEMO", "lec02", [concept], {}, style=style, lecture_title="Second", sort_lectures=["01", "02"]
            )
            MODULE.write_indexes(
                vault, "DEMO", "lec01", [concept], {}, style=style, lecture_title="First", sort_lectures=["01", "02"]
            )
            course_map = (vault / "00-Course-Map.md").read_text(encoding="utf-8")
            self.assertIn("Custom intro.", course_map)
            self.assertLess(course_map.index("study-lec01:start"), course_map.index("study-lec02:start"))

    def test_build_package_preserves_existing_graph_json_and_uses_tag_prefix(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "pkg"
            vault = root / "vault"
            (source / "subtitles").mkdir(parents=True)
            (vault / ".obsidian").mkdir(parents=True)
            custom_graph = '{"custom": true}'
            (vault / ".obsidian" / "graph.json").write_text(custom_graph, encoding="utf-8")
            (source / "manifest.json").write_text(
                json.dumps({"video": {"url": "https://example.test/1"}, "visual_evidence": {"frames": []}}),
                encoding="utf-8",
            )
            (source / "transcript.json").write_text(json.dumps({"segments": []}), encoding="utf-8")
            (source / "transcript.md").write_text("# T", encoding="utf-8")
            (source / "concepts.json").write_text(
                json.dumps({"concepts": [{"id": "a", "term": "Alpha", "brief_definition": "A", "prerequisite_ids": []}]}),
                encoding="utf-8",
            )
            (source / "course-notes.md").write_text("# Notes", encoding="utf-8")
            (source / "review.md").write_text("# Review", encoding="utf-8")
            for suffix in ("en.srt", "zh.srt", "bilingual.srt", "bilingual.md"):
                (source / "subtitles" / f"lec01-{suffix}").write_text("sub", encoding="utf-8")
            (source / "subtitles" / "lec01-bilingual.json").write_text(
                json.dumps({"cues": [{"start": 0, "end": 1, "text": "Hi", "translation": "你好"}]}),
                encoding="utf-8",
            )
            code = MODULE.build_package(source, vault, "CS 186", "lec01", tag_prefix="db186")
            self.assertEqual(code, 0)
            self.assertEqual((vault / ".obsidian" / "graph.json").read_text(encoding="utf-8"), custom_graph)
            note = (vault / "concepts" / "Alpha.md").read_text(encoding="utf-8")
            self.assertIn("  - db186/concept", note)
            self.assertEqual(MODULE.TAG_PREFIX, "course")

    def test_visual_context_avoids_duplicate_subtitle_for_same_language(self):
        manifest = {"video": {"url": "https://example.test/v"}, "visual_evidence": {"frames": [{"seconds": 2, "path": "f1.jpg"}]}}
        cues = [{"start": 0, "end": 5, "text": "中文原文字幕", "translation": "中文原文字幕"}]
        rendered = MODULE.render_visual_context(manifest, cues, {}, {}, "video-demo")
        self.assertIn("- **对应字幕**：中文原文字幕", rendered)
        self.assertNotIn("对应中文字幕", rendered)
        self.assertNotIn("中文原文字幕 / 中文原文字幕", rendered)

    def test_rebuild_preserves_hand_notes_on_lecture_pages_and_keeps_frontmatter_top(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "pkg"
            vault = root / "vault"
            (source / "subtitles").mkdir(parents=True)
            (source / "manifest.json").write_text(
                json.dumps({"video": {"url": "https://example.test/1"}, "visual_evidence": {"frames": []}}),
                encoding="utf-8",
            )
            (source / "transcript.json").write_text(json.dumps({"segments": []}), encoding="utf-8")
            (source / "transcript.md").write_text("# T", encoding="utf-8")
            (source / "concepts.json").write_text(
                json.dumps({"concepts": [{"id": "a", "term": "Alpha", "brief_definition": "A", "prerequisite_ids": []}]}),
                encoding="utf-8",
            )
            (source / "course-notes.md").write_text("# Notes v1", encoding="utf-8")
            (source / "review.md").write_text("# Review v1", encoding="utf-8")
            for suffix in ("en.srt", "zh.srt", "bilingual.srt", "bilingual.md"):
                (source / "subtitles" / f"lec01-{suffix}").write_text("sub", encoding="utf-8")
            (source / "subtitles" / "lec01-bilingual.json").write_text(
                json.dumps({"cues": [{"start": 0, "end": 1, "text": "Hi", "translation": "你好"}]}),
                encoding="utf-8",
            )
            self.assertEqual(MODULE.build_package(source, vault, "DEMO", "lec01"), 0)
            notes_path = vault / "lectures" / "lec01" / "lec01-notes.md"
            review_path = vault / "lectures" / "lec01" / "lec01-review.md"
            notes_path.write_text(notes_path.read_text(encoding="utf-8") + "\n## 我的个人批注\n保留我！\n", encoding="utf-8")
            review_path.write_text(review_path.read_text(encoding="utf-8") + "\n个人错题记录\n", encoding="utf-8")

            (source / "course-notes.md").write_text("# Notes v2", encoding="utf-8")
            self.assertEqual(MODULE.build_package(source, vault, "DEMO", "lec01"), 0)
            updated_notes = notes_path.read_text(encoding="utf-8")
            updated_review = review_path.read_text(encoding="utf-8")
            self.assertTrue(updated_notes.startswith("---\n"))
            self.assertIn("# Notes v2", updated_notes)
            self.assertIn("保留我！", updated_notes)
            self.assertIn("个人错题记录", updated_review)


if __name__ == "__main__":
    unittest.main()
