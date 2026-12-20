"""Turn a fetched transcript into an editable draft script.

The draft is a deterministic first pass: it chunks speech into short lines,
cycles through allowed camera/emotion values and promotes one line to dialogue.
A writer still rewrites it, but the shape, word budget and enums already
satisfy the rules whenever the transcript is long enough.
"""

from __future__ import annotations

from typing import Any

from scripts.validation import (
    MAX_LINE_WORDS,
    MAX_TITLE_WORDS,
    MAX_WORDS,
    MIN_WORDS,
    SENTENCE_RE,
    word_count,
)

EMOTION_CYCLE = ("shocked", "scared", "neutral", "shocked", "angry", "scared", "smug", "neutral")
CAMERA_CYCLE = ("close_up", "medium", "wide", "low_angle", "over_shoulder")
SETTING_CYCLE = ("bedroom", "living_room", "street", "school_hallway", "store", "rooftop")
SFX_CYCLE = ("vine_boom", "none", "heartbeat", "whoosh", "none", "gasp", "none", "footsteps")
DIALOGUE_MIN = 3
DIALOGUE_MAX = 6


def build_draft(transcript: dict[str, Any], max_words: int = 125) -> dict[str, Any]:
    """Build a rule-shaped draft script from a transcript payload."""
    text = (transcript.get("text") or "").strip()
    if not text:
        raise ValueError("transcript has no text to draft from")

    max_words = max(MIN_WORDS, min(MAX_WORDS, max_words))
    lines = _short_lines(text, max_words)
    if not lines:
        raise ValueError("transcript produced no usable lines")

    scenes = _scenes(lines)
    _insert_dialogue(scenes)

    title_words = (transcript.get("title") or "Untitled draft").split()
    title = " ".join(title_words[:MAX_TITLE_WORDS]).strip() or "Untitled draft"
    summary = SENTENCE_RE.split(text)[0].strip()
    if len(summary) > 160:
        summary = summary[:157].rstrip() + "..."

    return {"title": title, "hook_summary": summary, "scenes": scenes}


def _short_lines(text: str, max_words: int) -> list[str]:
    """Chunk speech into <=12-word lines, stopping once the budget is reached.

    The budget is only enforced after the minimum word count is met, so a draft
    lands inside [MIN_WORDS, MAX_WORDS] instead of stalling just below it.
    """
    lines: list[str] = []
    total = 0
    for sentence in SENTENCE_RE.split(text):
        tokens = sentence.split()
        for start in range(0, len(tokens), MAX_LINE_WORDS):
            chunk = " ".join(tokens[start : start + MAX_LINE_WORDS]).strip()
            size = word_count(chunk)
            if size == 0:
                continue
            projected = total + size
            if projected > MAX_WORDS:
                return lines
            if projected > max_words and total >= MIN_WORDS:
                return lines
            lines.append(chunk)
            total = projected
    return lines


def _scenes(lines: list[str]) -> list[dict[str, Any]]:
    scenes: list[dict[str, Any]] = []
    for index, line in enumerate(lines):
        scenes.append(
            {
                "id": index + 1,
                "speaker": "narrator",
                "text": line,
                "emotion": EMOTION_CYCLE[index % len(EMOTION_CYCLE)],
                "camera": CAMERA_CYCLE[index % len(CAMERA_CYCLE)],
                "setting": SETTING_CYCLE[index % len(SETTING_CYCLE)],
                "sfx": SFX_CYCLE[index % len(SFX_CYCLE)],
            }
        )
    # The opening scene is the hook: punch in and land a sound.
    scenes[0].update({"emotion": "shocked", "camera": "close_up", "sfx": "vine_boom"})
    return scenes


def _insert_dialogue(scenes: list[dict[str, Any]]) -> None:
    """Promote a short mid-script line, or split one, into side-character speech."""
    middle = len(scenes) // 2
    order = sorted(range(len(scenes)), key=lambda i: abs(i - middle))

    for index in order:
        if DIALOGUE_MIN <= word_count(scenes[index]["text"]) <= DIALOGUE_MAX:
            scenes[index]["speaker"] = "friend"
            _quote(scenes[index])
            return

    for index in order:
        split = _split_dialogue(scenes[index]["text"])
        if split is None:
            continue
        prefix, suffix = split
        dialogue = {
            **scenes[index],
            "text": suffix,
            "speaker": "friend",
            "emotion": "scared",
        }
        _quote(dialogue)
        scenes[index] = {**scenes[index], "text": prefix}
        scenes.insert(index + 1, dialogue)
        for position, scene in enumerate(scenes, start=1):
            scene["id"] = position
        return


def _split_dialogue(text: str) -> tuple[str, str] | None:
    """Split a line so its tail is a 3-6 word dialogue line, if possible."""
    tokens = text.split()
    for size in range(DIALOGUE_MIN, min(DIALOGUE_MAX, len(tokens) - 1) + 1):
        suffix = " ".join(tokens[-size:])
        if DIALOGUE_MIN <= word_count(suffix) <= DIALOGUE_MAX:
            prefix = " ".join(tokens[:-size])
            if word_count(prefix) >= 1:
                return prefix, suffix
    return None


def _quote(scene: dict[str, Any]) -> None:
    if not scene["text"].startswith('"'):
        scene["text"] = f'"{scene["text"]}"'
