"""Repository layer: all SQL for videos, transcripts, scripts, files, transactions."""

from __future__ import annotations

import json
from typing import Any, Mapping

from scripts.validation import summarise
from storage.database import Database, utcnow


def _loads(value: str | None, fallback: Any) -> Any:
    if not value:
        return fallback
    try:
        return json.loads(value)
    except json.JSONDecodeError:
        return fallback


class ShortsRepository:
    def __init__(self, database: Database) -> None:
        self.db = database

    # ------------------------------------------------------------- videos

    def upsert_video(self, info: Mapping[str, Any]) -> dict[str, Any]:
        video_id = str(info.get("video_id") or "").strip()
        if not video_id:
            raise ValueError("video_id is required")
        now = utcnow()
        values = (
            video_id,
            str(info.get("url") or ""),
            str(info.get("title") or ""),
            str(info.get("channel") or ""),
            float(info.get("duration") or 0.0),
            str(info.get("upload_date") or ""),
            info.get("view_count"),
            int(bool(info.get("is_live"))),
            str(info.get("thumbnail") or ""),
            str(info.get("language") or ""),
            str(info.get("caption_source") or ""),
            str(info.get("caption_format") or ""),
            int(info.get("word_count") or 0),
            now,
            now,
        )
        with self.db.connect() as connection:
            connection.execute(
                """
                INSERT INTO videos (
                    video_id, url, title, channel, duration, upload_date, view_count,
                    is_live, thumbnail, language, caption_source, caption_format,
                    word_count, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(video_id) DO UPDATE SET
                    url = excluded.url,
                    title = excluded.title,
                    channel = excluded.channel,
                    duration = excluded.duration,
                    upload_date = excluded.upload_date,
                    view_count = excluded.view_count,
                    is_live = excluded.is_live,
                    thumbnail = excluded.thumbnail,
                    language = excluded.language,
                    caption_source = excluded.caption_source,
                    caption_format = excluded.caption_format,
                    word_count = excluded.word_count,
                    updated_at = excluded.updated_at
                """,
                values,
            )
            row = connection.execute(
                "SELECT * FROM videos WHERE video_id = ?", (video_id,)
            ).fetchone()
        return self._video_row(row)

    def get_video(self, video_id: str) -> dict[str, Any] | None:
        with self.db.connect() as connection:
            row = connection.execute(
                "SELECT * FROM videos WHERE video_id = ?", (video_id,)
            ).fetchone()
        return self._video_row(row) if row else None

    def list_videos(self, limit: int = 200, offset: int = 0) -> list[dict[str, Any]]:
        with self.db.connect() as connection:
            rows = connection.execute(
                """
                SELECT v.*,
                    (SELECT COUNT(*) FROM transcripts t WHERE t.video_pk = v.pk) AS transcript_count,
                    (SELECT COUNT(*) FROM scripts s WHERE s.video_pk = v.pk AND s.is_current = 1) AS script_count,
                    (SELECT COALESCE(MAX(s.version), 0) FROM scripts s WHERE s.video_pk = v.pk) AS latest_version,
                    (SELECT COUNT(*) FROM files f WHERE f.video_pk = v.pk) AS file_count
                FROM videos v
                ORDER BY v.updated_at DESC, v.pk DESC
                LIMIT ? OFFSET ?
                """,
                (limit, offset),
            ).fetchall()
        return [self._video_row(row) for row in rows]

    def delete_video(self, video_id: str) -> bool:
        with self.db.connect() as connection:
            cursor = connection.execute(
                "DELETE FROM videos WHERE video_id = ?", (video_id,)
            )
        return cursor.rowcount > 0

    # -------------------------------------------------------- transcripts

    def save_transcript(
        self, video_pk: int, transcript: Mapping[str, Any]
    ) -> dict[str, Any]:
        now = utcnow()
        language = str(transcript.get("language") or "")
        source = str(transcript.get("caption_source") or "")
        with self.db.connect() as connection:
            connection.execute(
                """
                INSERT INTO transcripts (
                    video_pk, language, caption_source, caption_format,
                    text, word_count, cues_json, fetched_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(video_pk, language, caption_source) DO UPDATE SET
                    caption_format = excluded.caption_format,
                    text = excluded.text,
                    word_count = excluded.word_count,
                    cues_json = excluded.cues_json,
                    fetched_at = excluded.fetched_at
                """,
                (
                    video_pk,
                    language,
                    source,
                    str(transcript.get("caption_format") or ""),
                    str(transcript.get("text") or ""),
                    int(transcript.get("word_count") or 0),
                    json.dumps(transcript.get("cues") or [], ensure_ascii=False),
                    now,
                ),
            )
            row = connection.execute(
                """
                SELECT * FROM transcripts
                WHERE video_pk = ? AND language = ? AND caption_source = ?
                """,
                (video_pk, language, source),
            ).fetchone()
        return self._transcript_row(row)

    def latest_transcript(self, video_pk: int) -> dict[str, Any] | None:
        with self.db.connect() as connection:
            row = connection.execute(
                """
                SELECT * FROM transcripts WHERE video_pk = ?
                ORDER BY fetched_at DESC, pk DESC LIMIT 1
                """,
                (video_pk,),
            ).fetchone()
        return self._transcript_row(row) if row else None

    def list_transcripts(self, video_pk: int) -> list[dict[str, Any]]:
        with self.db.connect() as connection:
            rows = connection.execute(
                "SELECT * FROM transcripts WHERE video_pk = ? ORDER BY fetched_at DESC, pk DESC",
                (video_pk,),
            ).fetchall()
        return [self._transcript_row(row, include_cues=False) for row in rows]

    # ------------------------------------------------------------ scripts

    def save_script(
        self,
        script: Mapping[str, Any],
        *,
        video_pk: int | None = None,
        source: str = "manual",
        valid: bool = True,
    ) -> dict[str, Any]:
        stats = summarise(script)
        title = str(script.get("title") or "").strip() or "Untitled"
        now = utcnow()

        with self.db.connect() as connection:
            if video_pk is not None:
                scope_sql, scope_args = "video_pk = ?", (video_pk,)
            else:
                scope_sql, scope_args = "video_pk IS NULL AND title = ?", (title,)

            current = connection.execute(
                f"SELECT COALESCE(MAX(version), 0) AS version FROM scripts WHERE {scope_sql}",
                scope_args,
            ).fetchone()
            version = int(current["version"]) + 1

            connection.execute(
                f"UPDATE scripts SET is_current = 0, updated_at = ? WHERE {scope_sql} AND is_current = 1",
                (now, *scope_args),
            )
            cursor = connection.execute(
                """
                INSERT INTO scripts (
                    video_pk, title, hook_summary, body_json, word_count, scene_count,
                    dialogue_lines, valid, version, source, is_current, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
                """,
                (
                    video_pk,
                    title,
                    str(script.get("hook_summary") or ""),
                    json.dumps(script, ensure_ascii=False),
                    stats["words"],
                    stats["scenes"],
                    stats["dialogue_lines"],
                    int(bool(valid)),
                    version,
                    source,
                    now,
                    now,
                ),
            )
            row = connection.execute(
                "SELECT * FROM scripts WHERE pk = ?", (cursor.lastrowid,)
            ).fetchone()
        return self._script_row(row)

    def get_script(self, script_pk: int) -> dict[str, Any] | None:
        with self.db.connect() as connection:
            row = connection.execute(
                """
                SELECT s.*, v.video_id AS video_id
                FROM scripts s LEFT JOIN videos v ON v.pk = s.video_pk
                WHERE s.pk = ?
                """,
                (script_pk,),
            ).fetchone()
        return self._script_row(row, include_body=True) if row else None

    def latest_script(self, video_pk: int) -> dict[str, Any] | None:
        with self.db.connect() as connection:
            row = connection.execute(
                """
                SELECT s.*, v.video_id AS video_id
                FROM scripts s LEFT JOIN videos v ON v.pk = s.video_pk
                WHERE s.video_pk = ? AND s.is_current = 1
                ORDER BY s.pk DESC LIMIT 1
                """,
                (video_pk,),
            ).fetchone()
        return self._script_row(row, include_body=True) if row else None

    def delete_scripts(self, video_pk: int) -> int:
        with self.db.connect() as connection:
            cursor = connection.execute(
                "DELETE FROM scripts WHERE video_pk = ?", (video_pk,)
            )
        return cursor.rowcount

    def list_scripts(self, video_pk: int | None = None) -> list[dict[str, Any]]:
        """Every version for a video (or all current scripts when video_pk is None)."""
        with self.db.connect() as connection:
            if video_pk is None:
                rows = connection.execute(
                    """
                    SELECT s.*, v.video_id AS video_id
                    FROM scripts s LEFT JOIN videos v ON v.pk = s.video_pk
                    WHERE s.is_current = 1
                    ORDER BY s.updated_at DESC, s.pk DESC
                    """
                ).fetchall()
            else:
                rows = connection.execute(
                    """
                    SELECT s.*, v.video_id AS video_id
                    FROM scripts s LEFT JOIN videos v ON v.pk = s.video_pk
                    WHERE s.video_pk = ?
                    ORDER BY s.version DESC, s.pk DESC
                    """,
                    (video_pk,),
                ).fetchall()
        return [self._script_row(row) for row in rows]

    # -------------------------------------------------------------- files

    def add_file(
        self,
        *,
        kind: str,
        rel_path: str,
        size_bytes: int,
        sha256: str,
        mime: str = "application/json",
        video_pk: int | None = None,
        script_pk: int | None = None,
    ) -> dict[str, Any]:
        now = utcnow()
        with self.db.connect() as connection:
            connection.execute(
                """
                INSERT INTO files (
                    video_pk, script_pk, kind, rel_path, size_bytes, sha256, mime, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(rel_path) DO UPDATE SET
                    video_pk = excluded.video_pk,
                    script_pk = excluded.script_pk,
                    kind = excluded.kind,
                    size_bytes = excluded.size_bytes,
                    sha256 = excluded.sha256,
                    mime = excluded.mime,
                    created_at = excluded.created_at
                """,
                (video_pk, script_pk, kind, rel_path, size_bytes, sha256, mime, now),
            )
            row = connection.execute(
                "SELECT * FROM files WHERE rel_path = ?", (rel_path,)
            ).fetchone()
        return dict(row)

    def get_file(self, rel_path: str) -> dict[str, Any] | None:
        with self.db.connect() as connection:
            row = connection.execute(
                "SELECT * FROM files WHERE rel_path = ?", (rel_path,)
            ).fetchone()
        return dict(row) if row else None

    def delete_files(self, video_pk: int) -> int:
        with self.db.connect() as connection:
            cursor = connection.execute(
                "DELETE FROM files WHERE video_pk = ?", (video_pk,)
            )
        return cursor.rowcount

    def list_files(self, video_pk: int | None = None) -> list[dict[str, Any]]:
        with self.db.connect() as connection:
            if video_pk is None:
                rows = connection.execute(
                    "SELECT * FROM files ORDER BY created_at DESC, pk DESC"
                ).fetchall()
            else:
                rows = connection.execute(
                    "SELECT * FROM files WHERE video_pk = ? ORDER BY created_at DESC, pk DESC",
                    (video_pk,),
                ).fetchall()
        return [dict(row) for row in rows]

    # ------------------------------------------------------- transactions

    def add_transaction_report(
        self, video_pk: int | None, report: Mapping[str, Any]
    ) -> int:
        transactions = report.get("transactions") or []
        with self.db.connect() as connection:
            for transaction in transactions:
                connection.execute(
                    """
                    INSERT INTO transactions (
                        video_pk, operation, target, status, attempts, error,
                        duration, payload_json, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        video_pk,
                        str(transaction.get("operation") or ""),
                        str(transaction.get("target") or ""),
                        str(transaction.get("status") or ""),
                        int(transaction.get("attempts") or 0),
                        transaction.get("error"),
                        float(transaction.get("duration") or 0.0),
                        json.dumps(transaction, ensure_ascii=False),
                        utcnow(),
                    ),
                )
        return len(transactions)

    def list_transactions(self, video_pk: int) -> list[dict[str, Any]]:
        with self.db.connect() as connection:
            rows = connection.execute(
                "SELECT * FROM transactions WHERE video_pk = ? ORDER BY pk DESC",
                (video_pk,),
            ).fetchall()
        return [self._transaction_row(row) for row in rows]

    # ------------------------------------------------------------ counts

    def counts(self) -> dict[str, int]:
        tables = ("videos", "transcripts", "scripts", "files", "transactions")
        with self.db.connect() as connection:
            return {
                table: int(connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
                for table in tables
            }

    # ----------------------------------------------------------- mapping

    @staticmethod
    def _video_row(row: Any) -> dict[str, Any]:
        data = dict(row)
        data["is_live"] = bool(data.get("is_live"))
        return data

    @staticmethod
    def _transcript_row(row: Any, *, include_cues: bool = True) -> dict[str, Any]:
        data = dict(row)
        cues = _loads(data.pop("cues_json", None), [])
        if include_cues:
            data["cues"] = cues
        else:
            data["cue_count"] = len(cues)
        return data

    @staticmethod
    def _script_row(row: Any, *, include_body: bool = False) -> dict[str, Any]:
        data = dict(row)
        body = _loads(data.pop("body_json", None), {})
        data["valid"] = bool(data.get("valid"))
        data["is_current"] = bool(data.get("is_current"))
        if include_body:
            data["script"] = body
        return data

    @staticmethod
    def _transaction_row(row: Any) -> dict[str, Any]:
        data = dict(row)
        payload = _loads(data.pop("payload_json", None), {})
        data["payload"] = payload
        return data
