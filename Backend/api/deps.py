"""Shared API dependencies: one lazily created storage facade per process."""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

from storage import ShortsStorage

BACKEND_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_STORAGE_ROOT = BACKEND_ROOT / "storage" / "data"


@lru_cache(maxsize=1)
def get_storage() -> ShortsStorage:
    root = Path(os.environ.get("SHORTS_STORAGE_DIR") or DEFAULT_STORAGE_ROOT)
    return ShortsStorage(root)


def reset_storage() -> None:
    get_storage.cache_clear()
