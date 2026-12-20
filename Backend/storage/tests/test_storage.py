"""Offline tests for the SQLite DB layer and the file storage layer.

Run from Backend/:
    .venv/bin/python -m unittest discover -s storage/tests -t . -v
"""

from __future__ import annotations

import json
import tempfile
import unittest
from collections import Counter
from pathlib import Path

from api.services.draft import build_draft
from api.tests.test_draft import LONG_TEXT
from storage import (
    Database,
    FileNotFoundInStore,
    FileStore,
    ShortsStorage,
    UnsafePathError,
)

VIDEO_ID = "abc123XYZ_-"

TRANSCRIPT = {
    "video_id": VIDEO_ID,
    "url": f"https://www.youtube.com/watch?v={VIDEO_ID}",
    "title": "Test Video",
    "channel": "Test Channel",
    "duration": 42.0,
    "upload_date": "20260101",
    "view_count": 12,
    "is_live": False,
    "thumbnail": "",
    "has_manual_captions": True,
    "has_auto_captions": False,
    "language": "en",
    "caption_source": "manual",
    "caption_format": "json3",
    "cues": [{"start": 0.0, "end": 1.5, "text": "hello"}],
    "text": "hello",
    "word_count": 1,
    "timed_text": "[00:00] hello",
}

REPORT = {
    "stats": {"transactions": 2, "attempts": 2, "retries": 0, "responses": 2},
    "transactions": [
        {
            "id": 1,
            "operation": "fetch",
            "target": TRANSCRIPT["url"],
            "attempts": 1,
            "status": "success",
            "error": None,
            "duration": 0.4,
            "responses": [],
            "events": [],
        },
        {
            "id": 2,
            "operation": "captions",
            "target": TRANSCRIPT["url"],
            "attempts": 2,
            "status": "success",
            "error": None,
            "duration": 0.9,
            "responses": [],
            "events": [],
        },
    ],
}


def valid_script(title: str = "Ten Arms") -> dict:
    return build_draft({"title": title, "text": LONG_TEXT})


class DatabaseTests(unittest.TestCase):
    def test_migrate_creates_tables_and_is_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "shorts.db")
            self.assertEqual(db.migrate(), 1)
            self.assertEqual(db.version(), 1)
            tables = set(db.table_names())
            self.assertTrue(
                {"videos", "transcripts", "scripts", "files", "transactions"} <= tables
            )


class FileStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = FileStore(Path(self.tmp.name) / "files")

    def tearDown(self):
        self.tmp.cleanup()

    def test_write_json_roundtrip_and_list(self):
        stored = self.store.write_json("vid1", "scripts", "ten-arms-v1.json", {"ok": True})
        self.assertEqual(stored.rel_path, "vid1/scripts/ten-arms-v1.json")
        self.assertEqual(self.store.read_json(stored.rel_path), {"ok": True})
        self.assertTrue(self.store.exists(stored.rel_path))
        self.assertEqual(self.store.size(stored.rel_path), stored.size_bytes)
        self.assertEqual(self.store.list("vid1"), ["vid1/scripts/ten-arms-v1.json"])
        self.assertTrue(self.store.delete(stored.rel_path))
        self.assertFalse(self.store.exists(stored.rel_path))

    def test_rejects_traversal_and_bad_segments(self):
        for args in (
            ("../evil", "scripts", "a.json"),
            ("vid1", "../scripts", "a.json"),
            ("vid1", "scripts", "../a.json"),
            ("vid1", "bad kind", "a.json"),
            ("vid1", "scripts", "sub/a.json"),
        ):
            with self.assertRaises(UnsafePathError, msg=args):
                self.store.write_text(*args, "x")
        for path in ("../outside", "/etc/passwd", ""):
            with self.assertRaises(UnsafePathError, msg=path):
                self.store.resolve(path)

    def test_missing_file_raises(self):
        with self.assertRaises(FileNotFoundInStore):
            self.store.read_text("vid1/scripts/missing.json")


class ShortsStorageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.storage = ShortsStorage(Path(self.tmp.name))

    def tearDown(self):
        self.tmp.cleanup()

    def test_record_transcript_persists_db_and_file(self):
        stored = self.storage.record_transcript(TRANSCRIPT, REPORT)

        self.assertEqual(stored["video_id"], VIDEO_ID)
        self.assertEqual(stored["transactions_logged"], 2)
        self.assertEqual(stored["files"], [f"{VIDEO_ID}/transcripts/en-manual.json"])

        detail = self.storage.get_video(VIDEO_ID)
        self.assertEqual(detail["video"]["title"], "Test Video")
        self.assertEqual(detail["transcript"]["cues"], TRANSCRIPT["cues"])
        self.assertEqual(detail["transcript"]["text"], "hello")
        self.assertEqual(len(detail["files"]), 1)
        self.assertEqual(detail["files"][0]["kind"], "transcript")
        self.assertEqual(len(detail["transactions"]), 2)
        self.assertEqual(detail["transactions"][0]["operation"], "captions")

        artifact = json.loads(self.storage.read_file(stored["files"][0]))
        self.assertEqual(artifact["video_id"], VIDEO_ID)

        summary = self.storage.list_videos()[0]
        self.assertEqual(summary["transcript_count"], 1)
        self.assertEqual(summary["file_count"], 1)
        self.assertEqual(summary["script_count"], 0)

    def test_refetch_updates_instead_of_duplicating(self):
        self.storage.record_transcript(TRANSCRIPT, REPORT)
        updated = dict(TRANSCRIPT, text="hello world", word_count=2)
        self.storage.record_transcript(updated, REPORT)

        detail = self.storage.get_video(VIDEO_ID)
        self.assertEqual(len(self.storage.list_videos()), 1)
        self.assertEqual(len(detail["transcripts"]), 1)
        self.assertEqual(detail["transcript"]["text"], "hello world")
        self.assertEqual(len(detail["files"]), 1)
        self.assertEqual(len(detail["transactions"]), 4)

    def test_script_versions_attach_to_video(self):
        self.storage.record_transcript(TRANSCRIPT, REPORT)

        first = self.storage.record_script(valid_script("Ten Arms"), video_id=VIDEO_ID)
        second = self.storage.record_script(valid_script("Ten Arms Two"), video_id=VIDEO_ID)

        self.assertEqual((first["version"], second["version"]), (1, 2))
        self.assertTrue(first["valid"])
        self.assertEqual(first["errors"], [])
        self.assertEqual(
            first["file"], f"{VIDEO_ID}/scripts/ten-arms-v1.json"
        )
        self.assertTrue(self.storage.files.exists(first["file"]))
        self.assertTrue(self.storage.files.exists(second["file"]))

        detail = self.storage.get_video(VIDEO_ID)
        self.assertEqual([s["version"] for s in detail["scripts"]], [2, 1])
        current = [s for s in detail["scripts"] if s["is_current"]]
        self.assertEqual([s["version"] for s in current], [2])
        self.assertEqual(
            Counter(f["kind"] for f in detail["files"]),
            Counter({"transcript": 1, "script": 2}),
        )
        self.assertEqual(detail["files"][0]["script_pk"], second["pk"])

        stored = self.storage.get_script(first["pk"])
        self.assertEqual(stored["script"]["title"], "Ten Arms")

    def test_standalone_scripts_version_by_title(self):
        first = self.storage.record_script(valid_script("Ten Arms"))
        second = self.storage.record_script(valid_script("Ten Arms"))

        self.assertIsNone(first["video_id"])
        self.assertEqual((first["version"], second["version"]), (1, 2))
        self.assertEqual(first["file"], "_standalone/scripts/ten-arms-v1.json")
        self.assertEqual(len(self.storage.list_scripts()), 1)

    def test_invalid_script_is_tracked_as_invalid(self):
        self.storage.record_transcript(TRANSCRIPT, REPORT)
        broken = {
            "title": "Too Short",
            "hook_summary": "x",
            "scenes": [
                {
                    "id": 1,
                    "speaker": "narrator",
                    "text": "only one line",
                    "emotion": "neutral",
                    "camera": "wide",
                    "setting": "street",
                    "sfx": "none",
                }
            ],
        }
        record = self.storage.record_script(broken, video_id=VIDEO_ID)

        self.assertFalse(record["valid"])
        self.assertTrue(any("total is" in error for error in record["errors"]))
        detail = self.storage.get_video(VIDEO_ID)
        self.assertFalse(detail["scripts"][0]["valid"])

    def test_unknown_video_is_rejected(self):
        with self.assertRaises(LookupError):
            self.storage.record_script(valid_script(), video_id="nope")

    def test_delete_video_removes_rows_and_folder(self):
        self.storage.record_transcript(TRANSCRIPT, REPORT)
        self.storage.record_script(valid_script(), video_id=VIDEO_ID)
        self.storage.record_script(valid_script("Loose"))

        self.assertTrue(self.storage.delete_video(VIDEO_ID))
        self.assertIsNone(self.storage.get_video(VIDEO_ID))
        self.assertFalse((self.storage.files.root / VIDEO_ID).exists())
        self.assertFalse(self.storage.delete_video(VIDEO_ID))

        # Standalone scripts survive a video deletion.
        self.assertEqual(len(self.storage.list_scripts()), 1)
        self.assertEqual(self.storage.list_videos(), [])

    def test_stats_counts_every_table(self):
        self.storage.record_transcript(TRANSCRIPT, REPORT)
        self.storage.record_script(valid_script(), video_id=VIDEO_ID)

        stats = self.storage.stats()
        self.assertEqual(stats["counts"]["videos"], 1)
        self.assertEqual(stats["counts"]["transcripts"], 1)
        self.assertEqual(stats["counts"]["scripts"], 1)
        self.assertEqual(stats["counts"]["files"], 2)
        self.assertEqual(stats["counts"]["transactions"], 2)


if __name__ == "__main__":
    unittest.main()
