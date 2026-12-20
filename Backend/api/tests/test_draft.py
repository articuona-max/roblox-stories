"""Offline tests for the draft builder and validation rules.

Run from Backend/:
    .venv/bin/python -m unittest discover -s api/tests -t . -v
"""

from __future__ import annotations

import unittest

from api.services.draft import build_draft
from scripts.validation import check_script, summarise

# Roughly the length of a real 60-second video transcript.
LONG_TEXT = (
    "Last night my Roblox avatar grew a third arm while I was asleep. "
    "I woke up to a friend request from someone using my own account. "
    "The messages said come to the rooftop at midnight and bring your hands. "
    "I logged in from a different laptop and watched myself typing back. "
    "Every time I closed the laptop the avatar added another arm. "
    "I ran to the rooftop and found my best friend holding a controller. "
    "He laughed and said you were never playing alone. "
    "Then I looked down and my own hands were holding a controller I never bought. "
    "My mom opened the door and asked why I was typing on an empty keyboard. "
    "I turned the laptop around and the avatar had ten arms, all waving."
)


class DraftTests(unittest.TestCase):
    def test_long_transcript_becomes_a_valid_draft(self):
        draft = build_draft({"title": "Ten Arms at Midnight", "text": LONG_TEXT})

        self.assertEqual(check_script(draft), [])
        info = summarise(draft)
        self.assertGreaterEqual(info["words"], 100)
        self.assertLessEqual(info["words"], 130)
        self.assertLessEqual(info["longest_line"], 12)
        self.assertIn(info["dialogue_lines"], (1, 2))
        self.assertEqual(draft["title"], "Ten Arms at Midnight")
        self.assertEqual(draft["scenes"][0]["id"], 1)
        self.assertEqual(draft["scenes"][0]["sfx"], "vine_boom")
        self.assertEqual(
            [scene["id"] for scene in draft["scenes"]],
            list(range(1, len(draft["scenes"]) + 1)),
        )

    def test_short_transcript_still_produces_ordered_scenes(self):
        draft = build_draft(
            {
                "title": "Short Clip",
                "text": "I opened the app and my avatar waved back. "
                "The screen went black. Something knocked from inside the desk.",
            }
        )
        self.assertEqual(
            [scene["id"] for scene in draft["scenes"]],
            list(range(1, len(draft["scenes"]) + 1)),
        )
        issues = check_script(draft)
        self.assertTrue(any("total is" in issue for issue in issues))

    def test_empty_transcript_is_rejected(self):
        with self.assertRaises(ValueError):
            build_draft({"title": "Nothing", "text": "   "})

    def test_title_is_capped_at_six_words(self):
        draft = build_draft({"title": "One Two Three Four Five Six Seven", "text": LONG_TEXT})
        self.assertEqual(draft["title"], "One Two Three Four Five Six")

    def test_budget_bounds_are_respected(self):
        draft = build_draft({"title": "Bounds", "text": LONG_TEXT}, max_words=140)
        self.assertLessEqual(summarise(draft)["words"], 130)


if __name__ == "__main__":
    unittest.main()
