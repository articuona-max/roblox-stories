# Roblox Shorts pipeline

```
Roblox/
├─ Backend/    fetch + validate + API + script.json + .venv
└─ Frontend/   browser UI served by the backend
```

## Backend

- `script.json` — the 9:16 Shorts script (16 scenes, ~113 words, ~35s).
- `scripts/fetch/scripts/youtube.py` — YouTube transcript source built on yt-dlp.
- `scripts/fetch/scripts/interface.py` — abstract `ScriptSource` + transaction log.
- `scripts/fetch/scripts/errors.py` — error hierarchy.
- `scripts/validation.py` — writer rules shared by CLI, API and draft builder.
- `validate_script.py` — CLI rule check.
- `api/` — FastAPI server that exposes the pipeline and serves `Frontend/`.
- `storage/` — SQLite DB layer (`shorts.db`) + file storage layer
  (`storage/data/files/<video_id>/…`); see `Backend/storage/README.md`.
- `scripts/fetch/tests/`, `api/tests/`, `storage/tests/` — offline tests.

Setup (already done in `Backend/.venv`):

```bash
cd Backend
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

Run the app (API + UI on one port):

```bash
cd Backend
.venv/bin/uvicorn api.main:app --reload --port 8000
# open http://127.0.0.1:8000
```

CLI usage:

```bash
cd Backend
.venv/bin/python -m scripts.fetch.scripts.youtube jNQXAC9IVRw --stats
.venv/bin/python validate_script.py script.json
.venv/bin/python -m unittest discover -s scripts/fetch/tests -t .
.venv/bin/python -m unittest discover -s api/tests -t .
.venv/bin/python -m unittest discover -s storage/tests -t .
```

## Frontend

See `Frontend/README.md`. Short version: Source → Transcript → Script JSON →
Storyboard → Library, wired to `/api/health`, `/api/transcripts`, `/api/drafts`,
`/api/validate`, `/api/script`, `/api/videos`, `/api/scripts`.

## API

| Method | Path | Body | Returns |
| --- | --- | --- | --- |
| GET | `/api/health` | — | yt-dlp version, script path |
| POST | `/api/transcripts` | `{url, languages?, retries?}` | transcript, transaction report, draft |
| POST | `/api/drafts` | `{transcript, max_words?}` | draft script |
| POST | `/api/validate` | script | `{ok, errors, stats}` |
| GET | `/api/script` | — | `script.json` |
| PUT | `/api/script?force=&video_id=` | script | saves; `422` with `errors` when invalid; tracks a version |
| GET | `/api/videos` | — | tracked videos with counts |
| GET | `/api/videos/{video_id}` | — | video, transcript, scripts, files, transactions |
| DELETE | `/api/videos/{video_id}` | — | forget a video |
| GET | `/api/scripts` | — | current scripts |
| GET | `/api/scripts/{pk}` | — | one script version with body |

Tracked data lives in `Backend/storage/data/` (`shorts.db` + `files/`), created
on first use and git-ignored. Override the location with `SHORTS_STORAGE_DIR`.

Fetch failures map to HTTP 400 (bad host/id), 422 (no captions / bad payload),
502 (upstream failed after retries).
