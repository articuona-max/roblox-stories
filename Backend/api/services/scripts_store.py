"""Read and write the project's script.json atomically."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SCRIPT_PATH = PROJECT_ROOT / "script.json"


def read_script() -> dict[str, Any] | None:
    if not SCRIPT_PATH.exists():
        return None
    return json.loads(SCRIPT_PATH.read_text(encoding="utf-8"))


def write_script(data: dict[str, Any]) -> dict[str, Any]:
    payload = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    handle = tempfile.NamedTemporaryFile(
        "w", encoding="utf-8", dir=SCRIPT_PATH.parent, delete=False, suffix=".tmp"
    )
    try:
        with handle as stream:
            stream.write(payload)
        os.replace(handle.name, SCRIPT_PATH)
    except BaseException:
        Path(handle.name).unlink(missing_ok=True)
        raise
    return data
