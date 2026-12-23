import json
import tempfile
import unittest
from pathlib import Path

from course_study import translate_transcript as MODULE

ARCH = MODULE.load_glossary("computer-architecture")


class TranslationTests(unittest.TestCase):
    def test_merge_preserves_order_and_text(self):
        source = [
            {"start": 0, "end": 2, "text": "A compiler"},
            {"start": 2, "end": 4, "text": "translates code."},
            {"start": 4, "end": 15, "text": "A new long cue."},
        ]
        merged = MODULE.merge_segments(source, target_seconds=6, max_seconds=10)
        self.assertEqual(" ".join(item["text"] for item in merged), "A compiler translates code. A new long cue.")
        self.assertEqual(merged[0]["start"], 0)
        self.assertEqual(merged[-1]["end"], 15)

    def test_srt_time(self):
        self.assertEqual(MODULE.srt_time(3661.234), "01:01:01,234")

    def test_write_bilingual_srt(self):
        cue = [{"start": 1, "end": 2.5, "text": "Cache", "translation": "缓存"}]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "out.srt"
            MODULE.write_srt(path, cue, "bilingual")
            output = path.read_text(encoding="utf-8-sig")
        self.assertIn("Cache\n缓存", output)
        self.assertIn("00:00:01,000 --> 00:00:02,500", output)

    def test_glossary_uses_source_term(self):
        output = MODULE.enforce_glossary(
            "Latency and throughput matter in a memory hierarchy.",
            "延时和吞吐率在记忆等级中很重要。",
            ARCH,
        )
        self.assertEqual(output, "延迟（latency）和吞吐量（throughput）在存储层次中很重要。")

    def test_glossary_annotates_translated_term_once_instead_of_suffix(self):
        output = MODULE.enforce_glossary("Latency is latency.", "延迟就是延迟。", ARCH)
        self.assertEqual(output, "延迟（latency）就是延迟。")

    def test_glossary_appends_only_absent_terms(self):
        output = MODULE.enforce_glossary("The latency of RAID.", "这个磁盘阵列的速度。", ARCH)
        self.assertIn("【术语：延迟（latency）；RAID】", output)

    def test_glossary_is_idempotent(self):
        once = MODULE.enforce_glossary("The latency of RAID.", "这个磁盘阵列的速度。", ARCH)
        self.assertEqual(MODULE.enforce_glossary("The latency of RAID.", once, ARCH), once)

    def test_no_glossary_by_default(self):
        text = "暂时性和吞吐率在记忆等级中很重要。"
        self.assertEqual(MODULE.enforce_glossary("Latency and throughput.", text), text)
        self.assertEqual(MODULE.enforce_glossary("Latency and throughput.", text, MODULE.load_glossary(None)), text)

    def test_temporal_wording_is_no_longer_rewritten_to_latency(self):
        output = MODULE.enforce_glossary("Temporal locality.", "暂时性局部性（locality）。", ARCH)
        self.assertIn("暂时性", output)
        self.assertNotIn("延迟", output)


class GlossaryLoadingTests(unittest.TestCase):
    def test_bare_name_and_path_resolve_to_same_glossary(self):
        by_path = MODULE.load_glossary(MODULE.GLOSSARY_DIR / "computer-architecture.json")
        self.assertEqual(by_path, ARCH)
        self.assertEqual(len(ARCH.replacements), 18)
        self.assertEqual(len(ARCH.terms), 24)

    def test_custom_file(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "db.json"
            path.write_text(json.dumps({"terms": [{"source": r"\btransaction\b", "target": "事务"}]}), encoding="utf-8")
            glossary = MODULE.load_glossary(str(path))
        self.assertEqual(glossary.replacements, ())
        self.assertEqual(MODULE.enforce_glossary("A transaction.", "一个交易。", glossary), "一个交易。【术语：事务】")

    def test_errors_are_reported(self):
        with self.assertRaisesRegex(ValueError, "bundled glossaries: computer-architecture"):
            MODULE.load_glossary("no-such-course")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "bad.json"
            path.write_text(json.dumps({"terms": [{"source": "(", "target": "x"}]}), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, r"terms\[0\] has an invalid regex"):
                MODULE.load_glossary(path)
            path.write_text(json.dumps({"terms": [{"source": "x"}]}), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "non-empty 'source' and 'target'"):
                MODULE.load_glossary(path)


class TranslateCuesGlossaryTests(unittest.TestCase):
    def test_glossary_applies_to_new_and_cached_cues(self):
        with tempfile.TemporaryDirectory() as directory:
            cache = Path(directory) / "cache.json"
            cached_text = "Latency matters."
            cache.write_text(json.dumps({MODULE.cache_key(cached_text, "argos", "en-zh"): "延时很重要。"}), encoding="utf-8")
            cues = [{"text": cached_text}, {"text": "The throughput."}]
            cues, count = MODULE.translate_cues(
                cues, cache, "argos", "en-zh", lambda value: "吞吐率。", None, None, ARCH
            )
            stored = json.loads(cache.read_text(encoding="utf-8"))
        self.assertEqual(count, 1)
        self.assertEqual(cues[0]["translation"], "延迟（latency）很重要。")
        self.assertEqual(cues[1]["translation"], "吞吐量（throughput）。")
        self.assertIn("吞吐量（throughput）。", stored.values())


class LanguageDetectionAndPassthroughTests(unittest.TestCase):
    def test_chinese_detection_distinguishes_chinese_english_japanese_korean(self):
        self.assertTrue(MODULE.is_predominantly_chinese(["今天我们来讲解操作系统中的虚拟内存机制。"]))
        self.assertTrue(MODULE.is_predominantly_chinese(["缓存命中率分析"]))
        self.assertFalse(MODULE.is_predominantly_chinese(["Today we study virtual memory in operating systems."]))
        self.assertFalse(MODULE.is_predominantly_chinese(["今日は仮想メモリとキャッシュについて説明します。"]))
        self.assertFalse(MODULE.is_predominantly_chinese(["오늘은 운영체제의 가상 메모리를 배웁니다."]))

    def test_should_skip_translation_respects_mode_override(self):
        zh_cues = [{"text": "这是一段中文课程字幕，用来测试自动检测。"}]
        en_cues = [{"text": "This is an English lecture caption for testing."}]
        self.assertTrue(MODULE.should_skip_translation("auto", zh_cues))
        self.assertFalse(MODULE.should_skip_translation("auto", en_cues))
        self.assertFalse(MODULE.should_skip_translation("translate", zh_cues))
        self.assertTrue(MODULE.should_skip_translation("none", en_cues))

    def test_single_language_srt_and_markdown_do_not_duplicate_lines(self):
        cues = MODULE.passthrough_cues([{"start": 0, "end": 3, "text": "什么是梯度下降？"}])
        with tempfile.TemporaryDirectory() as directory:
            srt_path = Path(directory) / "out.srt"
            md_path = Path(directory) / "out.md"
            MODULE.write_srt(srt_path, cues, "bilingual")
            MODULE.write_markdown(md_path, cues, "Demo", None)
            srt_text = srt_path.read_text(encoding="utf-8-sig")
            md_text = md_path.read_text(encoding="utf-8")
        self.assertEqual(srt_text.count("什么是梯度下降？"), 1)
        self.assertEqual(md_text.count("什么是梯度下降？"), 1)


if __name__ == "__main__":
    unittest.main()
