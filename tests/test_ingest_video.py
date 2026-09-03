import importlib.util
import json
import sys
import unittest
from pathlib import Path


SCRIPT = Path(__file__).parents[1] / "scripts" / "ingest_video.py"
SPEC = importlib.util.spec_from_file_location("ingest_video", SCRIPT)
assert SPEC and SPEC.loader
MODULE = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = MODULE
SPEC.loader.exec_module(MODULE)


class TranscriptParsingTests(unittest.TestCase):
    def test_parse_json3(self):
        payload = {
            "events": [
                {"tStartMs": 1000, "dDurationMs": 500, "segs": [{"utf8": "Hello "}, {"utf8": "world"}]},
                {"tStartMs": 2000, "dDurationMs": 750, "segs": [{"utf8": "Next line"}]},
            ]
        }
        segments = MODULE.parse_json3(json.dumps(payload))
        self.assertEqual(segments[0]["text"], "Hello world")
        self.assertEqual(segments[0]["start"], 1.0)
        self.assertEqual(segments[1]["end"], 2.75)

    def test_parse_vtt(self):
        payload = """WEBVTT

00:00:01.000 --> 00:00:02.500 align:start
<c>Hello</c> world

00:00:03.000 --> 00:00:04.000
Second line
"""
        segments = MODULE.parse_vtt(payload)
        self.assertEqual([item["text"] for item in segments], ["Hello world", "Second line"])
        self.assertEqual(segments[1]["start"], 3.0)

    def test_caption_preference_manual_then_auto(self):
        info = {
            "language": "en",
            "subtitles": {"en": [{"ext": "vtt", "url": "manual"}]},
            "automatic_captions": {"zh": [{"ext": "json3", "url": "auto"}]},
        }
        selected = MODULE.pick_caption_track(info, "auto")
        self.assertEqual(selected[0], "caption")
        self.assertEqual(selected[1], "en")

    def test_scene_selection_covers_timeline(self):
        chosen = MODULE.choose_frame_times(600, [11, 90, 205, 310, 490, 580], 4)
        self.assertEqual(len(chosen), 4)
        self.assertLess(chosen[0], 150)
        self.assertGreater(chosen[-1], 450)


if __name__ == "__main__":
    unittest.main()
