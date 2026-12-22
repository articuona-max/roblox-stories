"""Turn a plain script or Roblox Studio ``script.json`` into a starter town plan.

The Town Story Engine stages each line in ``plan.json`` (set, marks and actions).
These helpers only build a sensible first pass so Studio can create a real town
project in one click. ``make_video.py check`` still reports every staging
problem that needs an author's attention (hook motion, picture evidence, ...).
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any, Iterable, Mapping

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_]{0,47}$")
SENTENCE_RE = re.compile(r"[^.!?]+(?:[.!?]+[\"'”’)]*|$)")

SET_BY_SETTING = {
    "bedroom": "bedroom",
    "school_hallway": "school_hall",
    "street": "school_front",
    "store": "cafeteria",
    "living_room": "dining_room",
    "rooftop": "baseplate",
}

FACE_BY_EMOTION = {
    "neutral": "neutral",
    "shocked": "shock",
    "smug": "smug",
    "scared": "worried",
    "angry": "angry",
    "laughing": "happy",
    "crying": "cry",
    "running": "neutral",
}

SPEAKER_AVATAR = {
    "narrator": "red",
    "friend": "remy",
    "mom": "mom",
    "dad": "dad",
    "teacher": "teacher",
    "principal": "principal",
    "lunchlady": "lunchlady",
    "mayor": "mayor",
    "grandma": "grandma",
    "doctor": "doctor",
}

FALLBACK_AVATARS = ("jax", "mia", "theo", "nora", "ben", "lily", "milo", "ivy", "dex")


class StarterError(ValueError):
    """The title, script or Roblox script cannot seed a town project."""


def slugify_story(title: str) -> str:
    """``"The Fifth Arm!"`` -> ``"the_fifth_arm"`` (always a valid clip name)."""
    text = unicodedata.normalize("NFKD", str(title or "")).encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")
    slug = re.sub(r"_+", "_", slug)[:44].strip("_")
    return slug or "town_story"


def valid_story_name(name: str) -> bool:
    return bool(NAME_RE.match(name or ""))


def normalize_script_text(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def split_sentences(text: str) -> list[str]:
    """Split narration into beats, keeping ``Mr.``-style abbreviations is not needed here."""
    clean = normalize_script_text(text)
    if not clean:
        return []
    return [match.group(0).strip() for match in SENTENCE_RE.finditer(clean) if match.group(0).strip()]


def role_for_speaker(speaker: str) -> str:
    raw = unicodedata.normalize("NFKD", str(speaker or "narrator")).encode("ascii", "ignore").decode("ascii")
    role = re.sub(r"[^a-z0-9]+", "_", raw.lower()).strip("_") or "narrator"
    if role[0].isdigit():
        role = f"speaker_{role}"
    return role[:32]


def _avatar_for_speaker(speaker: str, used: set[str]) -> str:
    role = role_for_speaker(speaker)
    if speaker in SPEAKER_AVATAR and SPEAKER_AVATAR[speaker] not in used:
        return SPEAKER_AVATAR[speaker]
    if role in SPEAKER_AVATAR and SPEAKER_AVATAR[role] not in used:
        return SPEAKER_AVATAR[role]
    for avatar in FALLBACK_AVATARS:
        if avatar not in used:
            return avatar
    return FALLBACK_AVATARS[0]


def _cast_for_speakers(speakers: Iterable[str]) -> dict[str, str]:
    cast: dict[str, str] = {}
    used: set[str] = set()
    for speaker in speakers:
        role = role_for_speaker(speaker)
        if role in cast:
            continue
        avatar = _avatar_for_speaker(str(speaker or "narrator"), used)
        cast[role] = avatar
        used.add(avatar)
    if not cast:
        cast["narrator"] = "red"
    return cast


def _face_do(role: str, emotion: str) -> dict[str, Any]:
    return {
        "who": role,
        "do": "face",
        "face": FACE_BY_EMOTION.get(str(emotion or "neutral"), "neutral"),
        "at": 0,
    }


def _mark_for_place(running: bool, speaker_role: str, has_narrator: bool) -> tuple[dict[str, list[float]], list[dict[str, Any]]]:
    """Return ``(place, do)`` for one beat. Faces the camera; dialogue partners turn slightly inward."""
    do: list[dict[str, Any]] = []
    if speaker_role == "narrator" or not has_narrator:
        if running:
            place = {speaker_role: [-9.0, 1.0, 0]}
            do.append({"who": speaker_role, "do": "run", "to": [0.0, 1.0], "at": 0})
        else:
            place = {speaker_role: [-0.8, 1.2, 0]}
        return place, do

    # A dialogue line: the narrator listens on the left, the speaker stands on the right.
    place = {"narrator": [-2.4, 1.2, 14]}
    if running:
        place[speaker_role] = [9.0, 1.2, -10]
        do.append({"who": speaker_role, "do": "run", "to": [2.2, 1.2], "at": 0})
    else:
        place[speaker_role] = [2.4, 1.2, -14]
    return place, do


def starter_plan_from_text(text: str) -> dict[str, Any]:
    """One narrator beat per sentence on the abstract baseplate."""
    sentences = split_sentences(text)
    if not sentences:
        raise StarterError("The story text has no sentences yet.")
    if len(sentences) > 400:
        raise StarterError("The story has too many sentences for one town video (max 400).")
    beats = []
    for sentence in sentences:
        beats.append(
            {
                "text": sentence,
                "set": "baseplate",
                "place": {"narrator": [-0.8, 1.2, 0]},
                "do": [_face_do("narrator", "neutral")],
            }
        )
    return {"cast": {"narrator": "red"}, "beats": beats}


def script_from_roblox_script(script: Mapping[str, Any]) -> str:
    scenes = script.get("scenes") if isinstance(script, Mapping) else None
    if not isinstance(scenes, list) or not scenes:
        raise StarterError("The Script JSON has no scenes.")
    lines = []
    for scene in scenes:
        if not isinstance(scene, Mapping):
            raise StarterError("Every scene in the Script JSON must be an object.")
        line = normalize_script_text(str(scene.get("text") or ""))
        if line:
            lines.append(line)
    if not lines:
        raise StarterError("The Script JSON scenes have no text.")
    return " ".join(lines)


def starter_plan_from_roblox_script(script: Mapping[str, Any]) -> dict[str, Any]:
    """Map Studio scenes to town sets, cast avatars and simple marks/faces.

    It does not pretend to finish staging: hooks, props and picture evidence are
    left for ``check`` to flag so the author can complete the plan.
    """
    scenes = script.get("scenes") if isinstance(script, Mapping) else None
    if not isinstance(scenes, list) or not scenes:
        raise StarterError("The Script JSON has no scenes.")
    if len(scenes) > 400:
        raise StarterError("The Script JSON has more than 400 scenes.")

    speakers = [str(scene.get("speaker") or "narrator") for scene in scenes if isinstance(scene, Mapping)]
    if len(speakers) != len(scenes):
        raise StarterError("Every scene in the Script JSON must be an object.")
    cast = _cast_for_speakers(speakers)
    has_narrator = "narrator" in cast

    beats: list[dict[str, Any]] = []
    for scene in scenes:
        text = normalize_script_text(str(scene.get("text") or ""))
        if not text:
            continue
        speaker_role = role_for_speaker(str(scene.get("speaker") or "narrator"))
        if speaker_role not in cast:
            cast.update(_cast_for_speakers([str(scene.get("speaker") or "narrator")]))
        setting = str(scene.get("setting") or "bedroom")
        emotion = str(scene.get("emotion") or "neutral")
        running = emotion == "running"
        place, do = _mark_for_place(running, speaker_role, has_narrator)

        for role in place:
            if role == "narrator" and speaker_role != "narrator":
                do.append(_face_do("narrator", "neutral"))
            elif role == speaker_role:
                if running:
                    do.append(_face_do(role, "neutral"))
                    # tiny delay avoids two face keys on the same word when the speaker is the narrator
                else:
                    do.append(_face_do(role, emotion))

        beats.append(
            {
                "text": text,
                "set": SET_BY_SETTING.get(setting, "baseplate"),
                "place": place,
                "do": do,
            }
        )

    if not beats:
        raise StarterError("The Script JSON scenes have no text.")
    return {"cast": cast, "beats": beats}


def validate_starter_title(title: str) -> str:
    clean = normalize_script_text(title)
    if not clean:
        raise StarterError("Give the town story a title.")
    if len(clean) > 80:
        raise StarterError("Keep the title under 80 characters.")
    return clean


def unique_story_name(title: str, existing: set[str]) -> str:
    base = slugify_story(title)
    if base not in existing:
        return base
    for number in range(2, 100):
        suffix = f"_{number}"
        candidate = f"{base[: 48 - len(suffix)]}{suffix}"
        if candidate not in existing:
            return candidate
    raise StarterError("Too many stories share that title; pick a different title.")
