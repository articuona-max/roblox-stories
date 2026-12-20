# Roblox Shorts pipeline — Backend

- `script.json` — the 9:16 Shorts script (16 scenes, ~113 words, ~35s).
- `scripts/fetch/scripts/youtube.py` — YouTube transcript source built on yt-dlp.
- `scripts/fetch/scripts/interface.py` — abstract `ScriptSource` plus the transaction log.
- `scripts/fetch/scripts/errors.py` — error hierarchy.
- `scripts/validation.py` — writer rules shared by the CLI, the API and the draft builder.
- `validate_script.py` — CLI rule check.
- `api/` — FastAPI server: routes, services, models, tests.
- `storage/` — DB layer (SQLite) + file storage layer; see `storage/README.md`.
- `scripts/fetch/tests/`, `api/tests/`, `storage/tests/` — offline tests.

## Setup (already done)

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

## Run the API + frontend

```bash
.venv/bin/uvicorn api.main:app --reload --port 8000
# open http://127.0.0.1:8000   (serves ../Frontend)
```

Routes:

| Method | Path | Body | Notes |
| --- | --- | --- | --- |
| GET | `/api/health` | — | yt-dlp version, script path |
| POST | `/api/transcripts` | `{url, languages?, retries?}` | transcript + transaction report + draft |
| POST | `/api/drafts` | `{transcript, max_words?}` | deterministic draft script |
| POST | `/api/validate` | script | `{ok, errors, stats}` |
| GET | `/api/script` | — | current `script.json` |
| PUT | `/api/script?force=&video_id=` | script | 422 with `errors` when invalid; tracks a new version |
| GET | `/api/videos` | — | tracked videos with transcript/script/file counts |
| GET | `/api/videos/{video_id}` | — | video + transcript + script versions + files + transactions |
| DELETE | `/api/videos/{video_id}` | — | forget video (rows, files, folder) |
| GET | `/api/scripts` | — | current scripts (standalone included) |
| GET | `/api/scripts/{script_pk}` | — | one script version incl. parsed body |

Fetch errors map to HTTP 400 (bad host/id), 422 (no captions / bad payload) and
502 (upstream failed after retries).

## Storage

Fetching a transcript records it in SQLite (`storage/data/shorts.db`) and writes
`storage/data/files/<video_id>/transcripts/<lang>-<source>.json`. Saving a
script writes `script.json` plus a new versioned artifact
`files/<video_id>/scripts/<slug>-v<n>.json` (or `_standalone/` when no video is
selected). `video_id` on `PUT /api/script` is what attaches a script to a video.
See `storage/README.md` for the schema and Python usage.

## Fetch a transcript from the CLI

```bash
.venv/bin/python -m scripts.fetch.scripts.youtube "https://youtu.be/dQw4w9WgXcQ" --stats
.venv/bin/python -m scripts.fetch.scripts.youtube jNQXAC9IVRw --metadata
.venv/bin/python -m scripts.fetch.scripts.youtube <url> --out transcript.json
```

As a library:

```python
from scripts.fetch.scripts.youtube import Youtube

source = Youtube(retries=3, backoff=1.0, languages=("en",))
data = source.script("https://youtu.be/dQw4w9WgXcQ")

print(data["text"])
print(data["cues"][0])            # {"start": 0.0, "end": 1.5, "text": "..."}
print(source.transactions.stats())  # attempts, retries, responses per operation
```

## Failure behaviour

| Situation | Result |
| --- | --- |
| 429, timeout, 5xx, connection reset | retried with exponential backoff + jitter |
| "Video unavailable", private, unsupported URL, bad host | `PermanentFetchError`, no retry |
| attempts exhausted | `RetryExhausted` carrying the last error |
| no captions / only music cues | `TranscriptUnavailable` |
| cues empty, overlapping, unparseable | `ValidationError` |

## Checks

```bash
.venv/bin/python validate_script.py script.json
.venv/bin/python -m unittest discover -s scripts/fetch/tests -t .
.venv/bin/python -m unittest discover -s api/tests -t .
.venv/bin/python -m unittest discover -s storage/tests -t .
```
