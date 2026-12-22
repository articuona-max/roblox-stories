# Roblox Shorts pipeline — Backend

- `script.json` — the 9:16 Shorts script (16 scenes, ~113 words, ~35s).
- `scripts/fetch/scripts/youtube.py` — YouTube transcript source built on yt-dlp.
- `scripts/fetch/scripts/interface.py` — abstract `ScriptSource` plus the transaction log.
- `scripts/fetch/scripts/errors.py` — error hierarchy.
- `scripts/validation.py` — writer rules shared by the CLI, the API and the draft builder.
- `validate_script.py` — CLI rule check.
- `api/` — FastAPI server: routes, services, models, tests.
- `api/services/town.py` / `town_starter.py` — bridge to `../town-story-engine`
  (`make_video.py new/voice/check/preview/final/post`), starter plan builder,
  job runner, safe media serving.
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
| GET | `/api/town/status` | — | engine root, Python/Blender/FFmpeg readiness, clip/job counts |
| GET | `/api/town/cast` | — | town avatars + roles |
| GET | `/api/town/stories` | — | clips with words/beats/voice/video/check summary |
| POST | `/api/town/stories` | `{title?, script?, roblox_script?, target_seconds?}` | create starter clip (`201`) |
| GET | `/api/town/stories/{name}` | — | detail: script, plan, artifacts, studio metadata, jobs |
| PUT | `/api/town/stories/{name}/script` | `{text}` | atomic save of `script.txt` |
| PUT | `/api/town/stories/{name}/plan` | `{plan}` | validated save of `plan.json` |
| DELETE | `/api/town/stories/{name}` | — | Studio-created story → `storage/data/town_trash/`; engine clips `409` |
| GET | `/api/town/stories/{name}/media/{filename}` | — | serve mp4/webm/jpg/png from the clip folder (range-capable) |
| POST | `/api/town/stories/{name}/jobs` | `{action, target_seconds?}` | `check`, `voice`, `preview`, `final`, `post` (`202`) |
| GET | `/api/town/jobs` | `?story=` | job list |
| GET | `/api/town/jobs/{job_id}` | — | status, live output, summary |
| POST | `/api/town/jobs/{job_id}/cancel` | — | terminate the process group |

Fetch errors map to HTTP 400 (bad host/id), 422 (no captions / bad payload) and
502 (upstream failed after retries). Town errors map to 422 (bad input), 404
(missing story/job/media), 409 (busy job or protected engine clip) and 503
(engine unavailable).

## Town Story Engine bridge

The bridge looks for the engine at `TOWN_ENGINE_DIR`, then `../town-story-engine`
next to `Roblox/`. `GET /api/health` includes the same `town` status block as
`/api/town/status`. The engine runs with its own Python (default: first candidate
whose interpreter imports `edge_tts`, `numpy` and `PIL`, typically
`/usr/bin/python3`; override with `TOWN_ENGINE_PYTHON`). Engine clips stay the
source of truth under `bounce/clips/<name>/`; Studio stores per-clip metadata in
`studio.json`, job logs in `storage/data/town_jobs/<job>.log`, and removed Studio
stories in `storage/data/town_trash/`.

Engine jobs (Check, Voice, Preview, Final, Post) are started with `nice` 10 and
pinned with `taskset` to a CPU budget so renders cannot take every core:

- `TOWN_CPU_CORES` — number of logical CPUs (default `max(1, min(4, available - 2))`;
  on 12 cores that is 4, on 4 vCPU servers it is 2).
- `TOWN_CPU_NICE` — niceness 0–19 (default `10`).
- `OMP_NUM_THREADS`, `OPENBLAS_NUM_THREADS`, `MKL_NUM_THREADS` inherit the budget,
  and Blender/FFmpeg child processes inherit the affinity mask.
- `GET /api/town/status` and `/api/health` expose `cpu_cores`, `cpu_limit`,
  `cpu_total` and `cpu_nice`.

For a server, run uvicorn on all interfaces (for example
`.venv/bin/uvicorn api.main:app --host 0.0.0.0 --port 8000`), override
`SHORTS_STORAGE_DIR` to a writable data folder, and use `TOWN_ENGINE_PYTHON` to
point at the engine's virtual environment. The Amazon Linux 2023 installer in
`../deploy/` sets these in `/etc/town-studio.env` and runs the app under systemd
with Xvfb for headless Blender. It opens TCP port 8000 via the EC2 security
group. See `../deploy/README.md`.

Starter plans built from text or Script JSON map settings to town sets, speaker
names to cast avatars and emotions to faces, and are flagged `starter`. They are
a starting point: run **Check** to see remaining hook/picture/camera problems.
`hear_thoughts` is fully staged and checked (0 problems); it currently has only
partial preview renders, so use **Final** to produce `out.mp4`.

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
