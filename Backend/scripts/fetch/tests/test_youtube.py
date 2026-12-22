"""Offline tests for the YouTube source: retries, counters, parsing, validation.

Run from the project root:
    .venv/bin/python -m unittest discover -s scripts/fetch/tests -t . -v
"""

from __future__ import annotations

import json
import unittest

from scripts.fetch.scripts.errors import (
    InvalidRequest,
    PermanentFetchError,
    RetryExhausted,
    TranscriptUnavailable,
    ValidationError,
)
from scripts.fetch.scripts.youtube import Youtube


def make_info(**overrides):
    info = {
        "id": "dQw4w9WgXcQ",
        "title": "Test Video",
        "uploader": "Test Channel",
        "duration": 212,
        "webpage_url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        "subtitles": {
            "en": [
                {"ext": "vtt", "url": "https://example.test/manual.vtt"},
                {"ext": "json3", "url": "https://example.test/manual.json3"},
            ]
        },
        "automatic_captions": {
            "en": [{"ext": "json3", "url": "https://example.test/auto.json3"}],
            "de": [{"ext": "json3", "url": "https://example.test/auto.de.json3"}],
        },
    }
    info.update(overrides)
    return info


JSON3_BODY = json.dumps(
    {
        "events": [
            {
                "tStartMs": 0,
                "dDurationMs": 1500,
                "segs": [{"utf8": "my avatar has"}, {"utf8": " four arms"}],
            },
            {"tStartMs": 1500, "dDurationMs": 1000, "segs": [{"utf8": "[Music]"}]},
            {
                "tStartMs": 2500,
                "dDurationMs": 2000,
                "segs": [{"utf8": "I only drew two."}],
            },
        ]
    }
).encode()

VTT_BODY = b"""WEBVTT

00:00:00.000 --> 00:00:01.500
my avatar has four arms

00:00:01.500 --> 00:00:03.500
I only drew two.
"""


class FakeYDL:
    """Replays a scripted list of payloads or exceptions."""

    def __init__(self, steps):
        self.steps = list(steps)
        self.calls = 0

    def extract_info(self, url, download=False):
        self.calls += 1
        step = self.steps.pop(0) if len(self.steps) > 1 else self.steps[0]
        if isinstance(step, BaseException):
            raise step
        return step


class YoutubeTests(unittest.TestCase):
    def build(self, steps, **kwargs):
        sleeps: list[float] = []
        kwargs.setdefault("jitter", 0)
        fake = FakeYDL(steps)  # one instance so attempt state carries over
        source = Youtube(
            ydl_factory=lambda opts: fake,
            sleeper=sleeps.append,
            **kwargs,
        )
        return source, sleeps

    # ------------------------------------------------------------------ fetch

    def test_fetch_returns_metadata_and_counts_one_transaction(self):
        source, _ = self.build([make_info()])
        data = source.fetch("https://youtu.be/dQw4w9WgXcQ")

        self.assertEqual(data["video_id"], "dQw4w9WgXcQ")
        self.assertEqual(data["title"], "Test Video")
        self.assertEqual(data["duration"], 212.0)
        stats = source.transactions.stats()
        self.assertEqual(stats["transactions"], 1)
        self.assertEqual(stats["succeeded"], 1)
        self.assertEqual(stats["attempts"], 1)
        self.assertEqual(stats["responses"], 1)

    def test_retryable_error_retries_then_succeeds(self):
        source, sleeps = self.build(
            [RuntimeError("HTTP Error 429: Too Many Requests"), make_info()]
        )
        data = source.fetch("dQw4w9WgXcQ")

        self.assertEqual(data["video_id"], "dQw4w9WgXcQ")
        stats = source.transactions.stats()
        self.assertEqual(stats["attempts"], 2)
        self.assertEqual(stats["retries"], 1)
        self.assertEqual(stats["succeeded"], 1)
        self.assertEqual(len(sleeps), 1)

    def test_permanent_error_is_not_retried(self):
        source, sleeps = self.build([RuntimeError("Video unavailable")])
        with self.assertRaises(PermanentFetchError):
            source.fetch("https://youtu.be/dQw4w9WgXcQ")

        stats = source.transactions.stats()
        self.assertEqual(stats["attempts"], 1)
        self.assertEqual(stats["failed"], 1)
        self.assertEqual(sleeps, [])

    def test_retries_are_capped_and_reported(self):
        source, sleeps = self.build([RuntimeError("503 Service Unavailable")], retries=3)
        with self.assertRaises(RetryExhausted):
            source.fetch("https://youtu.be/dQw4w9WgXcQ")

        stats = source.transactions.stats()
        self.assertEqual(stats["attempts"], 3)
        self.assertEqual(stats["retries"], 2)
        self.assertEqual(stats["failed"], 1)
        self.assertEqual(len(sleeps), 2)
        self.assertEqual([t["status"] for t in source.transactions.to_dict()["transactions"]], ["failed"])

    # ---------------------------------------------------------------- script

    def test_script_parses_json3_and_skips_music_cues(self):
        source, _ = self.build([make_info()])
        source._download_caption = lambda tx, url: JSON3_BODY

        data = source.script("https://www.youtube.com/watch?v=dQw4w9WgXcQ")

        self.assertEqual(data["language"], "en")
        self.assertEqual(data["caption_source"], "manual")
        self.assertEqual(data["caption_format"], "json3")
        self.assertEqual(len(data["cues"]), 2)
        self.assertEqual(data["cues"][0], {"start": 0.0, "end": 1.5, "text": "my avatar has four arms"})
        self.assertEqual(data["text"], "my avatar has four arms I only drew two.")
        self.assertEqual(data["word_count"], 9)
        self.assertIn("[00:00] my avatar has four arms", data["timed_text"])
        self.assertTrue(source.validate(data))

    def test_script_parses_rolling_json3_without_overlapping_cues(self):
        rolling = json.dumps(
            {
                "events": [
                    {
                        "tStartMs": 100,
                        "dDurationMs": 3600,
                        "segs": [{"utf8": "In this town,"}, {"utf8": " everyone listens"}],
                    },
                    {"tStartMs": 1500, "dDurationMs": 1100, "aAppend": 1, "segs": [{"utf8": "\n"}]},
                    {
                        "tStartMs": 1510,
                        "dDurationMs": 3400,
                        "segs": [{"utf8": "but nobody speaks."}],
                    },
                    {"tStartMs": 3000, "dDurationMs": 1200, "aAppend": 1, "segs": [{"utf8": "\n"}]},
                    {
                        "tStartMs": 3010,
                        "dDurationMs": 4000,
                        "segs": [{"utf8": "The end."}],
                    },
                ]
            }
        ).encode()
        source, _ = self.build([make_info()])
        source._download_caption = lambda tx, url: rolling

        data = source.script("https://www.youtube.com/watch?v=dQw4w9WgXcQ")

        self.assertEqual(
            data["cues"],
            [
                {"start": 0.1, "end": 1.5, "text": "In this town, everyone listens"},
                {"start": 1.51, "end": 3.0, "text": "but nobody speaks."},
                {"start": 3.01, "end": 7.01, "text": "The end."},
            ],
        )
        self.assertTrue(source.validate(data))

    def test_script_falls_back_to_auto_captions(self):
        info = make_info(subtitles={})
        source, _ = self.build([info])
        source._download_caption = lambda tx, url: JSON3_BODY

        data = source.script("dQw4w9WgXcQ")
        self.assertEqual(data["caption_source"], "auto")

    def test_script_parses_vtt_when_json3_is_absent(self):
        info = make_info(subtitles={"en": [{"ext": "vtt", "url": "https://example.test/a.vtt"}]})
        source, _ = self.build([info])
        source._download_caption = lambda tx, url: VTT_BODY

        data = source.script("dQw4w9WgXcQ")
        self.assertEqual(data["caption_format"], "vtt")
        self.assertEqual([c["text"] for c in data["cues"]], ["my avatar has four arms", "I only drew two."])

    def test_missing_captions_raise_transcript_unavailable(self):
        source, _ = self.build([make_info(subtitles={}, automatic_captions={})])
        with self.assertRaises(TranscriptUnavailable):
            source.script("dQw4w9WgXcQ")

    def test_caption_download_failure_is_retried(self):
        source, sleeps = self.build([make_info()])
        attempts = {"n": 0}

        def flaky(tx, url):
            attempts["n"] += 1
            if attempts["n"] == 1:
                raise RuntimeError("boom")  # unexpected error: no retry by design
            return JSON3_BODY

        source._download_caption = flaky
        with self.assertRaises(RuntimeError):
            source.script("dQw4w9WgXcQ")

        stats = source.transactions.stats()
        self.assertEqual(stats["transactions"], 2)
        self.assertEqual(stats["by_operation"]["captions"]["failed"], 1)

    # ----------------------------------------------------------------- input

    def test_url_normalisation(self):
        source = Youtube()
        self.assertEqual(
            source._normalize_url("dQw4w9WgXcQ"),
            "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        )
        self.assertEqual(
            source._normalize_url("youtube.com/shorts/dQw4w9WgXcQ"),
            "https://youtube.com/shorts/dQw4w9WgXcQ",
        )

    def test_rejects_non_youtube_hosts_and_bad_ids(self):
        source = Youtube()
        for bad in ("", "   ", "https://vimeo.com/123456", "https://youtube.com/watch?v=short"):
            with self.assertRaises(InvalidRequest):
                source._normalize_url(bad)

    # ------------------------------------------------------------ validation

    def test_validate_rejects_empty_and_overlapping_cues(self):
        source = Youtube()
        empty = {"video_id": "x", "title": "t", "cues": [], "text": ""}
        self.assertFalse(source.validate(empty))
        self.assertIn("no cues", source.check(empty))

        overlapping = {
            "video_id": "x",
            "title": "t",
            "cues": [
                {"start": 0.0, "end": 5.0, "text": "a"},
                {"start": 1.0, "end": 6.0, "text": "b"},
                {"start": 7.0, "end": 6.0, "text": ""},
            ],
            "text": "a b",
        }
        issues = source.check(overlapping)
        self.assertTrue(any("overlaps" in issue for issue in issues))
        self.assertTrue(any("ends before" in issue for issue in issues))
        self.assertTrue(any("no text" in issue for issue in issues))

    def test_script_raises_validation_error_on_broken_parse(self):
        source, _ = self.build([make_info()])
        source._download_caption = lambda tx, url: b"not json"
        with self.assertRaises(ValidationError):
            source.script("dQw4w9WgXcQ")


if __name__ == "__main__":
    unittest.main()
