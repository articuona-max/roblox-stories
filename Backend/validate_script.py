#!/usr/bin/env python3
"""Validate a Shorts script against the writer rules.

    .venv/bin/python validate_script.py script.json
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from scripts.validation import check_script, summarise


def main() -> int:
    path = Path(sys.argv[1] if len(sys.argv) > 1 else "script.json")
    if not path.exists():
        print(f"FAIL  {path} does not exist")
        return 2

    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        print(f"FAIL  {path} is not valid JSON: {exc}")
        return 2

    info = summarise(data)
    print(
        f"scenes: {info['scenes']}  words: {info['words']}  "
        f"dialogue lines: {info['dialogue_lines']}"
    )

    errors = check_script(data)
    if errors:
        for error in errors:
            print(f"FAIL  {error}")
        return 1

    print("OK  script passes all rules")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
