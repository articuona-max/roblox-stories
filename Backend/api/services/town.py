"""Town Story Engine bridge for Shorts Studio.

The town engine stays the source of truth for clips, staging, voice and rendering.
This service discovers it, presents its clips as stories, creates starter projects,
edits ``script.txt`` / ``plan.json`` safely and runs ``make_video.py`` commands as
background jobs.
"""

from __future__ import annotations

import copy
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping

from api.services.town_starter import (
    NAME_RE,
    StarterError,
    normalize_script_text,
    starter_plan_from_roblox_script,
    starter_plan_from_text,
    script_from_roblox_script,
    unique_story_name,
    valid_story_name,
    validate_starter_title,
)

BACKEND_ROOT = Path(__file__).resolve().parents[2]
PROJECT_ROOT = BACKEND_ROOT.parent
DEFAULT_ENGINE_CANDIDATES = (
    PROJECT_ROOT.parent / "town-story-engine",
    PROJECT_ROOT / "town-story-engine",
    Path.cwd() / "town-story-engine",
    Path.cwd(),
)

JOB_ACTIONS = ("check", "voice", "preview", "final", "post")
MAX_ACTIVE_JOBS = 2
MAX_JOB_HISTORY = 80
MAX_LOG_CHARS = 64000
MEDIA_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,119}$")
MEDIA_SUFFIXES = {".mp4", ".jpg", ".jpeg", ".png", ".webm"}
DEFAULT_CPU_CORES = 4
RESERVED_CPU_CORES = 2
DEFAULT_CPU_NICE = 10


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _available_cpus() -> list[int]:
    try:
        cpus = sorted(int(cpu) for cpu in os.sched_getaffinity(0))
    except (AttributeError, OSError):
        cpus = list(range(os.cpu_count() or 1))
    return cpus or [0]


def resolve_cpu_budget() -> dict[str, Any]:
    """Cores and niceness a town engine job may use (TOWN_CPU_CORES / TOWN_CPU_NICE)."""
    available = _available_cpus()
    total = len(available)
    default_count = max(1, min(DEFAULT_CPU_CORES, total - RESERVED_CPU_CORES))
    count = default_count
    raw_cores = os.environ.get("TOWN_CPU_CORES", "").strip()
    if raw_cores:
        try:
            count = max(1, min(total, int(raw_cores)))
        except ValueError:
            count = default_count
    nice = DEFAULT_CPU_NICE
    raw_nice = os.environ.get("TOWN_CPU_NICE", "").strip()
    if raw_nice:
        try:
            nice = max(0, min(19, int(raw_nice)))
        except ValueError:
            nice = DEFAULT_CPU_NICE
    return {
        "count": count,
        "available": total,
        "cores": available[:count],
        "nice": nice,
    }


def throttle_command(command: list[str], budget: Mapping[str, Any]) -> list[str]:
    """Run an engine command niced and pinned to its CPU budget when tools allow."""
    prefix: list[str] = []
    count = int(budget.get("count") or 0)
    available = int(budget.get("available") or count)
    cores = list(budget.get("cores") or [])
    nice = int(budget.get("nice") or 0)
    nice_bin = shutil.which("nice")
    if nice_bin and nice > 0:
        prefix += [nice_bin, "-n", str(nice)]
    taskset_bin = shutil.which("taskset")
    if taskset_bin and cores and count < available:
        prefix += [taskset_bin, "-c", ",".join(str(core) for core in cores)]
    return prefix + command


def _iso_mtime(path: Path) -> str | None:
    try:
        return datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat(timespec="seconds")
    except OSError:
        return None


def _mtime(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def _read_json(path: Path, fallback: Any = None) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        return fallback


def _atomic_write(path: Path, text: str) -> None:
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, path)
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass


def _valid_engine_root(path: Path) -> bool:
    return (path / "make_video.py").is_file() and (
        path / "bounce" / "tools" / "plan_story.py"
    ).is_file()


def resolve_engine_root(root: str | Path | None = None) -> tuple[Path | None, str | None]:
    if root is not None:
        candidate = Path(root).expanduser().resolve()
        if _valid_engine_root(candidate):
            return candidate, None
        return None, f"Town engine not found at {candidate} (make_video.py + bounce/tools/plan_story.py missing)"

    env_value = os.environ.get("TOWN_ENGINE_DIR", "").strip()
    if env_value:
        candidate = Path(env_value).expanduser().resolve()
        if _valid_engine_root(candidate):
            return candidate, None
        return None, f"TOWN_ENGINE_DIR points to {candidate}, but that is not a Town Story Engine folder"

    for candidate in DEFAULT_ENGINE_CANDIDATES:
        try:
            resolved = candidate.resolve()
        except OSError:
            continue
        if _valid_engine_root(resolved):
            return resolved, None
    return None, "Town Story Engine not found (looked next to Roblox/; set TOWN_ENGINE_DIR to its folder)"


def _count_words(text: str) -> int:
    return len(re.findall(r"[A-Za-z0-9'’\-]+", text or ""))


class TownError(Exception):
    status_code = 400


class TownUnavailable(TownError):
    status_code = 503


class TownNotFound(TownError):
    status_code = 404


class TownConflict(TownError):
    status_code = 409


class TownBadRequest(TownError):
    status_code = 422


class TownService:
    def __init__(
        self,
        root: str | Path | None = None,
        *,
        log_root: str | Path | None = None,
        python_executable: str | None = None,
    ) -> None:
        self.root, self.root_problem = resolve_engine_root(root)
        self.clips = self.root / "bounce" / "clips" if self.root else None
        self.log_root = Path(log_root) if log_root else (
            BACKEND_ROOT / "storage" / "data" / "town_jobs"
        )
        self._python_override = python_executable
        self.cpu_budget = resolve_cpu_budget()
        self._python: str | None = None
        self._python_ready = False
        self._python_resolved = False
        self._meta_lock = threading.RLock()
        self._jobs_lock = threading.RLock()
        self._jobs: dict[str, dict[str, Any]] = {}
        self._active: dict[str, str] = {}

    # ------------------------------------------------------------ engine

    def _require_engine(self) -> Path:
        if self.root is None or self.clips is None:
            raise TownUnavailable(self.root_problem or "Town Story Engine is not available")
        return self.root

    def _resolve_python(self) -> str:
        if self._python_resolved and self._python:
            return self._python
        self._python_resolved = True
        if self._python_override:
            self._python = self._python_override
            self._python_ready = Path(self._python_override).exists() or bool(
                shutil.which(self._python_override)
            )
            return self._python

        candidates: list[str] = []
        env_python = os.environ.get("TOWN_ENGINE_PYTHON", "").strip()
        if env_python:
            candidates.append(env_python)
        candidates.extend(
            value
            for value in ("/usr/bin/python3", shutil.which("python3"), sys.executable, shutil.which("python"))
            if value
        )
        seen: set[str] = set()
        unique: list[str] = []
        for candidate in candidates:
            key = str(Path(candidate).resolve()) if os.path.sep in candidate else candidate
            if key not in seen:
                seen.add(key)
                unique.append(candidate)
        if env_python:
            unique = [env_python] + [c for c in unique if c != env_python]

        for candidate in unique:
            if not (Path(candidate).exists() or shutil.which(candidate)):
                continue
            try:
                probe = subprocess.run(
                    [candidate, "-c", "import edge_tts, numpy, PIL"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=8,
                    check=False,
                )
            except (OSError, subprocess.SubprocessError):
                continue
            if probe.returncode == 0:
                self._python = candidate
                self._python_ready = True
                return candidate
        self._python = unique[0] if unique else sys.executable
        self._python_ready = False
        return self._python

    def status(self) -> dict[str, Any]:
        if self.root is None or self.clips is None:
            return {
                "available": False,
                "reason": self.root_problem or "Town Story Engine is not available",
                "root": None,
                "clips_root": None,
            }
        python = self._resolve_python()
        settings = _read_json(self.root / "settings.json", {}) or {}
        blender = settings.get("blender") or shutil.which("blender") or ""
        blender_ready = bool(blender and Path(blender).exists()) or bool(shutil.which("blender"))
        ffmpeg = shutil.which("ffmpeg") or ""
        clips_count = 0
        try:
            clips_count = sum(
                1 for entry in self.clips.iterdir() if entry.is_dir() and not entry.name.startswith(".")
            )
        except OSError:
            clips_count = 0
        with self._jobs_lock:
            active_jobs = len(self._active)
        return {
            "available": True,
            "reason": None,
            "root": str(self.root),
            "clips_root": str(self.clips),
            "python": python,
            "python_ready": self._python_ready,
            "blender": blender,
            "blender_ready": blender_ready,
            "ffmpeg": ffmpeg,
            "ffmpeg_ready": bool(ffmpeg),
            "clips_count": clips_count,
            "active_jobs": active_jobs,
            "max_active_jobs": MAX_ACTIVE_JOBS,
            "cpu_cores": list(self.cpu_budget["cores"]),
            "cpu_limit": int(self.cpu_budget["count"]),
            "cpu_total": int(self.cpu_budget["available"]),
            "cpu_nice": int(self.cpu_budget["nice"]),
        }

    def cast(self) -> list[dict[str, str]]:
        root = self._require_engine()
        base = root / "assets" / "avatars_classic"
        if not base.is_dir():
            return []
        items: list[dict[str, str]] = []
        for entry in sorted(base.iterdir(), key=lambda p: p.name):
            if not entry.is_dir() or not (entry / "avatar.json").is_file():
                continue
            spec = _read_json(root / "avatars_classic" / f"{entry.name}.json", {}) or {}
            items.append({"name": entry.name, "role": str(spec.get("role") or "")})
        return items

    # ------------------------------------------------------------- stories

    def _story_dir(self, name: str) -> Path:
        self._require_engine()
        if not valid_story_name(name):
            raise TownBadRequest(f"Invalid story name {name!r}")
        assert self.clips is not None
        folder = (self.clips / name).resolve()
        if folder.parent != self.clips.resolve() or not folder.is_dir():
            raise TownNotFound(f"Town story {name!r} was not found")
        return folder

    def _read_meta(self, folder: Path) -> dict[str, Any]:
        data = _read_json(folder / "studio.json", {})
        return data if isinstance(data, dict) else {}

    def _write_meta(self, folder: Path, meta: Mapping[str, Any]) -> dict[str, Any]:
        payload = dict(meta)
        payload["updated_at"] = utcnow()
        _atomic_write(folder / "studio.json", json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
        return payload

    def _update_meta(self, folder: Path, change: Callable[[dict[str, Any]], None]) -> dict[str, Any]:
        with self._meta_lock:
            meta = self._read_meta(folder)
            change(meta)
            return self._write_meta(folder, meta)

    def _script_text(self, folder: Path, plan: Mapping[str, Any] | None = None) -> str:
        try:
            return (folder / "script.txt").read_text(encoding="utf-8").strip()
        except OSError:
            beats = plan.get("beats") if isinstance(plan, Mapping) else None
            if isinstance(beats, list):
                return " ".join(str(b.get("text") or "") for b in beats if isinstance(b, Mapping)).strip()
            return ""

    def _video_file(self, folder: Path) -> str | None:
        out = folder / "out.mp4"
        if out.is_file():
            return "out.mp4"
        candidates = [
            p
            for p in folder.glob("*.mp4")
            if p.is_file() and MEDIA_RE.match(p.name) and not p.name.startswith(".")
        ]
        if not candidates:
            return None
        candidates.sort(key=lambda p: (_mtime(p), p.name), reverse=True)
        return candidates[0].name

    def _artifacts(self, name: str, folder: Path) -> list[dict[str, Any]]:
        artifacts: list[dict[str, Any]] = []
        for entry in folder.iterdir():
            if not entry.is_file() or entry.suffix.lower() not in MEDIA_SUFFIXES:
                continue
            if not MEDIA_RE.match(entry.name):
                continue
            kind = "video" if entry.suffix.lower() in {".mp4", ".webm"} else "image"
            artifacts.append(
                {
                    "name": entry.name,
                    "kind": kind,
                    "bytes": entry.stat().st_size,
                    "updated_at": _iso_mtime(entry),
                    "url": f"/api/town/stories/{name}/media/{entry.name}",
                }
            )
        artifacts.sort(
            key=lambda a: (
                0 if a["name"] == "out.mp4" else 1,
                0 if a["kind"] == "video" else 1,
                a["name"],
            )
        )
        return artifacts

    @staticmethod
    def _title(name: str, meta: Mapping[str, Any]) -> str:
        title = str(meta.get("title") or "").strip()
        if title:
            return title
        return " ".join(part.capitalize() for part in name.split("_"))

    @staticmethod
    def _beats_summary(plan: Any) -> tuple[list[dict[str, Any]], bool]:
        if not isinstance(plan, dict) or not isinstance(plan.get("beats"), list):
            return [], False
        beats = [b for b in plan["beats"] if isinstance(b, dict)]
        staged = any(
            bool(b.get("place"))
            or bool(b.get("do"))
            or bool(b.get("shots"))
            or bool(b.get("turkeys"))
            or bool(b.get("followers"))
            for b in beats
        )
        return beats, staged

    def _summary(self, name: str, folder: Path) -> dict[str, Any]:
        meta = self._read_meta(folder)
        plan = _read_json(folder / "plan.json", None)
        beats, staged = self._beats_summary(plan)
        script = self._script_text(folder, plan if isinstance(plan, dict) else None)
        timings = _read_json(folder / "timings.json", None)
        duration = timings.get("duration") if isinstance(timings, dict) else None
        try:
            duration = float(duration) if duration is not None else None
        except (TypeError, ValueError):
            duration = None

        timings_path = folder / "timings.json"
        script_path = folder / "script.txt"
        plan_path = folder / "plan.json"
        vo_path = folder / "audio" / "vo.wav"
        voice_ready = timings_path.is_file() and (vo_path.is_file() or bool(timings))
        voice_stale = bool(
            voice_ready
            and script_path.is_file()
            and _mtime(script_path) > _mtime(timings_path) + 0.05
        )

        video_file = self._video_file(folder)
        video_path = folder / video_file if video_file else None
        last_render = meta.get("last_render") if isinstance(meta.get("last_render"), dict) else {}
        if video_file:
            if video_file == "out.mp4":
                video_kind = str(last_render.get("kind") or "video")
            else:
                video_kind = "partial"
            video_stale = bool(
                video_path
                and (
                    _mtime(script_path) > _mtime(video_path) + 0.05
                    or _mtime(plan_path) > _mtime(video_path) + 0.05
                )
            )
        else:
            video_kind = None
            video_stale = False

        last_check = meta.get("last_check") if isinstance(meta.get("last_check"), dict) else None
        check = None
        if last_check:
            check = {
                "ok": bool(last_check.get("ok")),
                "problems": last_check.get("problems"),
                "at": last_check.get("at"),
            }

        words = _count_words(script)
        cast = plan.get("cast") if isinstance(plan, dict) and isinstance(plan.get("cast"), dict) else {}
        sets = sorted({str(b.get("set") or "baseplate") for b in beats})
        starter = bool(meta.get("starter_plan"))

        mtimes = [
            _mtime(p)
            for p in (
                folder / "studio.json",
                script_path,
                plan_path,
                timings_path,
                video_path,
                folder / "sheet_01.jpg",
            )
            if p is not None and p.exists()
        ]
        updated_at = (
            datetime.fromtimestamp(max(mtimes), timezone.utc).isoformat(timespec="seconds")
            if mtimes
            else None
        )
        try:
            target = float(meta.get("target_seconds") or (round(duration) if duration else 60))
        except (TypeError, ValueError):
            target = 60.0
        return {
            "name": name,
            "title": self._title(name, meta),
            "managed": bool(meta.get("managed")),
            "source": str(meta.get("source") or "engine"),
            "words": words,
            "beats": len(beats),
            "cast_count": len(cast),
            "sets": sets,
            "duration": round(duration, 2) if duration else None,
            "target_seconds": target,
            "has_script": script_path.is_file() or bool(script),
            "has_plan": bool(beats),
            "staged": staged and not starter,
            "starter": starter,
            "has_voice": voice_ready,
            "voice_stale": voice_stale,
            "has_video": bool(video_file),
            "video_file": video_file,
            "video_kind": video_kind,
            "video_stale": video_stale,
            "video_bytes": video_path.stat().st_size if video_path and video_path.is_file() else 0,
            "check": check,
            "updated_at": updated_at or meta.get("updated_at"),
        }

    def list_stories(self) -> list[dict[str, Any]]:
        self._require_engine()
        assert self.clips is not None
        if not self.clips.is_dir():
            return []
        stories: list[dict[str, Any]] = []
        for entry in self.clips.iterdir():
            if not entry.is_dir() or not NAME_RE.match(entry.name):
                continue
            if not ((entry / "script.txt").is_file() or (entry / "plan.json").is_file()):
                continue
            stories.append(self._summary(entry.name, entry))
        stories.sort(key=lambda s: (s.get("updated_at") or "", s["title"].lower()), reverse=True)
        return stories

    def get_story(self, name: str) -> dict[str, Any]:
        folder = self._story_dir(name)
        summary = self._summary(name, folder)
        meta = self._read_meta(folder)
        plan = _read_json(folder / "plan.json", None)
        beats, _ = self._beats_summary(plan)
        artifacts = self._artifacts(name, folder)
        video_file = summary["video_file"]
        detail = {
            **summary,
            "script": self._script_text(folder, plan if isinstance(plan, dict) else None),
            "plan": plan if isinstance(plan, dict) else None,
            "beats_detail": [
                {"index": i, "text": str(b.get("text") or ""), "set": b.get("set")}
                for i, b in enumerate(beats)
            ],
            "artifacts": artifacts,
            "sheets": [a for a in artifacts if a["kind"] == "image"],
            "videos": [a for a in artifacts if a["kind"] == "video"],
            "video_url": (
                f"/api/town/stories/{name}/media/{video_file}" if video_file else None
            ),
            "studio": {
                "created_at": meta.get("created_at"),
                "script_updated_at": meta.get("script_updated_at"),
                "plan_updated_at": meta.get("plan_updated_at"),
                "last_voice": meta.get("last_voice"),
                "last_render": meta.get("last_render"),
                "last_post": meta.get("last_post"),
            },
            "last_check": meta.get("last_check"),
            "last_voice": meta.get("last_voice"),
            "last_render": meta.get("last_render"),
            "last_post": meta.get("last_post"),
            "active_job": self._active_job_for(name),
            "last_job": self._last_job_for(name),
        }
        return detail

    # ------------------------------------------------------------- editing

    def _validate_script_text(self, text: Any) -> str:
        clean = normalize_script_text(str(text or ""))
        if len(clean) < 20:
            raise TownBadRequest("The story needs at least 20 characters of narration.")
        if len(clean) > 20000:
            raise TownBadRequest("The story text is too long (max 20,000 characters).")
        return clean

    @staticmethod
    def _validate_plan(plan: Any) -> dict[str, Any]:
        if not isinstance(plan, dict):
            raise TownBadRequest("plan.json must be a JSON object.")
        cast = plan.get("cast")
        if not isinstance(cast, dict) or not all(
            isinstance(k, str) and isinstance(v, str) for k, v in cast.items()
        ):
            raise TownBadRequest('plan.json needs "cast" as an object of role -> avatar names.')
        beats = plan.get("beats")
        if not isinstance(beats, list) or not beats:
            raise TownBadRequest('plan.json needs a non-empty "beats" list.')
        if len(beats) > 500:
            raise TownBadRequest("plan.json has more than 500 beats.")
        for index, beat in enumerate(beats, start=1):
            if not isinstance(beat, dict):
                raise TownBadRequest(f"Beat {index} must be an object.")
            if not isinstance(beat.get("text"), str) or not beat["text"].strip():
                raise TownBadRequest(f"Beat {index} needs non-empty text.")
            if "set" in beat and not isinstance(beat["set"], str):
                raise TownBadRequest(f'Beat {index} "set" must be a string.')
            if "place" in beat and not isinstance(beat["place"], dict):
                raise TownBadRequest(f'Beat {index} "place" must be an object.')
            if "do" in beat and not isinstance(beat["do"], list):
                raise TownBadRequest(f'Beat {index} "do" must be a list.')
        try:
            encoded = json.dumps(plan, ensure_ascii=False)
        except (TypeError, ValueError) as exc:
            raise TownBadRequest(f"plan.json is not valid JSON data: {exc}") from exc
        if len(encoded) > 2_000_000:
            raise TownBadRequest("plan.json is too large (max 2 MB).")
        return plan

    def create_story(
        self,
        *,
        title: str | None = None,
        script: str | None = None,
        roblox_script: Mapping[str, Any] | None = None,
        target_seconds: float = 60,
    ) -> dict[str, Any]:
        root = self._require_engine()
        assert self.clips is not None
        try:
            if roblox_script is not None:
                script_title = str(roblox_script.get("title") or "") if isinstance(roblox_script, Mapping) else ""
                clean_title = validate_starter_title(title or script_title)
                text = self._validate_script_text(script_from_roblox_script(roblox_script))
                plan = starter_plan_from_roblox_script(roblox_script)
                source = "roblox_script"
            else:
                clean_title = validate_starter_title(title or "")
                text = self._validate_script_text(script or "")
                plan = starter_plan_from_text(text)
                source = "text"
            self._validate_plan(plan)
        except StarterError as exc:
            raise TownBadRequest(str(exc)) from exc
        try:
            target = float(target_seconds)
        except (TypeError, ValueError) as exc:
            raise TownBadRequest("target_seconds must be a number.") from exc
        if not 10 <= target <= 180:
            raise TownBadRequest("target_seconds must be between 10 and 180.")

        self.clips.mkdir(parents=True, exist_ok=True)
        existing = {
            entry.name
            for entry in self.clips.iterdir()
            if entry.is_dir()
        }
        try:
            name = unique_story_name(clean_title, existing)
        except StarterError as exc:
            raise TownBadRequest(str(exc)) from exc

        python = self._resolve_python()
        folder = self.clips / name
        try:
            proc = subprocess.run(
                [python, "make_video.py", "new", name, "--text", text],
                cwd=str(root),
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=120,
                check=False,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise TownError(f"Could not start the town engine: {exc}") from exc
        if proc.returncode != 0 or not folder.is_dir():
            try:
                if folder.is_dir():
                    shutil.rmtree(folder)
            except OSError:
                pass
            tail = (proc.stdout or "").strip()[-600:]
            raise TownError(f"The town engine could not create the story. {tail}".strip())
        try:
            _atomic_write(folder / "plan.json", json.dumps(plan, ensure_ascii=False, indent=2) + "\n")
            now = utcnow()
            self._write_meta(
                folder,
                {
                    "title": clean_title,
                    "managed": True,
                    "source": source,
                    "starter_plan": True,
                    "target_seconds": round(target, 1),
                    "created_at": now,
                    "updated_at": now,
                },
            )
        except Exception:
            try:
                shutil.rmtree(folder)
            except OSError:
                pass
            raise
        return self.get_story(name)

    def update_script(self, name: str, text: str) -> dict[str, Any]:
        folder = self._story_dir(name)
        clean = self._validate_script_text(text)
        _atomic_write(folder / "script.txt", clean + "\n")

        def change(meta: dict[str, Any]) -> None:
            now = utcnow()
            meta["script_updated_at"] = now
            meta["updated_at"] = now
            meta.pop("last_check", None)

        self._update_meta(folder, change)
        return self.get_story(name)

    def update_plan(self, name: str, plan: Any) -> dict[str, Any]:
        folder = self._story_dir(name)
        clean = self._validate_plan(plan)
        _atomic_write(folder / "plan.json", json.dumps(clean, ensure_ascii=False, indent=2) + "\n")

        def change(meta: dict[str, Any]) -> None:
            now = utcnow()
            meta["plan_updated_at"] = now
            meta["updated_at"] = now
            meta["starter_plan"] = False
            meta.pop("last_check", None)

        self._update_meta(folder, change)
        return self.get_story(name)

    def delete_story(self, name: str) -> dict[str, Any]:
        folder = self._story_dir(name)
        meta = self._read_meta(folder)
        if not meta.get("managed"):
            raise TownConflict(
                "This story belongs to the town engine, so Studio will not remove it. "
                "Only stories created in Studio can be removed."
            )
        with self._jobs_lock:
            if name in self._active:
                raise TownConflict("Wait for the running job to finish before removing this story.")
        trash_dir = self.log_root.parent / "town_trash"
        trash_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        destination = trash_dir / f"{name}_{stamp}"
        counter = 2
        while destination.exists():
            destination = trash_dir / f"{name}_{stamp}_{counter}"
            counter += 1
        shutil.move(str(folder), str(destination))
        return {"deleted": True, "name": name, "trash_path": str(destination)}

    # --------------------------------------------------------------- media

    def media_path(self, name: str, filename: str) -> Path:
        folder = self._story_dir(name)
        if not MEDIA_RE.match(filename or ""):
            raise TownBadRequest("Invalid media filename.")
        path = (folder / filename).resolve()
        if path.parent != folder or not path.is_file():
            raise TownNotFound(f"Media {filename!r} was not found for {name!r}")
        if path.suffix.lower() not in MEDIA_SUFFIXES:
            raise TownBadRequest("That file type is not served.")
        return path

    # ---------------------------------------------------------------- jobs

    def _active_job_for(self, name: str) -> dict[str, Any] | None:
        with self._jobs_lock:
            job_id = self._active.get(name)
            job = self._jobs.get(job_id) if job_id else None
            return self._public_job(job) if job else None

    def _last_job_for(self, name: str) -> dict[str, Any] | None:
        with self._jobs_lock:
            mine = [j for j in self._jobs.values() if j.get("story") == name]
            if not mine:
                return None
            mine.sort(key=lambda j: (j.get("created_at") or "", j.get("id") or ""), reverse=True)
            return self._public_job(mine[0])

    @staticmethod
    def _public_job(job: Mapping[str, Any]) -> dict[str, Any]:
        data = copy.deepcopy(dict(job))
        data.pop("cancel_requested", None)
        data.pop("pid", None)
        return data

    def get_job(self, job_id: str) -> dict[str, Any]:
        with self._jobs_lock:
            job = self._jobs.get(job_id)
            if job is None:
                raise TownNotFound(f"Town job {job_id!r} was not found")
            return self._public_job(job)

    def list_jobs(self, story: str | None = None) -> list[dict[str, Any]]:
        with self._jobs_lock:
            jobs = [
                self._public_job(j)
                for j in self._jobs.values()
                if story is None or j.get("story") == story
            ]
        jobs.sort(key=lambda j: (j.get("created_at") or "", j.get("id") or ""), reverse=True)
        return jobs

    def _job_command(self, name: str, action: str, target_seconds: float | None) -> tuple[list[str], float | None]:
        python = self._resolve_python()
        if action == "voice":
            if target_seconds is None:
                folder = self._story_dir(name)
                meta = self._read_meta(folder)
                try:
                    target_seconds = float(meta.get("target_seconds") or 60)
                except (TypeError, ValueError):
                    target_seconds = 60.0
            target = round(float(target_seconds))
            if not 10 <= target <= 180:
                raise TownBadRequest("Voice target must be between 10 and 180 seconds.")
            raw_command = [python, "make_video.py", "voice", name, "--target", str(target)]
            command = throttle_command(raw_command, self.cpu_budget)
            return command, float(target)
        if action in ("check", "preview", "final", "post"):
            return throttle_command([python, "make_video.py", action, name], self.cpu_budget), None
        raise TownBadRequest(f"Unknown town job action {action!r}")

    def submit_job(
        self,
        name: str,
        action: str,
        *,
        target_seconds: float | None = None,
    ) -> dict[str, Any]:
        root = self._require_engine()
        folder = self._story_dir(name)
        if action not in JOB_ACTIONS:
            raise TownBadRequest(f"Unknown town job action {action!r} (use check, voice, preview, final or post).")
        command, voice_target = self._job_command(name, action, target_seconds)

        with self._jobs_lock:
            if name in self._active:
                raise TownConflict(f"A job is already running for {name!r}. Wait for it to finish or cancel it.")
            if len(self._active) >= MAX_ACTIVE_JOBS:
                raise TownConflict(f"{MAX_ACTIVE_JOBS} town jobs are already running. Wait for one to finish.")
            job_id = uuid.uuid4().hex[:12]
            job: dict[str, Any] = {
                "id": job_id,
                "story": name,
                "action": action,
                "status": "running",
                "active": True,
                "ok": None,
                "returncode": None,
                "error": None,
                "summary": "",
                "created_at": utcnow(),
                "started_at": None,
                "finished_at": None,
                "duration": None,
                "command": command,
                "log_file": str(self.log_root / f"{job_id}.log"),
                "output": "",
                "_root": str(root),
            }
            self._jobs[job_id] = job
            self._active[name] = job_id
            self._prune_jobs_locked()
            public = self._public_job(job)

        if action == "voice" and voice_target is not None:
            def change(meta: dict[str, Any]) -> None:
                meta["target_seconds"] = voice_target

            try:
                self._update_meta(folder, change)
            except OSError:
                pass

        thread = threading.Thread(
            target=self._run_job,
            args=(job_id,),
            name=f"town-job-{job_id}",
            daemon=True,
        )
        thread.start()
        return public

    def _prune_jobs_locked(self) -> None:
        if len(self._jobs) <= MAX_JOB_HISTORY:
            return
        finished = [
            j for j in self._jobs.values() if not j.get("active")
        ]
        finished.sort(key=lambda j: (j.get("created_at") or "", j.get("id") or ""))
        for job in finished[: max(0, len(self._jobs) - MAX_JOB_HISTORY)]:
            if self._active.get(job["story"]) == job["id"]:
                continue
            self._jobs.pop(job["id"], None)
            try:
                Path(job.get("log_file") or "").unlink(missing_ok=True)
            except OSError:
                pass

    def _append_job_output(self, job_id: str, text: str) -> None:
        with self._jobs_lock:
            job = self._jobs.get(job_id)
            if job is None:
                return
            output = job.get("output", "") + text
            job["output"] = output[-MAX_LOG_CHARS:]

    def _run_job(self, job_id: str) -> None:
        with self._jobs_lock:
            job = self._jobs[job_id]
            command = list(job["command"])
            cwd = job["_root"]
            log_path = Path(job["log_file"])
            job["started_at"] = utcnow()
            started = time.monotonic()
        returncode = -1
        proc: subprocess.Popen[str] | None = None
        try:
            log_path.parent.mkdir(parents=True, exist_ok=True)
            env = os.environ.copy()
            env["PYTHONUNBUFFERED"] = "1"
            # Line up helper thread pools with the pinned CPU budget; the affinity
            # mask itself caps all children, including Blender and FFmpeg.
            cpu_limit = str(self.cpu_budget["count"])
            for key in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
                env.setdefault(key, cpu_limit)
            env["TOWN_CPU_CORES"] = cpu_limit
            with log_path.open("w", encoding="utf-8") as log:
                try:
                    proc = subprocess.Popen(
                        command,
                        cwd=cwd,
                        stdin=subprocess.DEVNULL,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.STDOUT,
                        text=True,
                        encoding="utf-8",
                        errors="replace",
                        bufsize=1,
                        start_new_session=True,
                        env=env,
                    )
                except OSError as exc:
                    message = f"Could not start town engine: {exc}\n"
                    log.write(message)
                    log.flush()
                    self._append_job_output(job_id, message)
                    returncode = -1
                    raise _SkipWait from exc

                with self._jobs_lock:
                    job["pid"] = proc.pid
                    cancel_now = bool(job.get("cancel_requested"))
                if cancel_now:
                    try:
                        os.killpg(proc.pid, signal.SIGTERM)
                    except (ProcessLookupError, PermissionError):
                        pass

                assert proc.stdout is not None
                for line in proc.stdout:
                    log.write(line)
                    log.flush()
                    self._append_job_output(job_id, line)
                returncode = proc.wait()
        except _SkipWait:
            pass
        except Exception as exc:  # noqa: BLE001 - report any engine launch problem in the job log
            message = f"\nTown bridge error: {exc}\n"
            try:
                self._append_job_output(job_id, message)
            except Exception:  # noqa: BLE001
                pass
            returncode = returncode if returncode not in (None, 0) else -1
        finally:
            if proc is not None:
                if proc.stdout is not None:
                    try:
                        proc.stdout.close()
                    except OSError:
                        pass
                if proc.poll() is None:
                    try:
                        proc.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        try:
                            os.killpg(proc.pid, signal.SIGKILL)
                        except (ProcessLookupError, PermissionError, OSError):
                            pass

        finished_at = utcnow()
        duration = round(time.monotonic() - started, 2)
        with self._jobs_lock:
            job = self._jobs.get(job_id)
            if job is None:
                return
            job["returncode"] = returncode
            job["finished_at"] = finished_at
            job["duration"] = duration
            job["ok"] = returncode == 0
            cancelled = bool(job.get("cancel_requested"))
        try:
            if not cancelled:
                self._after_job(job_id, returncode)
        except Exception as exc:  # noqa: BLE001 - metadata failure must not leave the job running
            self._append_job_output(job_id, f"\nCould not save studio metadata: {exc}\n")
            with self._jobs_lock:
                job = self._jobs.get(job_id)
                if job is not None:
                    job["ok"] = False
        with self._jobs_lock:
            job = self._jobs.get(job_id)
            if job is None:
                return
            if job.get("cancel_requested"):
                job["status"] = "cancelled"
                job["ok"] = False
                job["summary"] = job.get("summary") or "Cancelled"
            else:
                job["status"] = "succeeded" if job.get("ok") else "failed"
            job["active"] = False
            job.pop("pid", None)
            if self._active.get(job["story"]) == job_id:
                del self._active[job["story"]]

    def _after_job(self, job_id: str, returncode: int) -> None:
        with self._jobs_lock:
            snapshot = copy.deepcopy(self._jobs[job_id])
        name = snapshot["story"]
        action = snapshot["action"]
        output = snapshot.get("output", "")
        folder = self._story_dir(name)
        ok = returncode == 0
        summary = ""
        extra: dict[str, Any] = {}

        if action == "check":
            matches = re.findall(r"(\d+)\s+problem\(s\)", output)
            problems = int(matches[-1]) if matches else None
            ok = returncode == 0 and (problems == 0 or problems is None)
            if problems is not None:
                summary = f"{problems} problem(s)"
            else:
                summary = "Check passed" if ok else "Check could not run"
            extra["last_check"] = {
                "ok": ok,
                "problems": problems,
                "at": utcnow(),
                "output_tail": output[-4000:],
            }
            if ok:
                extra["starter_plan"] = False
        elif action == "voice":
            ok = returncode == 0
            summary = "Voice and timings ready" if ok else "Voice failed"
            extra["last_voice"] = {"ok": ok, "at": utcnow()}
        elif action in ("preview", "final"):
            out_file = folder / "out.mp4"
            ok = returncode == 0 and out_file.is_file()
            label = "Preview" if action == "preview" else "Final video"
            summary = f"{label} ready" if ok else f"{label} failed"
            if ok:
                extra["last_render"] = {
                    "kind": action,
                    "file": "out.mp4",
                    "bytes": out_file.stat().st_size,
                    "at": utcnow(),
                    "ok": True,
                }
        elif action == "post":
            ok = returncode == 0
            summary = "Post-processing ready" if ok else "Post-processing failed"
            extra["last_post"] = {"ok": ok, "at": utcnow()}

        def change(meta: dict[str, Any]) -> None:
            meta.update(extra)
            meta["updated_at"] = utcnow()

        try:
            self._update_meta(folder, change)
        finally:
            with self._jobs_lock:
                job = self._jobs.get(job_id)
                if job is not None:
                    job["ok"] = ok
                    job["summary"] = summary

    def cancel_job(self, job_id: str) -> dict[str, Any]:
        with self._jobs_lock:
            job = self._jobs.get(job_id)
            if job is None:
                raise TownNotFound(f"Town job {job_id!r} was not found")
            if not job.get("active"):
                return self._public_job(job)
            job["cancel_requested"] = True
            pid = job.get("pid")
        if pid:
            try:
                os.killpg(pid, signal.SIGTERM)
            except (ProcessLookupError, PermissionError, OSError):
                pass
        return self.get_job(job_id)


class _SkipWait(Exception):
    """Internal marker: launching the process failed and was already logged."""
