import argparse
import json
import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from course_study import study_course as MODULE


def fake_package(root: Path, label: str, url: str, duration: float = 20.0) -> Path:
    package = root / f"package-{label}"
    package.mkdir(parents=True)
    segments = [
        {"start": 0.0, "end": 5.0, "text": f"{label} first idea."},
        {"start": 5.0, "end": 10.0, "text": f"{label} second idea."},
    ]
    manifest = {
        "schema_version": 1,
        "request": {"frames": 0},
        "video": {
            "id": label.replace(".", ""),
            "title": f"Lecture {label}",
            "duration_seconds": duration,
            "url": url,
        },
        "transcript": {"segment_count": len(segments)},
        "visual_evidence": {"frames": []},
        "artifacts": {"directory": str(package)},
    }
    (package / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    (package / "transcript.json").write_text(
        json.dumps({"schema_version": 1, "segments": segments}), encoding="utf-8"
    )
    (package / "transcript.md").write_text("# transcript", encoding="utf-8")
    return package


def seed_translation_cache(package: Path, lecture: str, label: str) -> None:
    transcript = MODULE.read_json(package / "transcript.json")
    cues = MODULE.TRANSLATE.merge_segments(transcript["segments"], 9.0, 12.0)
    cache = {}
    for cue in cues:
        key = MODULE.TRANSLATE.cache_key(cue["text"], "argos", "en-zh")
        cache[key] = f"译文：{cue['text']}"
    subtitles = package / "subtitles"
    subtitles.mkdir()
    prefix = MODULE.segment_prefix(lecture, label)
    (subtitles / f"{prefix}-translation-cache.json").write_text(
        json.dumps(cache, ensure_ascii=False), encoding="utf-8"
    )


class SegmentParsingTests(unittest.TestCase):
    def test_parse_segment_assignments_are_normalized_and_sorted(self):
        specs = MODULE.parse_segment_specs(["2.4=https://example/4", "02.1=https://example/1"])
        self.assertEqual([item.label for item in specs], ["02.1", "02.4"])

    def test_duplicate_segment_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            MODULE.parse_segment_specs(["02.1=a", "2.1=b"])

    def test_playlist_title_extracts_numbered_segment(self):
        self.assertEqual(
            MODULE.segment_label_from_title("[CS61C] Lecture 02.4 - Two's Complement"),
            "02.4",
        )
        self.assertEqual(MODULE.segment_label_from_title("Lec 5: Virtual Memory"), "05")
        self.assertEqual(MODULE.segment_label_from_title("Lec03.2 - Pointers"), "03.2")
        self.assertEqual(
            MODULE.segment_label_from_title("Week 4 Part 2", re.compile(r"Week\s+(\d+)", re.I)),
            "04",
        )
        self.assertIsNone(MODULE.segment_label_from_title("Weekly Q&A"))

    def test_default_course_is_generic(self):
        args = MODULE.build_parser().parse_args([])
        self.assertEqual(args.course, "course")


class PreparationTests(unittest.TestCase):
    def test_frame_allocation_uses_duration_and_exact_budget(self):
        allocated = MODULE.allocate_frame_counts([300, 1200, 600, 900], 36)
        self.assertEqual(sum(allocated), 36)
        self.assertGreater(allocated[1], allocated[0])
        self.assertTrue(all(value >= 1 for value in allocated))

    def test_combined_events_keep_independent_timestamps(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            first = fake_package(root, "02.1", "https://example/1", 20)
            second = fake_package(root, "02.2", "https://example/2", 30)
            resolved = [
                (MODULE.SegmentSpec("02.1", "https://example/1"), first, MODULE.read_json(first / "manifest.json")),
                (MODULE.SegmentSpec("02.2", "https://example/2"), second, MODULE.read_json(second / "manifest.json")),
            ]
            events = MODULE.build_combined_events(resolved)
        second_first = next(item for item in events if item["segment"] == "02.2")
        self.assertEqual(second_first["local_start"], 0.0)
        self.assertEqual(second_first["global_start"], 20.0)

    def test_chunks_cover_each_primary_event_once_with_context_overlap(self):
        events = [
            {
                "segment": "02.1",
                "local_start": index,
                "local_end": index + 1,
                "text": "x" * 300,
            }
            for index in range(20)
        ]
        chunks = MODULE.chunk_events(events, target_chars=1200, overlap_chars=400)
        primary = []
        for chunk in chunks:
            primary.extend(range(chunk["primary_start_index"], chunk["primary_end_index"]))
        self.assertEqual(primary, list(range(len(events))))
        self.assertGreater(len(chunks), 1)
        self.assertLess(chunks[1]["context_start_index"], chunks[1]["primary_start_index"])

    def test_package_cache_matches_source_without_network(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            package = fake_package(root, "02.1", "https://example.test/video")
            self.assertEqual(
                MODULE.find_cached_package(root, "https://example.test/video"),
                package,
            )

    def test_pipeline_manifest_resumes_same_signature_and_resets_changed_signature(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "pipeline-manifest.json"
            first = MODULE.PipelineState(path, "same")
            first.mark("preparation", "complete", events=4)
            resumed = MODULE.PipelineState(path, "same")
            self.assertEqual(resumed.payload["stages"]["preparation"]["status"], "complete")
            reset = MODULE.PipelineState(path, "changed")
            self.assertEqual(reset.payload["stages"], {})

    def test_prepare_only_uses_cached_packages_and_needs_no_api_key(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            package = fake_package(root, "02.1", "https://example.test/1")
            seed_translation_cache(package, "lec02", "02.1")
            combined = root / "combined"
            previous = os.environ.pop("OPENAI_API_KEY", None)
            try:
                code = MODULE.main(
                    [
                        "--segment-package",
                        f"02.1={package}",
                        "--course",
                        "TestCourse",
                        "--lecture",
                        "lec02",
                        "--output-root",
                        str(root),
                        "--combined-dir",
                        str(combined),
                        "--prepare-only",
                        "--offline",
                        "--total-frames",
                        "0",
                    ]
                )
            finally:
                if previous is not None:
                    os.environ["OPENAI_API_KEY"] = previous
            self.assertEqual(code, 0)
            self.assertTrue((combined / "segments.json").exists())
            self.assertTrue((combined / "analysis" / "chunks" / "chunk-001.input.json").exists())
            state = MODULE.read_json(combined / "pipeline-manifest.json")
            self.assertEqual(state["stages"]["analysis"]["status"], "skipped")


class ProviderAndPublishingTests(unittest.TestCase):
    def test_fast_synthesis_omits_duplicate_full_transcript(self):
        args = argparse.Namespace(course="Course", lecture="lec01", fast_analysis=True)
        prompt = MODULE.synthesis_prompt(
            args,
            "[00:00:01] " + "transcript text " * 100,
            [{"result": {"coverage": [], "teaching_sequences": [], "concepts": []}}],
            {"videos": [{"segment": "01", "duration_seconds": 20, "url": "https://example.test"}]},
        )
        self.assertIn("FAST MODE", prompt)
        self.assertNotIn("transcript text", prompt)

    def test_openai_compatible_response_parsing_accepts_fences_and_content_parts(self):
        parsed = MODULE.extract_json_object("prefix\n```json\n{\"ok\": true}\n```\nsuffix")
        self.assertEqual(parsed, {"ok": True})
        self.assertEqual(
            MODULE.content_text([{"type": "text", "text": "{\"a\":"}, {"text": "1}"}]),
            '{"a":1}',
        )
        self.assertEqual(
            MODULE.chat_completions_endpoint("https://gateway.test/v1"),
            "https://gateway.test/v1/chat/completions",
        )

    def test_publish_does_not_overwrite_existing_article_by_default(self):
        result = {
            "article_markdown": "new article",
            "thirty_second_review": ["a"],
            "learning_objectives": ["b"],
            "course_map": ["c"],
            "timeline": [],
            "concepts": [],
            "arguments": [],
            "misconceptions": [],
            "memory_anchors": [],
            "recall_questions": [],
            "transfer_questions": [],
            "omitted_ledger": [],
        }
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            article = root / "lecture-article.md"
            article.write_text("existing article", encoding="utf-8")
            args = argparse.Namespace(course="Course", lecture="lec02", overwrite_analysis=False)
            protected = MODULE.publish_analysis(args, root, result)
            self.assertEqual(article.read_text(encoding="utf-8"), "existing article")
            self.assertIn("lecture-article.md", protected)

    def test_normalize_synthesis_rejects_bad_evidence_and_cycle_edges(self):
        result = {
            "concepts": [
                {
                    "id": "a",
                    "term": "A",
                    "brief_definition": "A",
                    "evidence": [{"segment": "02.1", "seconds": 5}],
                    "prerequisite_ids": ["b"],
                },
                {
                    "id": "b",
                    "term": "B",
                    "brief_definition": "B",
                    "evidence": [
                        {"segment": "02.1", "seconds": 8},
                        {"segment": "missing", "seconds": 1},
                    ],
                    "prerequisite_ids": ["a"],
                },
                {
                    "id": "no-evidence",
                    "term": "No evidence",
                    "brief_definition": "invalid",
                    "evidence": [{"segment": "02.1", "seconds": 500}],
                    "prerequisite_ids": [],
                },
            ]
        }
        manifest = {
            "videos": [
                {
                    "segment": "02.1",
                    "duration_seconds": 20,
                    "url": "https://example.test/1",
                }
            ]
        }
        normalized = MODULE.normalize_synthesis(result, manifest)
        concepts = normalized["concepts"]
        self.assertEqual([item["id"] for item in concepts], ["a", "b"])
        self.assertEqual(concepts[1]["evidence"], [{"segment": "02.1", "seconds": 8.0, "url": "https://example.test/1"}])
        edge_count = sum(len(item["prerequisite_ids"]) for item in concepts)
        self.assertEqual(edge_count, 1)

    def test_validate_synthesis_requires_timestamp_from_every_segment(self):
        result = {
            "article_markdown": ("正文" * 1300) + " [02.1 00:00:05](https://example.test/1?t=5s)",
            "concepts": [{"id": str(index)} for index in range(5)],
            "thirty_second_review": [],
            "learning_objectives": [],
            "course_map": [],
            "timeline": [],
            "arguments": [],
            "misconceptions": [],
            "memory_anchors": [],
            "recall_questions": [],
            "omitted_ledger": [],
        }
        with self.assertRaisesRegex(RuntimeError, "02.2"):
            MODULE.validate_synthesis(result, ["02.1", "02.2"], 10000)

    def test_analysis_publishes_valid_result_then_reuses_model_cache(self):
        events = [
            {
                "segment": "02.1",
                "local_start": 0,
                "local_end": 2,
                "text": "First segment.",
            },
            {
                "segment": "02.2",
                "local_start": 0,
                "local_end": 2,
                "text": "Second segment.",
            },
        ]
        chunks = MODULE.chunk_events(events, target_chars=1000, overlap_chars=0)
        manifest = {
            "videos": [
                {
                    "segment": "02.1",
                    "duration_seconds": 10,
                    "url": "https://example.test/1",
                },
                {
                    "segment": "02.2",
                    "duration_seconds": 10,
                    "url": "https://example.test/2",
                },
            ]
        }
        concepts = [
            {
                "id": f"concept-{index}",
                "term": f"Concept {index}",
                "brief_definition": "Definition",
                "prerequisite_ids": [],
                "evidence": [{"segment": "02.1" if index < 3 else "02.2", "seconds": 1}],
            }
            for index in range(5)
        ]
        article = (
            "完整技术讲解。" * 500
            + " [02.1 00:00:01](https://example.test/1?t=1s)"
            + " [02.2 00:00:01](https://example.test/2?t=1s)"
        )
        synthesis = {
            "title": "Lecture",
            "article_markdown": article,
            "thirty_second_review": ["review"],
            "learning_objectives": ["objective"],
            "course_map": ["map"],
            "timeline": [],
            "concepts": concepts,
            "arguments": [],
            "misconceptions": [],
            "memory_anchors": [],
            "recall_questions": [],
            "transfer_questions": [],
            "omitted_ledger": [],
        }
        extraction = {
            "coverage": [],
            "teaching_sequences": [],
            "concepts": [],
            "misconceptions": [],
            "omitted_or_low_value": [],
        }
        args = argparse.Namespace(
            base_url="https://relay.test/v1",
            api_key_env="TEST_COURSE_KEY",
            analysis_model="test-model",
            analysis_workers=1,
            analysis_timeout=30,
            refresh_analysis=False,
            overwrite_analysis=False,
            course="Course",
            lecture="lec02",
        )
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "analysis-input.md").write_text("\n".join(MODULE.event_text(item) for item in events), encoding="utf-8")
            previous = os.environ.get("TEST_COURSE_KEY")
            os.environ["TEST_COURSE_KEY"] = "secret"
            try:
                with mock.patch.object(
                    MODULE,
                    "complete_json",
                    side_effect=[(extraction, {"total_tokens": 10}), (synthesis, {"total_tokens": 20})],
                ) as first_call:
                    first_result, protected = MODULE.analyze_course(args, root, chunks, manifest)
                with mock.patch.object(
                    MODULE,
                    "complete_json",
                    side_effect=AssertionError("cache miss"),
                ) as second_call:
                    second_result, second_protected = MODULE.analyze_course(args, root, chunks, manifest)
            finally:
                if previous is None:
                    os.environ.pop("TEST_COURSE_KEY", None)
                else:
                    os.environ["TEST_COURSE_KEY"] = previous
            self.assertEqual(first_call.call_count, 2)
            second_call.assert_not_called()
            self.assertEqual(protected, [])
            self.assertIn("lecture-article.md", second_protected)
            self.assertEqual(first_result["concepts"], second_result["concepts"])
            self.assertEqual((root / "lecture-article.md").read_text(encoding="utf-8").strip(), article)

    def test_complete_text_fails_fast_on_truncation_and_passes_max_tokens(self):
        class FakeResponse:
            def __init__(self, payload: dict):
                self.payload = payload

            def __enter__(self):
                return self

            def __exit__(self, *_):
                return False

            def read(self):
                return json.dumps(self.payload).encode("utf-8")

        captured_bodies = []

        def fake_urlopen(request, timeout=0):
            captured_bodies.append(json.loads(request.data.decode("utf-8")))
            return FakeResponse(
                {"choices": [{"message": {"content": "partial..."}, "finish_reason": "length"}]}
            )

        with mock.patch.object(MODULE.urllib.request, "urlopen", side_effect=fake_urlopen) as call:
            with self.assertRaises(MODULE.ResponseTruncatedError):
                MODULE.complete_text(
                    "https://relay.test/v1", "k", "m", "sys", "usr", timeout=10, max_tokens=16384
                )
        self.assertEqual(call.call_count, 1)
        self.assertEqual(captured_bodies[0]["max_tokens"], 16384)

    def test_analyze_course_generates_plain_markdown_article_separately(self):
        events = [
            {"segment": "02.1", "local_start": 0, "local_end": 5, "text": "a"},
            {"segment": "02.2", "local_start": 0, "local_end": 5, "text": "b"},
        ]
        chunks = MODULE.chunk_events(events, target_chars=1000, overlap_chars=0)
        manifest = {
            "videos": [
                {"segment": "02.1", "duration_seconds": 10, "url": "https://example.test/1"},
                {"segment": "02.2", "duration_seconds": 10, "url": "https://example.test/2"},
            ]
        }
        article = (
            ("# 讲义标题\n\n" + "正文" * 1300)
            + " [02.1 00:00:01](https://example.test/1?t=1s)"
            + " [02.2 00:00:01](https://example.test/2?t=1s)"
        )
        concepts = [
            {
                "id": f"c{index}",
                "term": f"Concept {index}",
                "brief_definition": "definition",
                "prerequisite_ids": [],
                "evidence": [{"segment": "02.1", "seconds": 1}],
            }
            for index in range(5)
        ]
        metadata_only = {
            "title": "Lecture",
            "thirty_second_review": ["review"],
            "learning_objectives": ["objective"],
            "course_map": ["map"],
            "timeline": [],
            "concepts": concepts,
            "arguments": [],
            "misconceptions": [],
            "memory_anchors": [],
            "recall_questions": [],
            "transfer_questions": [],
            "omitted_ledger": [],
        }
        extraction = {"coverage": [], "teaching_sequences": [], "concepts": [], "misconceptions": [], "omitted_or_low_value": []}
        args = argparse.Namespace(
            base_url="https://relay.test/v1",
            api_key_env="TEST_COURSE_KEY",
            analysis_model="test-model",
            analysis_workers=1,
            analysis_timeout=30,
            analysis_max_tokens=16000,
            refresh_analysis=False,
            overwrite_analysis=False,
            course="Course",
            lecture="lec02",
        )
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "analysis-input.md").write_text("\n".join(MODULE.event_text(item) for item in events), encoding="utf-8")
            with mock.patch.dict(os.environ, {"TEST_COURSE_KEY": "secret"}):
                with (
                    mock.patch.object(
                        MODULE,
                        "complete_json",
                        side_effect=[(extraction, {"total_tokens": 10}), (metadata_only, {"total_tokens": 20})],
                    ) as json_call,
                    mock.patch.object(
                        MODULE,
                        "complete_text",
                        return_value=(f"```markdown\n{article}\n```", {"total_tokens": 30}),
                    ) as text_call,
                ):
                    result, _ = MODULE.analyze_course(args, root, chunks, manifest)
            self.assertEqual(json_call.call_count, 2)
            self.assertEqual(text_call.call_count, 1)
            self.assertEqual(result["article_markdown"], article)
            self.assertEqual((root / "lecture-article.md").read_text(encoding="utf-8").strip(), article)

    def test_metadata_cache_survives_article_failure(self):
        events = [
            {"segment": "02.1", "local_start": 0, "local_end": 5, "text": "a"},
            {"segment": "02.2", "local_start": 0, "local_end": 5, "text": "b"},
        ]
        chunks = MODULE.chunk_events(events, target_chars=1000, overlap_chars=0)
        manifest = {
            "videos": [
                {"segment": "02.1", "duration_seconds": 10, "url": "https://example.test/1"},
                {"segment": "02.2", "duration_seconds": 10, "url": "https://example.test/2"},
            ]
        }
        article = (
            ("# 标题\n\n" + "正文" * 1300)
            + " [02.1 00:00:01](https://example.test/1?t=1s)"
            + " [02.2 00:00:01](https://example.test/2?t=1s)"
        )
        concepts = [
            {
                "id": f"c{index}",
                "term": f"Concept {index}",
                "brief_definition": "definition",
                "prerequisite_ids": [],
                "evidence": [{"segment": "02.1", "seconds": 1}],
            }
            for index in range(5)
        ]
        metadata_only = {
            "title": "Lecture",
            "thirty_second_review": ["review"],
            "learning_objectives": ["objective"],
            "course_map": ["map"],
            "timeline": [],
            "concepts": concepts,
            "arguments": [],
            "misconceptions": [],
            "memory_anchors": [],
            "recall_questions": [],
            "transfer_questions": [],
            "omitted_ledger": [],
        }
        extraction = {"coverage": [], "teaching_sequences": [], "concepts": [], "misconceptions": [], "omitted_or_low_value": []}
        args = argparse.Namespace(
            base_url="https://relay.test/v1",
            api_key_env="TEST_COURSE_KEY",
            analysis_model="test-model",
            analysis_workers=1,
            analysis_timeout=30,
            refresh_analysis=False,
            overwrite_analysis=False,
            course="Course",
            lecture="lec02",
        )
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "analysis-input.md").write_text("\n".join(MODULE.event_text(item) for item in events), encoding="utf-8")
            with mock.patch.dict(os.environ, {"TEST_COURSE_KEY": "secret"}):
                with (
                    mock.patch.object(
                        MODULE,
                        "complete_json",
                        side_effect=[(extraction, {"total_tokens": 10}), (metadata_only, {"total_tokens": 20})],
                    ),
                    mock.patch.object(
                        MODULE,
                        "complete_text",
                        side_effect=MODULE.ResponseTruncatedError("truncated"),
                    ),
                ):
                    with self.assertRaises(MODULE.ResponseTruncatedError):
                        MODULE.analyze_course(args, root, chunks, manifest)
                with (
                    mock.patch.object(
                        MODULE,
                        "complete_json",
                        side_effect=AssertionError("metadata cache should have been reused"),
                    ) as json_retry,
                    mock.patch.object(
                        MODULE,
                        "complete_text",
                        return_value=(article, {"total_tokens": 30}),
                    ) as text_retry,
                ):
                    result, _ = MODULE.analyze_course(args, root, chunks, manifest)
            json_retry.assert_not_called()
            self.assertEqual(text_retry.call_count, 1)
            self.assertEqual(result["article_markdown"], article)

    def test_complete_text_retries_with_max_completion_tokens_on_400(self):
        import io
        import urllib.error

        class FakeResponse:
            def __enter__(self):
                return self

            def __exit__(self, *_):
                return False

            def read(self):
                return json.dumps({"choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}]}).encode("utf-8")

        captured = []

        def fake_urlopen(request, timeout=0):
            body = json.loads(request.data.decode("utf-8"))
            captured.append(body)
            if "max_tokens" in body:
                raise urllib.error.HTTPError(
                    request.full_url,
                    400,
                    "Bad Request",
                    {},
                    io.BytesIO(b'{"error": {"message": "Use max_completion_tokens instead of max_tokens"}}'),
                )
            return FakeResponse()

        with mock.patch.object(MODULE.urllib.request, "urlopen", side_effect=fake_urlopen):
            text, _ = MODULE.complete_text(
                "https://relay.test/v1", "k", "gpt-5", "sys", "usr", timeout=10, max_tokens=4096
            )
        self.assertEqual(text, "ok")
        self.assertEqual(len(captured), 2)
        self.assertIn("max_tokens", captured[0])
        self.assertEqual(captured[1]["max_completion_tokens"], 4096)

    def test_profile_fills_defaults_and_cli_overrides_win(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            profiles = root / "course-profiles"
            (profiles / "_defaults").mkdir(parents=True)
            (profiles / "demo").mkdir()
            (profiles / "_defaults" / "profile.json").write_text(
                json.dumps({"translation": {"argos_model_file": str(root / "m.argosmodel")}}),
                encoding="utf-8",
            )
            (profiles / "demo" / "profile.json").write_text(
                json.dumps(
                    {
                        "id": "demo",
                        "course": "CS186",
                        "tag_prefix": "cs186",
                        "paths": {"vault": str(root / "vault-from-profile")},
                        "translation": {"provider": "argos", "glossary": "computer-architecture"},
                        "batches": {},
                    }
                ),
                encoding="utf-8",
            )
            raw = ["--profile", "demo", "--profiles-dir", str(profiles)]
            args = MODULE.build_parser().parse_args(raw)
            MODULE.apply_profile_defaults(args, raw)
            self.assertEqual(args.course, "CS186")
            self.assertEqual(args.tag_prefix, "cs186")
            self.assertEqual(args.output_root, root.resolve())
            self.assertEqual(args.vault, root / "vault-from-profile")
            self.assertEqual(args.glossary, "computer-architecture")
            self.assertEqual(args.argos_model_file, root / "m.argosmodel")

            raw_override = [
                "--profile",
                "demo",
                "--profiles-dir",
                str(profiles),
                "--course",
                "CUSTOM",
                "--no-vault",
            ]
            args2 = MODULE.build_parser().parse_args(raw_override)
            MODULE.apply_profile_defaults(args2, raw_override)
            self.assertEqual(args2.course, "CUSTOM")
            self.assertIsNone(args2.vault)

    def test_video_mode_validation_slugs_and_domain_prompts(self):
        # Freeform slug sanitization & collision-resistant auto slug
        self.assertEqual(MODULE.normalize_lecture_id("../weird/slug", study_mode="video", lecture_explicit=True), "weird-slug")
        s1 = MODULE.normalize_lecture_id("lec01", study_mode="video", video_source="https://youtu.be/aaa", lecture_explicit=False)
        s2 = MODULE.normalize_lecture_id("lec01", study_mode="video", video_source="https://youtu.be/bbb", lecture_explicit=False)
        self.assertTrue(s1.startswith("video-") and s2.startswith("video-"))
        self.assertNotEqual(s1, s2)
        self.assertEqual(MODULE.segment_prefix("transformer-intro", "01", "video"), "transformer-intro-1")
        self.assertEqual(MODULE.segment_prefix("01", "01", "video"), "01-1")
        self.assertEqual(MODULE.segment_prefix("01", "01", "course"), "lec01-1")

        # Video mode accepts 1 concept and shorter article proportional to short transcript
        short_result = {
            "article_markdown": ("深入讲解核心原理与边界条件。" * 25) + " [01 00:00:05](https://example.test/v?t=5s)",
            "concepts": [{"id": "c1", "term": "C1"}],
            "thirty_second_review": ["r"],
            "learning_objectives": ["o"],
            "course_map": ["m"],
            "timeline": [],
            "arguments": [],
            "misconceptions": [],
            "memory_anchors": [],
            "recall_questions": [],
            "omitted_ledger": [],
        }
        MODULE.validate_synthesis(short_result, ["01"], 1000, study_mode="video")
        with self.assertRaisesRegex(RuntimeError, "too short"):
            MODULE.validate_synthesis(short_result, ["01"], 1000, study_mode="course")

        # Domain prompt switches perspective away from CS
        args = argparse.Namespace(course="History", lecture="video-01", domain="humanities", study_mode="video", fast_analysis=True)
        prompt = MODULE.synthesis_prompt(args, "", [], {"videos": [{"segment": "01", "duration_seconds": 60, "url": "https://example.test"}]})
        self.assertIn("1-15 core concepts", prompt)
        self.assertIn("competing viewpoints", prompt)
        self.assertNotIn("computer-systems", prompt)

    def test_chinese_captions_skip_translation_without_touching_cache_or_argos(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            pkg = root / "seg01"
            combined = root / "combined"
            pkg.mkdir()
            (pkg / "transcript.json").write_text(
                json.dumps({"segments": [{"start": 0, "end": 5, "text": "今天我们来讲线性代数中的特征值与特征向量。"}]}),
                encoding="utf-8",
            )
            manifest = {"video": {"url": "https://example.test/zh"}}
            args = argparse.Namespace(
                course="Math",
                lecture="eigen-intro",
                translation_mode="auto",
                translation_provider="openai-compatible",
                translation_model="gpt-5-mini",
                translation_base_url=None,
                translation_api_key_env="MISSING_KEY",
                base_url=None,
                api_key_env="MISSING_KEY",
                install_argos_model=False,
                target_seconds=9.0,
                max_seconds=12.0,
                workers=1,
            )
            resolved = [(MODULE.SegmentSpec("01", "https://example.test/zh"), pkg, manifest)]
            result = MODULE.translate_packages(args, resolved, combined)
            self.assertEqual(result["01"][0]["translation"], result["01"][0]["text"])
            self.assertFalse((pkg / "subtitles" / "eigen-intro-1-translation-cache.json").exists())

    def test_video_flag_conflicts_are_rejected(self):
        with self.assertRaises(SystemExit):
            MODULE.main(["--video", "a.mp4", "--segment", "01=b.mp4"])
        with self.assertRaises(SystemExit):
            MODULE.main(["--video", "a.mp4", "--study-mode", "course"])

    def test_pipeline_state_preserves_publication_stage_on_signature_change(self):
        with tempfile.TemporaryDirectory() as directory:
            manifest = Path(directory) / "pipeline-manifest.json"
            state1 = MODULE.PipelineState(manifest, "sig-1")
            state1.mark("publication", "complete", vault="/vault/lectures/lec01")
            state2 = MODULE.PipelineState(manifest, "sig-2")
            self.assertEqual(state2.payload["signature"], "sig-2")
            self.assertEqual(state2.payload["stages"]["publication"]["status"], "complete")
            self.assertEqual(state2.payload["stages"]["publication"]["vault"], "/vault/lectures/lec01")

    def test_package_matches_request_checks_refresh_whisper_language_and_frames(self):
        with tempfile.TemporaryDirectory() as directory:
            pkg = Path(directory) / "pkg"
            pkg.mkdir()
            (pkg / "manifest.json").write_text(
                json.dumps(
                    {
                        "transcript": {"source": "captions", "language": "en"},
                        "visual_evidence": {"frames": []},
                    }
                ),
                encoding="utf-8",
            )
            base = argparse.Namespace(refresh=False, force_whisper=False, language="auto", total_frames=0)
            self.assertTrue(MODULE.package_matches_request(pkg, base))
            self.assertFalse(MODULE.package_matches_request(pkg, argparse.Namespace(**vars(base) | {"refresh": True})))
            self.assertFalse(MODULE.package_matches_request(pkg, argparse.Namespace(**vars(base) | {"force_whisper": True})))
            self.assertFalse(MODULE.package_matches_request(pkg, argparse.Namespace(**vars(base) | {"language": "zh"})))
            self.assertFalse(MODULE.package_matches_request(pkg, argparse.Namespace(**vars(base) | {"total_frames": 10})))

    def test_render_cached_analysis_rejects_stale_transcript_hash(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "analysis").mkdir()
            old_transcript = "[01 00:00:01] old"
            (root / "analysis-input.md").write_text("[01 00:00:01] updated", encoding="utf-8")
            article = ("深入讲解核心机制与边界。" * 30) + " [01 00:00:01](https://example.test/v?t=1s)"
            cached = {
                "schema_version": 1,
                "study_mode": "video",
                "domain": "cs",
                "transcript_sha256": MODULE.hashlib.sha256(old_transcript.encode("utf-8")).hexdigest(),
                "result": {
                    "article_markdown": article,
                    "concepts": [{"id": "c1", "term": "C1", "brief_definition": "d", "evidence": [{"segment": "01", "seconds": 1}]}],
                    "thirty_second_review": ["r"],
                    "learning_objectives": ["o"],
                    "course_map": ["m"],
                    "timeline": [],
                    "arguments": [],
                    "misconceptions": [],
                    "memory_anchors": [],
                    "recall_questions": [],
                    "omitted_ledger": [],
                },
            }
            (root / "analysis" / "synthesis-stale.json").write_text(json.dumps(cached), encoding="utf-8")
            args = argparse.Namespace(course="C", lecture="v1", study_mode="video", domain="cs", overwrite_analysis=True)
            manifest = {"videos": [{"segment": "01", "duration_seconds": 60, "url": "https://example.test/v"}]}
            with self.assertRaisesRegex(RuntimeError, "No valid cached synthesis"):
                MODULE.render_cached_analysis(args, root, manifest)

    def test_offline_blocks_remote_translation_and_analysis(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            pkg = root / "seg01"
            pkg.mkdir()
            (pkg / "transcript.json").write_text(
                json.dumps({"segments": [{"start": 0, "end": 5, "text": "English caption requiring translation."}]}),
                encoding="utf-8",
            )
            args = argparse.Namespace(
                course="C",
                lecture="lec01",
                offline=True,
                translation_mode="translate",
                translation_provider="openai-compatible",
                translation_model="gpt-5-mini",
                translation_base_url="https://relay.test/v1",
                translation_api_key_env="KEY",
                base_url="https://relay.test/v1",
                api_key_env="KEY",
                install_argos_model=False,
                target_seconds=9.0,
                max_seconds=12.0,
                workers=1,
            )
            resolved = [(MODULE.SegmentSpec("01", "https://example.test/1"), pkg, {"video": {"url": "https://example.test/1"}})]
            with self.assertRaisesRegex(RuntimeError, "Offline mode forbids remote"):
                MODULE.translate_packages(args, resolved, root / "combined")

    def test_validate_synthesis_rejects_invalid_clock_and_empty_fields(self):
        base = {
            "article_markdown": ("深入讲解核心机制与边界。" * 30) + " [01 99:99:99](https://example.test/v?t=1s)",
            "concepts": [{"id": "c1", "term": "C1"}],
            "thirty_second_review": ["r"],
            "learning_objectives": ["o"],
            "course_map": ["m"],
            "timeline": [],
            "arguments": [],
            "misconceptions": [],
            "memory_anchors": [],
            "recall_questions": [],
            "omitted_ledger": [],
        }
        with self.assertRaisesRegex(RuntimeError, "invalid timestamp"):
            MODULE.validate_synthesis(base, ["01"], 1000, study_mode="video")

        mixed = {**base, "article_markdown": base["article_markdown"] + " [01 00:00:05](https://example.test/v?t=5s)"}
        with self.assertRaisesRegex(RuntimeError, "invalid timestamp"):
            MODULE.validate_synthesis(mixed, ["01"], 1000, study_mode="video")

        valid_clock = {**base, "article_markdown": base["article_markdown"].replace("99:99:99", "00:00:05")}
        with self.assertRaisesRegex(RuntimeError, "non-empty id and term"):
            MODULE.validate_synthesis({**valid_clock, "concepts": [{"id": "", "term": ""}]}, ["01"], 1000, study_mode="video")
        with self.assertRaisesRegex(RuntimeError, "thirty_second_review"):
            MODULE.validate_synthesis({**valid_clock, "thirty_second_review": ["   "]}, ["01"], 1000, study_mode="video")
        with self.assertRaisesRegex(RuntimeError, "out-of-range timestamp"):
            MODULE.validate_synthesis(
                {**base, "article_markdown": base["article_markdown"].replace("99:99:99", "01:00:00")},
                ["01"],
                1000,
                study_mode="video",
                segment_durations={"01": 60.0},
            )
        with self.assertRaisesRegex(RuntimeError, "learning_objectives"):
            MODULE.validate_synthesis({**valid_clock, "learning_objectives": []}, ["01"], 1000, study_mode="video")

    def test_package_matches_request_reads_acquisition_request_frames(self):
        with tempfile.TemporaryDirectory() as directory:
            pkg = Path(directory) / "pkg"
            pkg.mkdir()
            (pkg / "manifest.json").write_text(
                json.dumps(
                    {
                        "acquisition": {"request": {"frames": 7}},
                        "transcript": {"source": "captions", "language": "en"},
                        "visual_evidence": {"frames": [{"seconds": i, "path": f"f{i}.jpg"} for i in range(7)]},
                    }
                ),
                encoding="utf-8",
            )
            args = argparse.Namespace(refresh=False, force_whisper=False, language="auto", total_frames=36)
            self.assertTrue(MODULE.package_matches_request(pkg, args, expected_frames=7))
            self.assertFalse(MODULE.package_matches_request(pkg, args, expected_frames=500))

    def test_text_sha256_is_identical_for_crlf_and_lf(self):
        with tempfile.TemporaryDirectory() as directory:
            lf = Path(directory) / "lf.md"
            crlf = Path(directory) / "crlf.md"
            lf.write_bytes(b"line1\nline2\n")
            crlf.write_bytes(b"line1\r\nline2\r\n")
            self.assertEqual(MODULE.text_sha256(lf), MODULE.text_sha256(crlf))

    def test_offline_blocks_playlist_discovery_before_network(self):
        with mock.patch.object(MODULE, "discover_playlist_segments", side_effect=AssertionError("must not call network")):
            code = MODULE.main(["--offline", "--playlist", "https://example.test/pl", "--lecture", "lec01"])
        self.assertEqual(code, 1)

    def test_render_only_bypasses_acquisition_and_translation(self):
        with tempfile.TemporaryDirectory() as directory:
            combined = Path(directory) / "combined"
            (combined / "analysis").mkdir(parents=True)
            transcript = "[01 00:00:01] demo transcript"
            (combined / "analysis-input.md").write_text(transcript, encoding="utf-8")
            (combined / "manifest.json").write_text(
                json.dumps({"videos": [{"segment": "01", "duration_seconds": 60, "url": "https://example.test/v"}]}),
                encoding="utf-8",
            )
            article = ("深入讲解核心机制与边界。" * 30) + " [01 00:00:01](https://example.test/v?t=1s)"
            cached = {
                "schema_version": 1,
                "study_mode": "video",
                "domain": "cs",
                "transcript_sha256": MODULE.text_sha256(transcript),
                "result": {
                    "article_markdown": article,
                    "concepts": [{"id": "c1", "term": "C1", "brief_definition": "d", "evidence": [{"segment": "01", "seconds": 1}]}],
                    "thirty_second_review": ["r"],
                    "learning_objectives": ["o"],
                    "course_map": ["m"],
                    "timeline": [],
                    "arguments": [],
                    "misconceptions": [],
                    "memory_anchors": [],
                    "recall_questions": [],
                    "omitted_ledger": [],
                },
            }
            (combined / "analysis" / "synthesis-ok.json").write_text(json.dumps(cached), encoding="utf-8")
            with (
                mock.patch.object(MODULE, "resolve_packages", side_effect=AssertionError("must not acquire")),
                mock.patch.object(MODULE, "translate_packages", side_effect=AssertionError("must not translate")),
            ):
                code = MODULE.main(
                    ["--render-only", "--study-mode", "video", "--combined-dir", str(combined), "--overwrite-analysis"]
                )
            self.assertEqual(code, 0)
            self.assertTrue((combined / "lecture-article.md").exists())


if __name__ == "__main__":
    unittest.main()
