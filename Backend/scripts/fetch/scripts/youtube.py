"""YouTube source: metadata, captions, retries and response accounting.

    from scripts.fetch.scripts.youtube import Youtube

    source = Youtube()
    data = source.script("https://youtu.be/dQw4w9WgXcQ")
    print(data["text"], source.transactions.stats())

Only metadata and caption tracks are downloaded; media never is.
"""

from __future__ import annotations

import json
import random
import re
import time
import urllib.error
import urllib.request
from typing import Any, Callable
from urllib.parse import parse_qs, urlsplit, urlunsplit

from .errors import (
    InvalidRequest,
    PermanentFetchError,
    RetryExhausted,
    RetryableFetchError,
    TranscriptUnavailable,
    ValidationError,
)
from .interface import ScriptSource, Transaction, TransactionLog

try:  # yt-dlp is optional at import time so the module stays testable offline.
    import yt_dlp
except ImportError:  # pragma: no cover - exercised only without the dependency
    yt_dlp = None


DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0 Safari/537.36"
)
VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
ALLOWED_HOSTS = {"youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be"}
NOISE_RE = re.compile(
    r"^\[(music|applause|laughter|silence|sound effects?|inaudible)\]$", re.IGNORECASE
)
WORD_RE = re.compile(r"[A-Za-z0-9'’\-]+")
VTT_TIME_RE = re.compile(
    r"(\d{2}):(\d{2}):(\d{2})[.,](\d{3})\s*-->\s*(\d{2}):(\d{2}):(\d{2})[.,](\d{3})"
)


class Youtube(ScriptSource):
    """Fetch a video's metadata and caption track, with bounded retries."""

    CAPTION_FORMATS = ("json3", "srv3", "vtt", "ttml")

    RETRYABLE_HINTS = (
        "429",
        "too many requests",
        "rate limit",
        "timed out",
        "timeout",
        "temporarily",
        "try again",
        "connection reset",
        "connection aborted",
        "connection refused",
        "network is unreachable",
        "eof occurred",
        "502",
        "503",
        "504",
        "ssl",
    )
    PERMANENT_HINTS = (
        "unsupported url",
        "video unavailable",
        "private video",
        "members-only",
        "sign in to confirm",
        "age-restricted",
        "removed by the uploader",
        "copyright",
        "no video formats",
        "requested format is not available",
    )

    def __init__(
        self,
        *,
        retries: int = 3,
        backoff: float = 1.0,
        max_backoff: float = 8.0,
        jitter: float = 0.25,
        languages: tuple[str, ...] | list[str] = ("en", "en-US", "en-GB"),
        prefer_manual: bool = True,
        drop_noise: bool = True,
        socket_timeout: float = 20.0,
        cookies: str | None = None,
        proxy: str | None = None,
        user_agent: str | None = None,
        sleeper: Callable[[float], None] | None = None,
        ydl_factory: Callable[[dict[str, Any]], Any] | None = None,
        transactions: TransactionLog | None = None,
    ) -> None:
        if retries < 1:
            raise ValueError("retries must be at least 1")
        self.retries = retries
        self.backoff = backoff
        self.max_backoff = max_backoff
        self.jitter = jitter
        self.languages = tuple(languages)
        self.prefer_manual = prefer_manual
        self.drop_noise = drop_noise
        self.socket_timeout = socket_timeout
        self.cookies = cookies
        self.proxy = proxy
        self.user_agent = user_agent or DEFAULT_USER_AGENT
        self._sleep = sleeper or time.sleep
        self._ydl_factory = ydl_factory
        self.transactions = transactions or TransactionLog()

    # ------------------------------------------------------------------ public

    def fetch(self, url: str) -> dict[str, Any]:
        """Return metadata for ``url``; raises on permanent failure."""
        target = self._normalize_url(url)
        info = self._with_retry("fetch", target, lambda tx: self._extract(tx, target))
        return self._summarize(info, target)

    def script(self, url: str) -> dict[str, Any]:
        """Return ``{metadata, language, cues, text}`` for ``url``."""
        target = self._normalize_url(url)
        info = self._with_retry("fetch", target, lambda tx: self._extract(tx, target))
        summary = self._summarize(info, target)

        track = self._pick_caption(info)
        if track is None:
            raise TranscriptUnavailable(
                f"no captions in {self.languages!r} for {target} "
                f"(manual={len(info.get('subtitles') or {})}, "
                f"auto={len(info.get('automatic_captions') or {})})"
            )

        body = self._with_retry(
            "captions", target, lambda tx: self._download_caption(tx, track["url"])
        )
        cues = self._parse(track["ext"], body)
        if not cues:
            raise TranscriptUnavailable(f"caption track for {target} had no speech cues")

        data = {
            **summary,
            "language": track["lang"],
            "caption_source": track["source"],
            "caption_format": track["ext"],
            "cues": cues,
            "text": " ".join(cue["text"] for cue in cues),
        }
        data["word_count"] = len(WORD_RE.findall(data["text"]))
        data["timed_text"] = "\n".join(
            f"[{self._clock(cue['start'])}] {cue['text']}" for cue in cues
        )

        issues = self.check(data)
        if issues:
            raise ValidationError("; ".join(issues))
        return data

    def fetch_and_script(self, url: str) -> dict[str, Any]:
        """Single round-trip: ``script()`` already carries the metadata."""
        return self.script(url)

    def validate(self, data: dict[str, Any]) -> bool:
        """True when ``data`` is a well-formed transcript payload."""
        return not self.check(data)

    def check(self, data: dict[str, Any]) -> list[str]:
        """Return every contract violation found in ``data``."""
        if not isinstance(data, dict):
            return ["payload is not a mapping"]

        issues: list[str] = []
        if not data.get("video_id"):
            issues.append("missing video_id")
        if not isinstance(data.get("title"), str):
            issues.append("missing title")

        cues = data.get("cues")
        if not isinstance(cues, list) or not cues:
            issues.append("no cues")
            cues = []

        previous_end = -1.0
        for index, cue in enumerate(cues):
            if not isinstance(cue, dict):
                issues.append(f"cue {index} is not a mapping")
                continue
            text = cue.get("text")
            if not isinstance(text, str) or not text.strip():
                issues.append(f"cue {index} has no text")
            start, end = cue.get("start"), cue.get("end")
            if not isinstance(start, (int, float)) or not isinstance(end, (int, float)):
                issues.append(f"cue {index} has non-numeric timing")
                continue
            if end < start:
                issues.append(f"cue {index} ends before it starts")
            elif start < previous_end - 0.5:
                issues.append(f"cue {index} overlaps the previous cue")
            previous_end = max(previous_end, end)

        if not isinstance(data.get("text"), str) or not data["text"].strip():
            issues.append("empty transcript text")
        return issues

    # ------------------------------------------------------------------ retry

    def _with_retry(
        self,
        operation: str,
        target: str,
        action: Callable[[Transaction], Any],
    ) -> Any:
        transaction = self.transactions.begin(operation, target)
        for attempt in range(1, self.retries + 1):
            try:
                result = action(transaction)
            except RetryableFetchError as exc:
                retrying = attempt < self.retries
                self.transactions.event(
                    transaction, attempt, "retry" if retrying else "failed", str(exc)
                )
                if not retrying:
                    self.transactions.finish(transaction, "failed", str(exc))
                    raise RetryExhausted(
                        f"{operation} gave up after {attempt} attempt(s): {exc}"
                    ) from exc
                self._sleep(self._delay(attempt))
                continue
            except PermanentFetchError as exc:
                self.transactions.event(transaction, attempt, "failed", str(exc))
                self.transactions.finish(transaction, "failed", str(exc))
                raise
            except Exception as exc:  # unexpected: record it, then surface it
                message = f"{type(exc).__name__}: {exc}"
                self.transactions.event(transaction, attempt, "failed", message)
                self.transactions.finish(transaction, "failed", message)
                raise
            else:
                self.transactions.event(transaction, attempt, "success")
                self.transactions.finish(transaction, "success")
                return result

        raise RetryExhausted(f"{operation} failed without an attempt")  # pragma: no cover

    def _delay(self, attempt: int) -> float:
        base = min(self.max_backoff, self.backoff * (2 ** (attempt - 1)))
        if self.jitter <= 0:
            return base
        return base + base * random.uniform(0, self.jitter)

    # ------------------------------------------------------------------ inputs

    def _normalize_url(self, url: str) -> str:
        if not isinstance(url, str):
            raise InvalidRequest(f"url must be a string, got {type(url).__name__}")
        raw = url.strip()
        if not raw:
            raise InvalidRequest("url is empty")
        if VIDEO_ID_RE.match(raw):
            return f"https://www.youtube.com/watch?v={raw}"

        parsed = urlsplit(raw if "://" in raw else f"https://{raw}")
        host = parsed.netloc.lower().split(":")[0]
        if host.startswith("www."):
            host = host[4:]
        if host not in ALLOWED_HOSTS:
            raise InvalidRequest(f"unsupported host {host!r}")
        if parsed.scheme not in ("http", "https"):
            raise InvalidRequest(f"unsupported scheme {parsed.scheme!r}")
        if self._video_id(host, parsed) is None:
            raise InvalidRequest(f"no video id in {raw!r}")
        return urlunsplit((parsed.scheme, parsed.netloc, parsed.path or "/", parsed.query, ""))

    def _video_id(self, host: str, parsed: Any) -> str | None:
        if host == "youtu.be":
            candidate = parsed.path.strip("/").split("/")[0]
            return candidate if VIDEO_ID_RE.match(candidate) else None
        if parsed.path.startswith("/shorts/") or parsed.path.startswith("/embed/"):
            candidate = parsed.path.split("/")[2] if len(parsed.path.split("/")) > 2 else ""
            return candidate if VIDEO_ID_RE.match(candidate) else None
        candidate = (parse_qs(parsed.query).get("v") or [""])[0]
        return candidate if VIDEO_ID_RE.match(candidate) else None

    # ------------------------------------------------------------------ yt-dlp

    def _ydl_options(self) -> dict[str, Any]:
        options: dict[str, Any] = {
            "quiet": True,
            "no_warnings": True,
            "skip_download": True,
            "noprogress": True,
            "cachedir": False,
            "retries": 0,
            "extractor_retries": 0,
            "socket_timeout": self.socket_timeout,
            "subtitleslangs": list(self.languages),
            "subtitlesformat": "/".join(self.CAPTION_FORMATS),
            "http_headers": {"User-Agent": self.user_agent},
        }
        if self.cookies:
            options["cookiefile"] = self.cookies
        if self.proxy:
            options["proxy"] = self.proxy
        return options

    def _extract(self, transaction: Transaction, url: str) -> dict[str, Any]:
        if self._ydl_factory is not None:
            ydl = self._ydl_factory(self._ydl_options())
        elif yt_dlp is not None:
            ydl = yt_dlp.YoutubeDL(self._ydl_options())
        else:
            raise PermanentFetchError(
                "yt-dlp is not installed; run `.venv/bin/pip install -r requirements.txt`"
            )

        try:
            info = ydl.extract_info(url, download=False)
        except Exception as exc:
            raise self._translate(exc) from exc

        transaction.responses.append(
            {
                "attempt": transaction.attempts + 1,
                "kind": "metadata",
                "url": self._redact(url),
                "status": "ok",
                "title": (info or {}).get("title"),
                "at": time.time(),
            }
        )
        if not isinstance(info, dict):
            raise PermanentFetchError(f"unexpected metadata payload for {url}")

        if info.get("_type") == "playlist":
            entries = [entry for entry in (info.get("entries") or []) if entry]
            if not entries:
                raise PermanentFetchError(f"playlist has no playable entries: {url}")
            info = entries[0]
        return info

    def _translate(self, exc: Exception) -> Exception:
        message = str(exc)
        lowered = message.lower()
        if any(hint in lowered for hint in self.RETRYABLE_HINTS):
            return RetryableFetchError(message)
        if any(hint in lowered for hint in self.PERMANENT_HINTS):
            return PermanentFetchError(message)
        return RetryableFetchError(message)

    # --------------------------------------------------------------- captions

    def _pick_caption(self, info: dict[str, Any]) -> dict[str, str] | None:
        manual = info.get("subtitles") or {}
        auto = info.get("automatic_captions") or {}
        sources = [("manual", manual), ("auto", auto)]
        if not self.prefer_manual:
            sources.reverse()

        for source, tracks in sources:
            for language in self._rank_languages(tracks):
                formats = [f for f in (tracks.get(language) or []) if f.get("url")]
                formats.sort(
                    key=lambda f: self.CAPTION_FORMATS.index(f["ext"])
                    if f.get("ext") in self.CAPTION_FORMATS
                    else len(self.CAPTION_FORMATS)
                )
                for fmt in formats:
                    if fmt.get("ext") in self.CAPTION_FORMATS:
                        return {
                            "source": source,
                            "lang": language,
                            "ext": fmt["ext"],
                            "url": fmt["url"],
                        }
        return None

    def _rank_languages(self, tracks: dict[str, Any]) -> list[str]:
        available = list(tracks)
        ranked: list[str] = []
        for wanted in self.languages:
            for language in available:
                if language in ranked:
                    continue
                if language == wanted or language.split("-")[0] == wanted.split("-")[0]:
                    ranked.append(language)
        ranked.extend(language for language in available if language not in ranked)
        return ranked

    def _download_caption(self, transaction: Transaction, url: str) -> bytes:
        request = urllib.request.Request(
            url,
            headers={"User-Agent": self.user_agent, "Accept": "*/*"},
        )
        record: dict[str, Any] = {
            "attempt": transaction.attempts + 1,
            "kind": "captions",
            "url": self._redact(url),
            "at": time.time(),
        }
        try:
            with urllib.request.urlopen(request, timeout=self.socket_timeout) as response:
                body = response.read()
                record.update({"status": response.status, "bytes": len(body)})
                transaction.responses.append(record)
        except urllib.error.HTTPError as exc:
            record.update({"status": exc.code, "error": exc.reason})
            transaction.responses.append(record)
            if exc.code == 429 or 500 <= exc.code < 600:
                raise RetryableFetchError(f"caption download HTTP {exc.code}") from exc
            raise PermanentFetchError(f"caption download HTTP {exc.code}") from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            record.update({"status": None, "error": str(exc)})
            transaction.responses.append(record)
            raise RetryableFetchError(f"caption download failed: {exc}") from exc

        if not body:
            raise PermanentFetchError(f"caption download returned 0 bytes: {self._redact(url)}")
        return body

    def _parse(self, extension: str, body: bytes) -> list[dict[str, Any]]:
        if extension == "json3":
            return self._parse_json3(body)
        if extension in ("vtt", "webvtt"):
            return self._parse_vtt(body)
        raise PermanentFetchError(f"cannot parse caption format {extension!r}")

    def _parse_json3(self, body: bytes) -> list[dict[str, Any]]:
        try:
            payload = json.loads(body.decode("utf-8", "replace"))
        except json.JSONDecodeError as exc:
            raise ValidationError(f"caption payload is not JSON: {exc}") from exc

        events = payload.get("events") or []
        # Rolling auto-caption tracks repeat each line's display window in
        # dDurationMs, and emit a newline event when the line finishes. Use the
        # next event's start to end each cue so cues never overlap.
        starts: list[float] = []
        for event in events:
            try:
                starts.append(float(event.get("tStartMs", 0)) / 1000.0)
            except (TypeError, ValueError):
                starts.append(0.0)

        cues: list[dict[str, Any]] = []
        for index, event in enumerate(events):
            segments = event.get("segs")
            if not segments:
                continue
            text = " ".join("".join(seg.get("utf8", "") for seg in segments).split())
            if not text or self._is_noise(text):
                continue
            start = starts[index]
            try:
                duration = float(event.get("dDurationMs", 0)) / 1000.0
            except (TypeError, ValueError):
                duration = 0.0
            end = start + duration
            for next_start in starts[index + 1 :]:
                if next_start > start:
                    end = min(end, next_start)
                    break
            if end <= start:
                end = start + 0.01
            cues.append(
                {"start": round(start, 3), "end": round(end, 3), "text": text}
            )
        return cues

    def _parse_vtt(self, body: bytes) -> list[dict[str, Any]]:
        lines = body.decode("utf-8", "replace").splitlines()
        cues: list[dict[str, Any]] = []
        index = 0
        while index < len(lines):
            match = VTT_TIME_RE.search(lines[index])
            if not match:
                index += 1
                continue
            start = self._seconds(match.groups()[:4])
            end = self._seconds(match.groups()[4:])
            index += 1
            collected: list[str] = []
            while index < len(lines) and lines[index].strip():
                collected.append(lines[index].strip())
                index += 1
            text = " ".join(" ".join(collected).split())
            if text and not self._is_noise(text):
                cues.append({"start": start, "end": end, "text": text})
        return cues

    # ------------------------------------------------------------------ utils

    @staticmethod
    def _seconds(parts: tuple[str, str, str, str]) -> float:
        hours, minutes, seconds, millis = (int(part) for part in parts)
        return round(hours * 3600 + minutes * 60 + seconds + millis / 1000.0, 3)

    @staticmethod
    def _clock(seconds: float) -> str:
        total = int(seconds)
        return f"{total // 60:02d}:{total % 60:02d}"

    @staticmethod
    def _is_noise(text: str) -> bool:
        return bool(NOISE_RE.match(text.strip()))

    @staticmethod
    def _redact(url: str) -> str:
        parts = urlsplit(url)
        return urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))

    def _summarize(self, info: dict[str, Any], url: str) -> dict[str, Any]:
        duration = info.get("duration")
        return {
            "video_id": info.get("id") or "",
            "url": info.get("webpage_url") or url,
            "title": (info.get("title") or "").strip(),
            "channel": info.get("uploader") or info.get("channel") or "",
            "duration": float(duration) if isinstance(duration, (int, float)) else 0.0,
            "upload_date": info.get("upload_date") or "",
            "view_count": info.get("view_count"),
            "is_live": bool(info.get("is_live")),
            "thumbnail": info.get("thumbnail") or "",
            "has_manual_captions": bool(info.get("subtitles")),
            "has_auto_captions": bool(info.get("automatic_captions")),
        }


def main(argv: list[str] | None = None) -> int:
    import argparse
    import sys

    parser = argparse.ArgumentParser(description="Fetch a YouTube transcript.")
    parser.add_argument("url", help="video URL or 11-character video id")
    parser.add_argument("--metadata", action="store_true", help="metadata only")
    parser.add_argument("--out", help="write JSON here instead of stdout")
    parser.add_argument("--retries", type=int, default=3)
    parser.add_argument("--stats", action="store_true", help="print transaction stats")
    args = parser.parse_args(argv)

    source = Youtube(retries=args.retries)
    try:
        data = source.fetch(args.url) if args.metadata else source.script(args.url)
    except (InvalidRequest, TranscriptUnavailable, ValidationError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except RetryExhausted as exc:
        print(f"error after retries: {exc}", file=sys.stderr)
        return 3
    except PermanentFetchError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    payload = json.dumps(data, ensure_ascii=False, indent=2)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as handle:
            handle.write(payload + "\n")
        print(f"wrote {args.out}", file=sys.stderr)
    else:
        print(payload)
    if args.stats:
        print(json.dumps(source.transactions.stats(), indent=2), file=sys.stderr)
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
