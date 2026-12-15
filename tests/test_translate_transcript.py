import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path


SCRIPT = Path(__file__).parents[1] / "scripts" / "translate_transcript.py"
SPEC = importlib.util.spec_from_file_location("translate_transcript", SCRIPT)
assert SPEC and SPEC.loader
MODULE = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = MODULE
SPEC.loader.exec_module(MODULE)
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


if __name__ == "__main__":
    unittest.main()
