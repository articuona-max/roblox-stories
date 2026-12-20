"""Filesystem storage layer: per-video folders, atomic writes, checksums.

Layout under the storage root::

    files/<video_id>/transcripts/<language>-<source>.json
    files/<video_id>/scripts/<title-slug>-v<version>.json
    files/<video_id>/artifacts/...            (free-form extras)
    files/_standalone/scripts/...             (scripts not tied to a video)

Every path is validated segment by segment, and reads resolve back inside the
root so a bad relative path can never escape.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

FOLDER_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
SEGMENT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,120}$")
STANDALONE_FOLDER = "_standalone"


class StorageError(Exception):
    """Base class for storage-layer failures."""


class UnsafePathError(StorageError):
    """A folder, kind, name or relative path would leave the storage root."""


class FileNotFoundInStore(StorageError):
    """A tracked relative path does not exist on disk."""


@dataclass(frozen=True)
class StoredFile:
    rel_path: str
    size_bytes: int
    sha256: str
    mime: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "rel_path": self.rel_path,
            "size_bytes": self.size_bytes,
            "sha256": self.sha256,
            "mime": self.mime,
        }


class FileStore:
    def __init__(self, root: str | Path) -> None:
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------- writing

    def write_json(self, folder: str, kind: str, name: str, data: Any) -> StoredFile:
        text = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
        return self.write_text(folder, kind, name, text, mime="application/json")

    def write_text(
        self,
        folder: str,
        kind: str,
        name: str,
        text: str,
        *,
        mime: str = "text/plain",
    ) -> StoredFile:
        rel_path = self.relative_path(folder, kind, name)
        target = self.root / rel_path
        target.parent.mkdir(parents=True, exist_ok=True)
        payload = text.encode("utf-8")

        handle = tempfile.NamedTemporaryFile(
            "wb", dir=target.parent, delete=False, suffix=".tmp"
        )
        try:
            with handle as stream:
                stream.write(payload)
            os.replace(handle.name, target)
        except BaseException:
            Path(handle.name).unlink(missing_ok=True)
            raise

        return StoredFile(
            rel_path=rel_path,
            size_bytes=len(payload),
            sha256=hashlib.sha256(payload).hexdigest(),
            mime=mime,
        )

    # ------------------------------------------------------------- reading

    def read_text(self, rel_path: str) -> str:
        target = self.resolve(rel_path)
        if not target.is_file():
            raise FileNotFoundInStore(rel_path)
        return target.read_text(encoding="utf-8")

    def read_json(self, rel_path: str) -> Any:
        return json.loads(self.read_text(rel_path))

    def exists(self, rel_path: str) -> bool:
        try:
            return self.resolve(rel_path).is_file()
        except UnsafePathError:
            return False

    def size(self, rel_path: str) -> int:
        target = self.resolve(rel_path)
        if not target.is_file():
            raise FileNotFoundInStore(rel_path)
        return target.stat().st_size

    def list(self, folder: str | None = None) -> list[str]:
        base = self.root if folder is None else self.resolve(folder)
        if not base.is_dir():
            return []
        found = [
            path.relative_to(self.root).as_posix()
            for path in base.rglob("*")
            if path.is_file()
        ]
        return sorted(found)

    def delete(self, rel_path: str) -> bool:
        target = self.resolve(rel_path)
        if not target.is_file():
            return False
        target.unlink()
        return True

    def remove_folder(self, folder: str) -> bool:
        """Delete a whole per-video folder (single validated path segment)."""
        if not isinstance(folder, str) or not FOLDER_RE.match(folder):
            raise UnsafePathError(f"invalid folder: {folder!r}")
        target = self.resolve(folder)
        if not target.is_dir():
            return False
        shutil.rmtree(target)
        return True

    # ------------------------------------------------------------- paths

    def relative_path(self, folder: str, kind: str, name: str) -> str:
        for label, value, pattern in (
            ("folder", folder, FOLDER_RE),
            ("kind", kind, SEGMENT_RE),
            ("name", name, SEGMENT_RE),
        ):
            if not isinstance(value, str) or not pattern.match(value):
                raise UnsafePathError(f"invalid {label}: {value!r}")
        return f"{folder}/{kind}/{name}"

    def resolve(self, rel_path: str) -> Path:
        if not isinstance(rel_path, str) or not rel_path.strip() or rel_path.startswith("/"):
            raise UnsafePathError(f"invalid relative path: {rel_path!r}")
        candidate = (self.root / rel_path).resolve()
        if candidate == self.root or not candidate.is_relative_to(self.root):
            raise UnsafePathError(f"path escapes storage root: {rel_path!r}")
        return candidate
