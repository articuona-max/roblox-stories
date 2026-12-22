"""Offline tests for the Town Story Engine bridge (fake engine, real subprocesses)."""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import textwrap
import time
import unittest
from pathlib import Path

from api.services.town import (
    TownBadRequest,
    TownConflict,
    TownNotFound,
    TownService,
    TownUnavailable,
    resolve_cpu_budget,
    throttle_command,
)

FAKE_ENGINE = textwrap.dedent(
    """
    import json
    import os
    import sys
    import time

    cmd = sys.argv[1]
    name = sys.argv[2] if len(sys.argv) > 2 else ""
    clip = os.path.join("bounce", "clips", name)

    if cmd == "new":
        text = sys.argv[sys.argv.index("--text") + 1]
        os.makedirs(os.path.join(clip, "audio"), exist_ok=True)
        with open(os.path.join(clip, "script.txt"), "w", encoding="utf-8") as f:
            f.write(text + "\\n")
        with open(os.path.join(clip, "story.py"), "w", encoding="utf-8") as f:
            f.write("# fake story stub\\n")
        with open(os.path.join(clip, "plan.json"), "w", encoding="utf-8") as f:
            json.dump({"cast": {}, "beats": [{"text": text, "set": "baseplate", "place": {}, "do": []}]}, f)
        print("ready:", clip)
        sys.exit(0)

    if name == "slow_story":
        print("working...", flush=True)
        time.sleep(10)
        print("done")

    if name == "fail_story":
        print("engine blew up")
        sys.exit(2)

    if cmd == "check":
        problems = 2 if name == "problems_story" else 0
        print("beat  0 b00 school_front ok" if not problems else "beat  0 PICTURE missing")
        print()
        print("%d problem(s)" % problems)
    elif cmd == "voice":
        with open(os.path.join(clip, "timings.json"), "w", encoding="utf-8") as f:
            json.dump({"duration": 12.5, "words": [], "times": []}, f)
        os.makedirs(os.path.join(clip, "audio"), exist_ok=True)
        open(os.path.join(clip, "audio", "vo.wav"), "wb").write(b"RIFFfake")
        print("voice made", len(sys.argv) - 1, "args")
    elif cmd in ("preview", "final"):
        open(os.path.join(clip, "out.mp4"), "wb").write(("fake " + cmd).encode())
        print(cmd, "rendered")
    elif cmd == "post":
        print("post done")
    else:
        print("unknown command", cmd)
        sys.exit(1)
    """
)


def wait_job(service: TownService, job_id: str, timeout: float = 8.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        job = service.get_job(job_id)
        if not job["active"]:
            return job
        time.sleep(0.02)
    raise AssertionError(f"job {job_id} did not finish within {timeout}s")


class TownServiceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "engine"
        clips = self.root / "bounce" / "clips"
        clips.mkdir(parents=True)
        (self.root / "bounce" / "tools").mkdir(parents=True)
        (self.root / "make_video.py").write_text(FAKE_ENGINE, encoding="utf-8")
        (self.root / "bounce" / "tools" / "plan_story.py").write_text("# marker\n", encoding="utf-8")

        # Fake cast + existing unmanaged engine clip.
        cast = self.root / "assets" / "avatars_classic" / "red"
        cast.mkdir(parents=True)
        (cast / "avatar.json").write_text("{}", encoding="utf-8")
        (self.root / "avatars_classic").mkdir(parents=True)
        (self.root / "avatars_classic" / "red.json").write_text(
            json.dumps({"role": "main kid"}), encoding="utf-8"
        )
        existing = clips / "engine_story"
        (existing / "audio").mkdir(parents=True)
        (existing / "script.txt").write_text("In this town, the engine already made this one.\n", encoding="utf-8")
        (existing / "plan.json").write_text(
            json.dumps(
                {
                    "cast": {"narrator": "red"},
                    "beats": [
                        {
                            "text": "In this town, the engine already made this one.",
                            "set": "park",
                            "place": {"narrator": [-1, 1, 0]},
                            "do": [{"who": "narrator", "do": "wave", "at": 0}],
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )
        (existing / "timings.json").write_text(json.dumps({"duration": 18.0}), encoding="utf-8")
        (existing / "audio" / "vo.wav").write_bytes(b"RIFF")
        (existing / "sheet_01.jpg").write_bytes(b"jpg")
        (existing / "preview_partial.mp4").write_bytes(b"partial")

        self.service = TownService(
            root=self.root,
            log_root=Path(self.tmp.name) / "logs",
            python_executable=sys.executable,
        )

    def tearDown(self):
        self.tmp.cleanup()

    def create(self, title="Test Town", text="In this town, every kid floats. Nobody can come down."):
        return self.service.create_story(title=title, script=text, target_seconds=45)

    def test_cpu_budget_and_throttled_commands(self):
        saved = {key: os.environ.get(key) for key in ("TOWN_CPU_CORES", "TOWN_CPU_NICE")}
        try:
            os.environ["TOWN_CPU_CORES"] = "1"
            os.environ["TOWN_CPU_NICE"] = "7"
            budget = resolve_cpu_budget()
            self.assertEqual(budget["count"], 1)
            self.assertEqual(budget["nice"], 7)
            self.assertEqual(len(budget["cores"]), 1)

            os.environ["TOWN_CPU_CORES"] = "not-a-number"
            os.environ["TOWN_CPU_NICE"] = "-5"
            budget = resolve_cpu_budget()
            self.assertGreaterEqual(budget["count"], 1)
            self.assertEqual(budget["nice"], 0)
        finally:
            for key, value in saved.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value

        budget = {"count": 2, "available": 8, "cores": [0, 1], "nice": 10}
        command = throttle_command(["python", "make_video.py", "check", "clip"], budget)
        self.assertEqual(command[-4:], ["python", "make_video.py", "check", "clip"])
        if shutil.which("nice"):
            self.assertIn("-n", command)
            self.assertIn("10", command)
        if shutil.which("taskset"):
            self.assertIn("-c", command)
            self.assertIn("0,1", command)

    def test_status_cast_and_listing(self):
        status = self.service.status()
        self.assertTrue(status["available"])
        self.assertEqual(status["clips_root"], str(self.root / "bounce" / "clips"))
        self.assertEqual(status["python"], sys.executable)
        self.assertEqual(status["clips_count"], 1)
        self.assertEqual(status["cpu_limit"], self.service.cpu_budget["count"])
        self.assertLessEqual(status["cpu_limit"], status["cpu_total"])
        self.assertEqual(len(status["cpu_cores"]), status["cpu_limit"])
        self.assertEqual(status["cpu_nice"], self.service.cpu_budget["nice"])

        cast = self.service.cast()
        self.assertEqual(cast, [{"name": "red", "role": "main kid"}])

        stories = self.service.list_stories()
        self.assertEqual([s["name"] for s in stories], ["engine_story"])
        summary = stories[0]
        self.assertEqual(summary["title"], "Engine Story")
        self.assertFalse(summary["managed"])
        self.assertTrue(summary["staged"])
        self.assertTrue(summary["has_voice"])
        self.assertEqual(summary["duration"], 18.0)
        self.assertEqual(summary["video_file"], "preview_partial.mp4")
        self.assertEqual(summary["video_kind"], "partial")
        self.assertIn("sheet_01.jpg", [a["name"] for a in self.service.get_story("engine_story")["artifacts"]])

    def test_unavailable_when_engine_missing(self):
        missing = TownService(root=Path(self.tmp.name) / "nope", log_root=Path(self.tmp.name) / "logs2")
        self.assertFalse(missing.status()["available"])
        self.assertIn("not found", missing.status()["reason"])
        with self.assertRaises(TownUnavailable):
            missing.list_stories()

    def test_create_from_text_and_duplicate_title(self):
        created = self.create()
        self.assertEqual(created["name"], "test_town")
        self.assertEqual(created["title"], "Test Town")
        self.assertTrue(created["managed"])
        self.assertEqual(created["source"], "text")
        self.assertEqual(created["beats"], 2)
        self.assertTrue(created["starter"])
        self.assertFalse(created["staged"])
        self.assertEqual(created["script"], "In this town, every kid floats. Nobody can come down.")
        self.assertEqual(created["target_seconds"], 45.0)
        self.assertTrue((self.root / "bounce" / "clips" / "test_town" / "story.py").is_file())
        # Starter plan replaced the engine's blank skeleton with real marks.
        first = created["plan"]["beats"][0]
        self.assertEqual(first["place"], {"narrator": [-0.8, 1.2, 0]})

        second = self.create()
        self.assertEqual(second["name"], "test_town_2")

    def test_create_from_roblox_script(self):
        roblox_script = {
            "title": "The Fifth Arm",
            "hook_summary": "An avatar grows arms.",
            "scenes": [
                {
                    "id": 1,
                    "speaker": "narrator",
                    "text": "My avatar has four arms.",
                    "emotion": "shocked",
                    "camera": "close_up",
                    "setting": "bedroom",
                    "sfx": "none",
                },
                {
                    "id": 2,
                    "speaker": "friend",
                    "text": "Dude, it waved at me.",
                    "emotion": "scared",
                    "camera": "medium",
                    "setting": "living_room",
                    "sfx": "ding",
                },
            ],
        }
        created = self.service.create_story(roblox_script=roblox_script, target_seconds=60)
        self.assertEqual(created["name"], "the_fifth_arm")
        self.assertEqual(created["source"], "roblox_script")
        self.assertEqual(created["beats"], 2)
        self.assertEqual(created["plan"]["cast"], {"narrator": "red", "friend": "remy"})
        self.assertEqual(created["plan"]["beats"][0]["set"], "bedroom")
        self.assertEqual(created["plan"]["beats"][1]["set"], "dining_room")
        self.assertEqual(created["script"], "My avatar has four arms. Dude, it waved at me.")

    def test_create_validation_errors(self):
        with self.assertRaises(TownBadRequest):
            self.service.create_story(title="", script="A long enough story text for the town engine.")
        with self.assertRaises(TownBadRequest):
            self.service.create_story(title="Short", script="Too short.")
        with self.assertRaises(TownBadRequest):
            self.service.create_story(title="Target", script="A long enough story text for the town engine.", target_seconds=500)

    def test_update_script_and_plan(self):
        created = self.create()
        name = created["name"]

        updated = self.service.update_script(name, "A brand new line for this town story. Second line here.")
        self.assertEqual(updated["script"], "A brand new line for this town story. Second line here.")

        bad_plan = {"cast": {}, "beats": []}
        with self.assertRaises(TownBadRequest):
            self.service.update_plan(name, bad_plan)
        with self.assertRaises(TownBadRequest):
            self.service.update_plan(name, {"cast": {}, "beats": [{"text": ""}]})

        plan = updated["plan"]
        plan["beats"][0]["do"].append({"who": "narrator", "do": "wave", "at": 0})
        saved = self.service.update_plan(name, plan)
        self.assertEqual(saved["plan"]["beats"][0]["do"][-1]["do"], "wave")
        self.assertFalse(saved["starter"])
        self.assertTrue(saved["staged"])

    def test_check_job_success_and_conflict(self):
        created = self.create()
        job = self.service.submit_job(created["name"], "check")
        self.assertTrue(job["active"])
        done = wait_job(self.service, job["id"])
        self.assertEqual(done["status"], "succeeded", done)
        self.assertTrue(done["ok"])
        self.assertEqual(done["summary"], "0 problem(s)")
        self.assertIn("0 problem(s)", done["output"])
        self.assertEqual(done["returncode"], 0)
        self.assertTrue(Path(done["log_file"]).is_file())

        detail = self.service.get_story(created["name"])
        self.assertTrue(detail["check"]["ok"])
        self.assertEqual(detail["check"]["problems"], 0)
        self.assertFalse(detail["starter"])
        self.assertTrue(detail["staged"])
        self.assertEqual(detail["last_job"]["id"], job["id"])
        self.assertIsNone(detail["active_job"])

        # Editing the script invalidates the saved check.
        self.service.update_script(created["name"], "A changed town line that is long enough. And one more.")
        self.assertIsNone(self.service.get_story(created["name"])["check"])

    def test_check_job_with_problems_fails_even_with_zero_exit(self):
        created = self.create(title="Problems Story")
        job = self.service.submit_job(created["name"], "check")
        done = wait_job(self.service, job["id"])
        self.assertEqual(done["returncode"], 0)
        self.assertFalse(done["ok"])
        self.assertEqual(done["status"], "failed")
        self.assertEqual(done["summary"], "2 problem(s)")
        detail = self.service.get_story(created["name"])
        self.assertFalse(detail["check"]["ok"])
        self.assertEqual(detail["check"]["problems"], 2)
        self.assertTrue(detail["starter"])
        self.assertFalse(detail["staged"])

    def test_voice_preview_post_final_jobs_update_story(self):
        created = self.create()
        name = created["name"]
        self.assertFalse(created["has_voice"])
        voice = wait_job(self.service, self.service.submit_job(name, "voice", target_seconds=33)["id"])
        self.assertEqual(voice["status"], "succeeded", voice)
        self.assertIn("--target 33", " ".join(voice["command"]))
        detail = self.service.get_story(name)
        self.assertTrue(detail["has_voice"])
        self.assertFalse(detail["voice_stale"])
        self.assertEqual(detail["duration"], 12.5)
        self.assertEqual(detail["target_seconds"], 33.0)

        # Changing the script makes the old voice stale.
        time.sleep(0.08)
        self.service.update_script(name, "Completely new narration for the town story. Second sentence now.")
        self.assertTrue(self.service.get_story(name)["voice_stale"])

        preview = wait_job(self.service, self.service.submit_job(name, "preview")["id"])
        self.assertEqual(preview["status"], "succeeded", preview)
        detail = self.service.get_story(name)
        self.assertTrue(detail["has_video"])
        self.assertEqual(detail["video_file"], "out.mp4")
        self.assertEqual(detail["video_kind"], "preview")
        self.assertFalse(detail["video_stale"])
        self.assertEqual(detail["video_url"], f"/api/town/stories/{name}/media/out.mp4")
        self.assertEqual(detail["last_render"]["kind"], "preview")

        time.sleep(0.08)
        plan = detail["plan"]
        plan["beats"][0]["set"] = "park"
        self.service.update_plan(name, plan)
        self.assertTrue(self.service.get_story(name)["video_stale"])

        final = wait_job(self.service, self.service.submit_job(name, "final")["id"])
        self.assertEqual(final["status"], "succeeded", final)
        self.assertEqual(self.service.get_story(name)["video_kind"], "final")

        post = wait_job(self.service, self.service.submit_job(name, "post")["id"])
        self.assertEqual(post["status"], "succeeded", post)
        self.assertTrue(self.service.get_story(name)["studio"]["last_post"]["ok"])

    def test_failed_job_records_last_job_without_render_metadata(self):
        created = self.create(title="Fail Story")
        job = wait_job(self.service, self.service.submit_job(created["name"], "preview")["id"])
        self.assertEqual(job["status"], "failed")
        self.assertEqual(job["returncode"], 2)
        self.assertIn("engine blew up", job["output"])
        detail = self.service.get_story(created["name"])
        self.assertEqual(detail["last_job"]["status"], "failed")
        self.assertIsNone(detail["last_render"])

    def test_active_job_conflict_and_cancel(self):
        created = self.create(title="Slow Story")
        first = self.service.submit_job(created["name"], "preview")
        with self.assertRaises(TownConflict):
            self.service.submit_job(created["name"], "check")
        self.assertEqual(self.service.get_story(created["name"])["active_job"]["id"], first["id"])
        with self.assertRaises(TownConflict):
            self.service.delete_story(created["name"])

        cancelled = self.service.cancel_job(first["id"])
        self.assertTrue(cancelled["active"])
        done = wait_job(self.service, first["id"])
        self.assertEqual(done["status"], "cancelled")
        self.assertFalse(done["ok"])
        self.assertIsNone(self.service.get_story(created["name"])["active_job"])

    def test_media_endpoint_rules(self):
        self.service.get_story("engine_story")
        self.assertEqual(
            self.service.media_path("engine_story", "preview_partial.mp4").name,
            "preview_partial.mp4",
        )
        self.assertEqual(self.service.media_path("engine_story", "sheet_01.jpg").name, "sheet_01.jpg")
        with self.assertRaises(TownBadRequest):
            self.service.media_path("engine_story", "../plan.json")
        with self.assertRaises(TownBadRequest):
            self.service.media_path("engine_story", "plan.json")
        with self.assertRaises(TownNotFound):
            self.service.media_path("engine_story", "missing.mp4")
        with self.assertRaises(TownNotFound):
            self.service.media_path("missing_story", "out.mp4")
        with self.assertRaises(TownBadRequest):
            self.service.get_story("../evil")

    def test_delete_moves_managed_story_to_trash_but_protects_engine_story(self):
        created = self.create(title="Removable Story")
        with self.assertRaises(TownConflict):
            self.service.delete_story("engine_story")
        result = self.service.delete_story(created["name"])
        self.assertTrue(result["deleted"])
        self.assertTrue(Path(result["trash_path"]).is_dir())
        self.assertFalse((self.root / "bounce" / "clips" / created["name"]).exists())
        with self.assertRaises(TownNotFound):
            self.service.get_story(created["name"])


if __name__ == "__main__":
    unittest.main()
