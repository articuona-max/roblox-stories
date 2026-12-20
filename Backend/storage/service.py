"""Storage facade: SQLite tracking (DB layer) plus files on disk (file layer).

Typical flow::

    storage = ShortsStorage()                       # Backend/storage/data by default
    storage.record_transcript(transcript, report)   # video + transcript + files + transactions
    storage.record_script(script, video_id=...)     # versioned script + artifact
    storage.get_video(video_id)                     # everything stored for that video
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Mapping

from scripts.validation import check_script
from storage.database import Database
from storage.file_store import STANDALONE_FOLDER, FileStore
from storage.repository import ShortsRepository

DEFAULT_ROOT = Path(__file__).resolve().parent / "data"
SLUG_RE = re.compile(r"[^a-z0-9]+")


def slugify(text: str, fallback: str = "script") -> str:
    slug = SLUG_RE.sub("-", (text or "").lower()).strip("-")
    return (slug or fallback)[:48].strip("-") or fallback


class ShortsStorage:
    def __init__(self, root: str | Path = DEFAULT_ROOT) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.db = Database(self.root / "shorts.db")
        self.files = FileStore(self.root / "files")
        self.repo = ShortsRepository(self.db)

    # --------------------------------------------------------- transcripts

    def record_transcript(
        self,
        transcript: Mapping[str, Any],
        report: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Upsert the video, store its transcript, write the JSON artifact, log transactions."""
        video = self.repo.upsert_video(transcript)
        stored_transcript = self.repo.save_transcript(video["pk"], transcript)

        name = "{}-{}.json".format(
            transcript.get("language") or "und",
            transcript.get("caption_source") or "captions",
        )
        artifact = self.files.write_json(
            video["video_id"], "transcripts", name, dict(transcript)
        )
        self.repo.add_file(
            video_pk=video["pk"],
            kind="transcript",
            rel_path=artifact.rel_path,
            size_bytes=artifact.size_bytes,
            sha256=artifact.sha256,
            mime=artifact.mime,
        )

        logged = 0
        if report:
            logged = self.repo.add_transaction_report(video["pk"], report)

        return {
            "video_pk": video["pk"],
            "video_id": video["video_id"],
            "transcript_pk": stored_transcript["pk"],
            "files": [artifact.rel_path],
            "transactions_logged": logged,
        }

    # ------------------------------------------------------------- scripts

    def record_script(
        self,
        script: Mapping[str, Any],
        *,
        video_id: str | None = None,
        source: str = "manual",
    ) -> dict[str, Any]:
        """Store a new script version (valid or not) and write its artifact."""
        video = None
        if video_id:
            video = self.repo.get_video(video_id)
            if video is None:
                raise LookupError(f"video {video_id!r} is not tracked")

        issues = check_script(dict(script))
        record = self.repo.save_script(
            script,
            video_pk=video["pk"] if video else None,
            source=source,
            valid=not issues,
        )

        folder = video["video_id"] if video else STANDALONE_FOLDER
        artifact = self.files.write_json(
            folder,
            "scripts",
            f"{slugify(record['title'])}-v{record['version']}.json",
            dict(script),
        )
        self.repo.add_file(
            video_pk=video["pk"] if video else None,
            script_pk=record["pk"],
            kind="script",
            rel_path=artifact.rel_path,
            size_bytes=artifact.size_bytes,
            sha256=artifact.sha256,
            mime=artifact.mime,
        )

        return {
            **record,
            "video_id": video["video_id"] if video else None,
            "file": artifact.rel_path,
            "errors": issues,
        }

    # -------------------------------------------------------------- queries

    def list_videos(self) -> list[dict[str, Any]]:
        return self.repo.list_videos()

    def get_video(self, video_id: str) -> dict[str, Any] | None:
        video = self.repo.get_video(video_id)
        if video is None:
            return None
        return {
            "video": video,
            "transcript": self.repo.latest_transcript(video["pk"]),
            "transcripts": self.repo.list_transcripts(video["pk"]),
            "scripts": self.repo.list_scripts(video["pk"]),
            "files": self.repo.list_files(video["pk"]),
            "transactions": self.repo.list_transactions(video["pk"]),
        }

    def delete_video(self, video_id: str) -> bool:
        """Forget a video: drop its rows, tracked files and folder on disk."""
        video = self.repo.get_video(video_id)
        if video is None:
            return False
        for record in self.repo.list_files(video["pk"]):
            try:
                self.files.delete(record["rel_path"])
            except Exception:  # noqa: BLE001 - files may already be gone
                pass
        self.repo.delete_files(video["pk"])
        self.repo.delete_scripts(video["pk"])
        deleted = self.repo.delete_video(video_id)
        self.files.remove_folder(video_id)
        return deleted

    def list_scripts(self) -> list[dict[str, Any]]:
        return self.repo.list_scripts(None)

    def get_script(self, script_pk: int) -> dict[str, Any] | None:
        return self.repo.get_script(script_pk)

    def read_file(self, rel_path: str) -> str:
        return self.files.read_text(rel_path)

    def stats(self) -> dict[str, Any]:
        return {
            "storage_root": str(self.root),
            "database": str(self.db.path),
            "counts": self.repo.counts(),
        }
