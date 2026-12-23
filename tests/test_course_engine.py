import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from course_study import course_engine as ENGINE
from course_study import inspect_context

SCRIPTS = Path(__file__).parents[1] / "scripts"


VIDEOS = {
    "02.1": {"url": "https://www.youtube.com/watch?v=first", "duration_seconds": 100},
    "02.2": {"url": "https://youtu.be/second", "duration_seconds": 60},
}


class SegmentHelperTests(unittest.TestCase):
    def test_subtitle_prefix_handles_numbered_and_single_videos(self):
        self.assertEqual(ENGINE.subtitle_prefix("lec02", "02.3"), "lec02-3")
        self.assertEqual(ENGINE.subtitle_prefix("lec02", "02"), "lec02-1")

    def test_timestamp_url_picks_separator(self):
        self.assertEqual(ENGINE.timestamp_url("https://www.youtube.com/watch?v=x", 12.7), "https://www.youtube.com/watch?v=x&t=12s")
        self.assertEqual(ENGINE.timestamp_url("https://youtu.be/x", 5), "https://youtu.be/x?t=5s")

    def test_require_raises_publication_error(self):
        with self.assertRaises(ENGINE.PublicationError):
            ENGINE.require(False, "boom")
        ENGINE.require(True, "unused")


class CitationTests(unittest.TestCase):
    def test_links_known_segments_with_correct_separator(self):
        text = "见 [02.1 00:01:05] 与 [02.2 00:00:30]。"
        out = ENGINE.Publisher.source_citations(text, VIDEOS)
        self.assertIn("[02.1 00:01:05](https://www.youtube.com/watch?v=first&t=65s)", out)
        self.assertIn("[02.2 00:00:30](https://youtu.be/second?t=30s)", out)

    def test_single_video_lecture_label(self):
        videos = {"07": {"url": "https://example.test/v", "duration_seconds": 50}}
        out = ENGINE.Publisher.source_citations("[07 00:00:10]", videos)
        self.assertEqual(out, "[07 00:00:10](https://example.test/v?t=10s)")

    def test_already_linked_citation_is_untouched(self):
        text = "[02.1 00:00:01](https://elsewhere)"
        self.assertEqual(ENGINE.Publisher.source_citations(text, VIDEOS), text)

    def test_unknown_segment_and_out_of_range_raise(self):
        with self.assertRaisesRegex(ENGINE.PublicationError, "unknown segment"):
            ENGINE.Publisher.source_citations("[03.1 00:00:01]", VIDEOS)
        with self.assertRaisesRegex(ENGINE.PublicationError, "past the end"):
            ENGINE.Publisher.source_citations("[02.2 00:02:00]", VIDEOS)


class ChapterCoverageTests(unittest.TestCase):
    def test_contiguous_chapters_cover_every_segment(self):
        chapters = [("02.1", 0, "intro", "core"), ("02.1", 40, "example", "support"), ("02.2", 0, "wrap", "core")]
        rows = ENGINE.Publisher.chapter_coverage("lec02", chapters, VIDEOS)
        self.assertEqual([(r["segment"], r["start_seconds"], r["end_seconds"]) for r in rows],
                         [("02.1", 0, 40), ("02.1", 40, 100), ("02.2", 0, 60)])

    def test_missing_segment_reports_clearly(self):
        with self.assertRaisesRegex(ENGINE.PublicationError, "no chapter covers segment 02.2"):
            ENGINE.Publisher.chapter_coverage("lec02", [("02.1", 0, "intro", "core")], VIDEOS)

    def test_late_start_and_reversed_chapters_fail(self):
        with self.assertRaisesRegex(ENGINE.PublicationError, "starts at 5s"):
            ENGINE.Publisher.chapter_coverage("lec02", [("02.1", 5, "a", "core"), ("02.2", 0, "b", "core")], VIDEOS)
        with self.assertRaisesRegex(ENGINE.PublicationError, "empty, reversed"):
            ENGINE.Publisher.chapter_coverage(
                "lec02", [("02.1", 0, "a", "core"), ("02.1", 50, "b", "core"), ("02.1", 30, "c", "core")], VIDEOS)

    def test_interleaved_segments_are_not_contiguous(self):
        chapters = [("02.1", 0, "a", "core"), ("02.2", 0, "b", "core"), ("02.1", 40, "c", "core")]
        with self.assertRaisesRegex(ENGINE.PublicationError, "not contiguous"):
            ENGINE.Publisher.chapter_coverage("lec02", chapters, VIDEOS)


class ManagedBlockTests(unittest.TestCase):
    def test_appends_then_replaces_only_its_block(self):
        first = ENGINE.managed("# Note\n\nhand edit", "study-lec01", "v1")
        self.assertIn("hand edit", first)
        self.assertIn("<!-- study-lec01:start -->\nv1\n<!-- study-lec01:end -->", first)
        second = ENGINE.managed(first + "\nmore hand edit", "study-lec01", "v2")
        self.assertNotIn("v1", second)
        self.assertIn("v2", second)
        self.assertIn("more hand edit", second)


class ProfileTests(unittest.TestCase):
    def test_deep_merge_keeps_unrelated_keys(self):
        merged = ENGINE.merge({"a": {"x": 1, "y": 2}, "b": 1}, {"a": {"y": 3}, "c": 4})
        self.assertEqual(merged, {"a": {"x": 1, "y": 3}, "b": 1, "c": 4})

    def test_profile_layers_apply_in_order(self):
        with tempfile.TemporaryDirectory() as directory:
            profiles = Path(directory) / "course-profiles"
            (profiles / "_defaults").mkdir(parents=True)
            (profiles / "demo").mkdir()
            (profiles / "_defaults" / "profile.json").write_text(
                json.dumps({"translation": {"provider": "openai"}, "tag_prefix": "ws"}), encoding="utf-8")
            (profiles / "demo" / "profile.json").write_text(
                json.dumps({"id": "demo", "course": "DEMO", "tag_prefix": "demo",
                            "paths": {"vault": "V1"}, "batches": {}}), encoding="utf-8")
            (profiles / "demo" / "profile.local.json").write_text(
                json.dumps({"paths": {"vault": "V2"}}), encoding="utf-8")
            profile = ENGINE.load_profile("demo", profiles=profiles)
        self.assertEqual(profile["translation"]["provider"], "openai")
        self.assertEqual(profile["translation"]["report_label"],
                         "Argos offline, selected frame contexts reviewed")
        self.assertEqual(profile["tag_prefix"], "demo")
        self.assertEqual(profile["vault"], Path("V2"))
        self.assertEqual(profile["paths"]["workspace"], ".")

    def test_missing_profile_and_batch_exit_with_message(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(SystemExit, "No profile"):
                ENGINE.load_profile("absent", profiles=Path(directory))
        with self.assertRaisesRegex(SystemExit, "no batch"):
            ENGINE.batch_for({"id": "demo", "batches": {"b": {"lectures": ["01"]}}}, "02")

    def test_find_profiles_prefers_environment(self):
        with tempfile.TemporaryDirectory() as directory:
            with mock.patch.dict(os.environ, {"COURSE_PROFILES": directory}):
                self.assertEqual(ENGINE.find_profiles(), Path(directory).resolve())


class SpecsLoadingTests(unittest.TestCase):
    def test_bundled_new_course_template_is_valid_json_specs(self):
        template = SCRIPTS.parent / "profiles" / "_new-course" / "lectures" / "lec01-03-specs.json"
        specs = ENGINE.load_specs(template)
        self.assertIn("01", specs)
        self.assertNotIn("_comment", specs)
        self.assertIn(0, specs["01"]["figures"])
        self.assertEqual(len(specs["01"]["figures"][0]), 3)

    def test_python_specs_file_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            py_path = Path(directory) / "lec01-specs.py"
            py_path.write_text("SPECS = {}\n", encoding="utf-8")
            with self.assertRaisesRegex(ENGINE.PublicationError, "Specs must be a JSON file"):
                ENGINE.load_specs(py_path)

    def test_missing_fields_and_bad_figure_key_fail_clearly(self):
        with self.assertRaisesRegex(ENGINE.PublicationError, "missing required field"):
            ENGINE.validate_specs({"01": {"title": "Only title"}}, "bad.json")

        template = SCRIPTS.parent / "profiles" / "_new-course" / "lectures" / "lec01-03-specs.json"
        data = ENGINE.read_json(template)
        data["01"]["figures"] = {"not-an-int": ["a", "b", "c"]}
        with self.assertRaisesRegex(ENGINE.PublicationError, "non-negative integer"):
            ENGINE.validate_specs(data, "bad.json")

        data = ENGINE.read_json(template)
        data["01"]["concepts"][0]["evidence"] = []
        with self.assertRaisesRegex(ENGINE.PublicationError, "evidence must be a non-empty list"):
            ENGINE.validate_specs(data, "bad.json")

    def test_parse_corrections_skips_comments_and_validates_keys(self):
        parsed = ENGINE.parse_corrections({"_comment": "notes", "02.1|12": "已校对"}, "c.json")
        self.assertEqual(parsed, {("02.1", 12.0): "已校对"})
        with self.assertRaisesRegex(ENGINE.PublicationError, "segment\\|start_seconds"):
            ENGINE.parse_corrections({"bad-key": "text"}, "c.json")
        with self.assertRaisesRegex(ENGINE.PublicationError, "non-numeric start time"):
            ENGINE.parse_corrections({"02.1|abc": "text"}, "c.json")

    def test_published_checks_target_vault_path(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            vault_a = root / "vault-a"
            vault_b = root / "vault-b"
            study_dir = root / "DEMO-lec01-study"
            study_dir.mkdir()
            ENGINE.write_json(
                study_dir / "pipeline-manifest.json",
                {"stages": {"publication": {"status": "complete", "vault": str(vault_a / "lectures" / "lec01")}}},
            )
            pub = ENGINE.Publisher.__new__(ENGINE.Publisher)
            pub.course = "DEMO"
            pub.ROOT = root
            pub.profile = {"study_dir": "{course}-{lecture}-study"}
            pub.VAULT = vault_a
            self.assertTrue(pub.published("lec01"))
            pub.VAULT = vault_b
            self.assertFalse(pub.published("lec01"))


class InspectContextTests(unittest.TestCase):
    def test_usage_message_without_arguments(self):
        with mock.patch.object(sys, "argv", ["inspect_context.py"]):
            with self.assertRaisesRegex(SystemExit, "usage"):
                inspect_context.main()


if __name__ == "__main__":
    unittest.main()
