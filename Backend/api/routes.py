"""API routes: transcripts in, validated scripts and a tracked library out."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query

from api.deps import get_storage
from api.models import (
    DraftRequest,
    Script,
    ScriptList,
    TranscriptRequest,
    TranscriptResponse,
    ValidationResponse,
    VideoList,
)
from api.services import TranscriptService, build_draft
from api.services.scripts_store import SCRIPT_PATH, read_script, write_script
from scripts.fetch.scripts.errors import (
    FetchError,
    InvalidRequest,
    PermanentFetchError,
    RetryExhausted,
    TranscriptUnavailable,
    ValidationError,
)
from scripts.validation import check_script, summarise

router = APIRouter()


def _http_error(exc: FetchError) -> HTTPException:
    if isinstance(exc, InvalidRequest):
        status = 400
    elif isinstance(exc, (TranscriptUnavailable, ValidationError)):
        status = 422
    elif isinstance(exc, (RetryExhausted, PermanentFetchError)):
        status = 502
    else:
        status = 500
    return HTTPException(status_code=status, detail=str(exc))


@router.get("/health")
def health() -> dict[str, Any]:
    try:
        import yt_dlp

        version = yt_dlp.version.__version__
    except Exception:  # pragma: no cover - only without the dependency
        version = None
    return {
        "status": "ok",
        "yt_dlp": version,
        "script_path": str(SCRIPT_PATH),
        "script_exists": SCRIPT_PATH.exists(),
        "storage": get_storage().stats(),
    }


@router.post("/transcripts", response_model=TranscriptResponse)
def create_transcript(payload: TranscriptRequest) -> dict[str, Any]:
    service = TranscriptService(
        retries=payload.retries,
        languages=[language.strip() for language in payload.languages if language.strip()],
    )
    try:
        transcript, report = service.fetch(payload.url)
    except FetchError as exc:
        raise _http_error(exc) from exc

    try:
        draft = build_draft(transcript)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    stored = get_storage().record_transcript(transcript, report)
    return {
        "transcript": transcript,
        "transactions": report,
        "draft": draft,
        "stored": stored,
    }


@router.post("/drafts", response_model=Script)
def create_draft(payload: DraftRequest) -> dict[str, Any]:
    try:
        return build_draft(payload.transcript, max_words=payload.max_words)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/validate", response_model=ValidationResponse)
def validate_script(payload: Script) -> dict[str, Any]:
    data = payload.model_dump()
    errors = check_script(data)
    return {"ok": not errors, "errors": errors, "stats": summarise(data)}


@router.get("/script")
def get_script() -> dict[str, Any]:
    data = read_script()
    if data is None:
        raise HTTPException(status_code=404, detail=f"no script at {SCRIPT_PATH}")
    return data


@router.put("/script")
def save_script(
    payload: Script,
    force: bool = Query(default=False),
    video_id: str | None = Query(default=None),
) -> dict[str, Any]:
    data = payload.model_dump()
    errors = check_script(data)
    if errors and not force:
        raise HTTPException(status_code=422, detail={"errors": errors})

    storage = get_storage()
    if video_id and storage.repo.get_video(video_id) is None:
        raise HTTPException(status_code=404, detail=f"video {video_id!r} is not tracked")

    write_script(data)
    record = storage.record_script(data, video_id=video_id, source="manual")
    return {
        "saved": True,
        "path": str(SCRIPT_PATH),
        "errors": errors,
        "stats": summarise(data),
        "video_id": record["video_id"],
        "script_pk": record["pk"],
        "version": record["version"],
        "file": record["file"],
    }


@router.get("/videos", response_model=VideoList)
def list_videos() -> dict[str, Any]:
    return {"items": get_storage().list_videos()}


@router.get("/videos/{video_id}")
def get_video(video_id: str) -> dict[str, Any]:
    detail = get_storage().get_video(video_id)
    if detail is None:
        raise HTTPException(status_code=404, detail=f"video {video_id!r} is not tracked")
    return detail


@router.delete("/videos/{video_id}")
def delete_video(video_id: str) -> dict[str, Any]:
    if not get_storage().delete_video(video_id):
        raise HTTPException(status_code=404, detail=f"video {video_id!r} is not tracked")
    return {"deleted": True, "video_id": video_id}


@router.get("/scripts", response_model=ScriptList)
def list_scripts() -> dict[str, Any]:
    return {"items": get_storage().list_scripts()}


@router.get("/scripts/{script_pk}")
def get_script_by_pk(script_pk: int) -> dict[str, Any]:
    record = get_storage().get_script(script_pk)
    if record is None:
        raise HTTPException(status_code=404, detail=f"script {script_pk} does not exist")
    return record
