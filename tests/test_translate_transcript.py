import importlib.util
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
            "暂时性和吞吐率在记忆等级中很重要。",
        )
        self.assertIn("延迟（latency）", output)
        self.assertIn("吞吐量（throughput）", output)
        self.assertIn("存储层次", output)


if __name__ == "__main__":
    unittest.main()
