"""Request and response models for the Shorts Studio API."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

Emotion = Literal[
    "neutral", "shocked", "smug", "scared", "angry", "laughing", "crying", "running"
]
Camera = Literal["close_up", "medium", "wide", "low_angle", "over_shoulder"]
Setting = Literal["bedroom", "school_hallway", "street", "store", "living_room", "rooftop"]
Sfx = Literal["none", "vine_boom", "whoosh", "gasp", "ding", "door_slam", "footsteps", "heartbeat"]


class Scene(BaseModel):
    id: int
    speaker: str = "narrator"
    text: str
    emotion: Emotion
    camera: Camera
    setting: Setting
    sfx: Sfx


class Script(BaseModel):
    title: str
    hook_summary: str
    scenes: list[Scene] = Field(min_length=1)


class TranscriptRequest(BaseModel):
    url: str = Field(min_length=1, max_length=300)
    languages: list[str] = Field(default_factory=lambda: ["en"], max_length=5)
    retries: int = Field(default=3, ge=1, le=6)


class DraftRequest(BaseModel):
    transcript: dict
    max_words: int = Field(default=125, ge=80, le=130)


class Cue(BaseModel):
    start: float
    end: float
    text: str


class Transcript(BaseModel):
    video_id: str
    url: str
    title: str
    channel: str = ""
    duration: float = 0.0
    upload_date: str = ""
    view_count: int | None = None
    is_live: bool = False
    thumbnail: str = ""
    has_manual_captions: bool = False
    has_auto_captions: bool = False
    language: str = ""
    caption_source: str = ""
    caption_format: str = ""
    cues: list[Cue] = Field(default_factory=list)
    text: str = ""
    word_count: int = 0
    timed_text: str = ""


class TransactionEvent(BaseModel):
    attempt: int
    outcome: str
    error: str | None = None
    at: float
    detail: dict = Field(default_factory=dict)


class TransactionResponse(BaseModel):
    id: int
    operation: str
    target: str
    attempts: int
    status: str
    error: str | None = None
    duration: float
    responses: list[dict] = Field(default_factory=list)
    events: list[TransactionEvent] = Field(default_factory=list)


class TransactionReport(BaseModel):
    stats: dict
    transactions: list[TransactionResponse] = Field(default_factory=list)


class StoredInfo(BaseModel):
    video_pk: int
    video_id: str
    transcript_pk: int
    files: list[str] = Field(default_factory=list)
    transactions_logged: int = 0


class TranscriptResponse(BaseModel):
    transcript: Transcript
    transactions: TransactionReport
    draft: Script
    stored: StoredInfo | None = None


class ValidationResponse(BaseModel):
    ok: bool
    errors: list[str] = Field(default_factory=list)
    stats: dict


class VideoSummary(BaseModel):
    pk: int
    video_id: str
    url: str = ""
    title: str = ""
    channel: str = ""
    duration: float = 0.0
    language: str = ""
    caption_source: str = ""
    word_count: int = 0
    transcript_count: int = 0
    script_count: int = 0
    latest_version: int = 0
    file_count: int = 0
    created_at: str = ""
    updated_at: str = ""


class VideoList(BaseModel):
    items: list[VideoSummary] = Field(default_factory=list)


class ScriptSummary(BaseModel):
    pk: int
    video_pk: int | None = None
    video_id: str | None = None
    title: str
    hook_summary: str = ""
    word_count: int = 0
    scene_count: int = 0
    dialogue_lines: int = 0
    valid: bool = False
    version: int = 1
    source: str = "manual"
    is_current: bool = True
    created_at: str = ""
    updated_at: str = ""


class ScriptList(BaseModel):
    items: list[ScriptSummary] = Field(default_factory=list)


# ---------------------------------------------------------------- Town Stories


TownJobAction = Literal["check", "voice", "preview", "final", "post"]


class TownStoryCreate(BaseModel):
    title: str | None = Field(default=None, max_length=80)
    script: str | None = Field(default=None, max_length=20000)
    roblox_script: Script | None = None
    target_seconds: float = Field(default=60, ge=10, le=180)


class TownScriptUpdate(BaseModel):
    text: str = Field(max_length=20000)


class TownPlanUpdate(BaseModel):
    plan: dict[str, Any]


class TownJobCreate(BaseModel):
    action: TownJobAction
    target_seconds: float | None = Field(default=None, ge=10, le=180)
