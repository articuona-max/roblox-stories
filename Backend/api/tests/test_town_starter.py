"""Offline tests for turning scripts into starter town plans.

Run from Backend/:
    .venv/bin/python -m unittest discover -s api/tests -t . -v
"""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from api.services.town_starter import (
    StarterError,
    role_for_speaker,
    script_from_roblox_script,
    slugify_story,
    split_sentences,
    starter_plan_from_roblox_script,
    starter_plan_from_text,
    unique_story_name,
    valid_story_name,
)

BACKEND = Path(__file__).resolve().parents[2]


class StarterTests(unittest.TestCase):
    def test_slugify_and_validation(self):
        self.assertEqual(slugify_story("The Fifth Arm!"), "the_fifth_arm")
        self.assertEqual(slugify_story("  Crème Brûlée  "), "creme_brulee")
        self.assertEqual(slugify_story("!!!"), "town_story")
        self.assertTrue(valid_story_name("the_fifth_arm"))
        self.assertTrue(valid_story_name("hear_thoughts"))
        self.assertFalse(valid_story_name("../evil"))
        self.assertFalse(valid_story_name("has space"))
        self.assertEqual(role_for_speaker("Mr. Mayor"), "mr_mayor")
        self.assertEqual(role_for_speaker(""), "narrator")

    def test_unique_name_adds_number(self):
        self.assertEqual(unique_story_name("My Town", set()), "my_town")
        self.assertEqual(unique_story_name("My Town", {"my_town"}), "my_town_2")
        self.assertEqual(
            unique_story_name("My Town", {"my_town", "my_town_2"}), "my_town_3"
        )

    def test_sentences_keep_punctuation(self):
        self.assertEqual(
            split_sentences("In this town, kids float.  Really? Yes!"),
            ["In this town, kids float.", "Really?", "Yes!"],
        )

    def test_plain_text_starter_has_one_narrator_beat_per_sentence(self):
        plan = starter_plan_from_text("In this town, kids float. Nobody can come down.")
        self.assertEqual(plan["cast"], {"narrator": "red"})
        self.assertEqual(len(plan["beats"]), 2)
        first = plan["beats"][0]
        self.assertEqual(first["text"], "In this town, kids float.")
        self.assertEqual(first["set"], "baseplate")
        self.assertEqual(first["place"], {"narrator": [-0.8, 1.2, 0]})
        self.assertEqual(first["do"][0]["face"], "neutral")

    def test_plain_text_starter_rejects_empty(self):
        with self.assertRaises(StarterError):
            starter_plan_from_text("   ")

    def test_roblox_script_maps_settings_cast_and_dialogue(self):
        script = json.loads((BACKEND / "script.json").read_text(encoding="utf-8"))
        plan = starter_plan_from_roblox_script(script)

        self.assertEqual(len(plan["beats"]), len(script["scenes"]))
        self.assertEqual(plan["cast"]["narrator"], "red")
        self.assertEqual(plan["cast"]["friend"], "remy")
        self.assertEqual(plan["cast"]["mom"], "mom")
        self.assertEqual(plan["beats"][0]["set"], "bedroom")

        # Scene 6 is spoken by the friend: narrator listens, friend speaks, both face camera-ish.
        dialogue = plan["beats"][5]
        self.assertIn("friend", dialogue["place"])
        self.assertIn("narrator", dialogue["place"])
        self.assertLess(dialogue["place"]["narrator"][0], 0)
        self.assertGreater(dialogue["place"]["friend"][0], 0)

        # Running scene starts off-stage and runs in on w0.
        running = plan["beats"][11]
        self.assertEqual(running["place"]["narrator"], [-9.0, 1.0, 0])
        self.assertTrue(any(d["do"] == "run" for d in running["do"]))

        # Every setting maps to a known town set (no invalid settings in script.json).
        self.assertEqual(
            [b["set"] for b in plan["beats"]],
            [
                "bedroom",
                "bedroom",
                "bedroom",
                "bedroom",
                "bedroom",
                "bedroom",
                "bedroom",
                "dining_room",
                "dining_room",
                "dining_room",
                "dining_room",
                "dining_room",
                "dining_room",
                "dining_room",
                "dining_room",
                "dining_room",
            ],
        )

    def test_roblox_script_text_and_errors(self):
        script = {
            "title": "Tiny",
            "scenes": [
                {"id": 1, "speaker": "narrator", "text": "First line. Still first."},
                {"id": 2, "speaker": "coach", "text": "Second line."},
            ],
        }
        self.assertEqual(
            script_from_roblox_script(script), "First line. Still first. Second line."
        )
        plan = starter_plan_from_roblox_script(script)
        self.assertEqual(len(plan["beats"]), 2)
        self.assertIn("coach", plan["cast"])
        self.assertNotEqual(plan["cast"]["coach"], plan["cast"]["narrator"])
        with self.assertRaises(StarterError):
            starter_plan_from_roblox_script({"title": "Empty", "scenes": []})
        with self.assertRaises(StarterError):
            script_from_roblox_script({"title": "Empty", "scenes": []})


if __name__ == "__main__":
    unittest.main()
