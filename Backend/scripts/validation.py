"""Single source of truth for the Shorts writer rules.

Used by the CLI validator, the API and the draft builder so every layer agrees
on the word budget, line length and allowed enum values.
"""

from __future__ import annotations

import re
from typing import Any

WORD_RE = re.compile(r"[A-Za-z0-9'’\-]+")
SENTENCE_RE = re.compile(r"(?<=[.!?])\s+")

EMOTIONS = (
    "neutral",
    "shocked",
    "smug",
    "scared",
    "angry",
    "laughing",
    "crying",
    "running",
)
CAMERAS = ("close_up", "medium", "wide", "low_angle", "over_shoulder")
SETTINGS = ("bedroom", "school_hallway", "street", "store", "living_room", "rooftop")
SFX = ("none", "vine_boom", "whoosh", "gasp", "ding", "door_slam", "footsteps", "heartbeat")

MIN_WORDS = 100
MAX_WORDS = 130
MAX_LINE_WORDS = 12
DIALOGUE_MIN_WORDS = 3
DIALOGUE_MAX_WORDS = 6
MAX_TITLE_WORDS = 6
BANNED_OPENERS = ("once upon a time", "in this story")


def word_count(text: str) -> int:
    return len(WORD_RE.findall(text or ""))


def check_script(data: Any) -> list[str]:
    """Return every rule violation in ``data``; an empty list means valid."""
    if not isinstance(data, dict):
        return ["script is not an object"]

    issues: list[str] = []

    title = data.get("title")
    if not isinstance(title, str) or not title.strip():
        issues.append("title is missing")
    elif word_count(title) > MAX_TITLE_WORDS:
        issues.append(f"title is longer than {MAX_TITLE_WORDS} words")

    summary = data.get("hook_summary")
    if not isinstance(summary, str) or not summary.strip():
        issues.append("hook_summary is missing")

    scenes = data.get("scenes")
    if not isinstance(scenes, list) or not scenes:
        return issues + ["script has no scenes"]

    total = 0
    dialogue = 0
    for index, scene in enumerate(scenes, start=1):
        if not isinstance(scene, dict):
            issues.append(f"scene {index} is not an object")
            continue
        if scene.get("id") != index:
            issues.append(f"scene {index} has id {scene.get('id')!r}")
        if not isinstance(scene.get("speaker"), str) or not scene["speaker"].strip():
            issues.append(f"scene {index} has no speaker")

        text = scene.get("text")
        if not isinstance(text, str) or not text.strip():
            issues.append(f"scene {index} has no text")
            text = ""
        words = word_count(text)
        total += words
        if words > MAX_LINE_WORDS:
            issues.append(f"scene {index} has {words} words (max {MAX_LINE_WORDS})")

        for field, allowed in (
            ("emotion", EMOTIONS),
            ("camera", CAMERAS),
            ("setting", SETTINGS),
            ("sfx", SFX),
        ):
            if scene.get(field) not in allowed:
                issues.append(f"scene {index} has invalid {field} {scene.get(field)!r}")

        if scene.get("speaker") != "narrator":
            dialogue += 1
            if not DIALOGUE_MIN_WORDS <= words <= DIALOGUE_MAX_WORDS:
                issues.append(
                    f"scene {index} dialogue is {words} words "
                    f"(expected {DIALOGUE_MIN_WORDS}-{DIALOGUE_MAX_WORDS})"
                )

    first = (scenes[0].get("text") or "").lower() if isinstance(scenes[0], dict) else ""
    for opener in BANNED_OPENERS:
        if first.startswith(opener):
            issues.append(f"scene 1 opens with banned phrase {opener!r}")

    if not MIN_WORDS <= total <= MAX_WORDS:
        issues.append(f"total is {total} words (expected {MIN_WORDS}-{MAX_WORDS})")
    if not 1 <= dialogue <= 2:
        issues.append(f"expected 1-2 dialogue lines, found {dialogue}")

    last = scenes[-1].get("text") if isinstance(scenes[-1], dict) else ""
    if isinstance(last, str) and last.strip().endswith("?"):
        issues.append("script ends on a question; end on a twist instead")

    return issues


def summarise(data: Any) -> dict[str, Any]:
    """Cheap counts for the UI: words, scenes, dialogue lines, longest line."""
    scenes = data.get("scenes") if isinstance(data, dict) else None
    scenes = scenes if isinstance(scenes, list) else []
    lines = [s for s in scenes if isinstance(s, dict)]
    words = sum(word_count(s.get("text", "")) for s in lines)
    return {
        "scenes": len(lines),
        "words": words,
        "dialogue_lines": sum(1 for s in lines if s.get("speaker") != "narrator"),
        "longest_line": max((word_count(s.get("text", "")) for s in lines), default=0),
        "budget_min": MIN_WORDS,
        "budget_max": MAX_WORDS,
    }
