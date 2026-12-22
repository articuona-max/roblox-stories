# Roblox Shorts pipeline

```
Roblox/
├─ Backend/    fetch + validate + API + script.json + .venv
├─ Frontend/   browser UI served by the backend
└─ deploy/     Amazon Linux 2023 installer + AWS EC2 launcher
```

Town Stories are made with the separate `../town-story-engine` project (next to
`Roblox/`); Studio lists its clips and drives its `make_video.py` commands.

## Backend

- `script.json` — the 9:16 Shorts script (16 scenes, ~113 words, ~35s).
- `scripts/fetch/scripts/youtube.py` — YouTube transcript source built on yt-dlp.
- `scripts/fetch/scripts/interface.py` — abstract `ScriptSource` + transaction log.
- `scripts/fetch/scripts/errors.py` — error hierarchy.
- `scripts/validation.py` — writer rules shared by CLI, API and draft builder.
- `validate_script.py` — CLI rule check.
- `api/` — FastAPI server that exposes the pipeline and serves `Frontend/`.
- `api/services/town.py` + `town_starter.py` — Town Story Engine bridge: discovers
  `../town-story-engine`, creates starter stories from text or Script JSON, edits
  `script.txt` / `plan.json`, and runs `check`, `voice`, `preview`, `final`, `post`
  as background jobs. Override discovery with `TOWN_ENGINE_DIR` and the engine's
  Python with `TOWN_ENGINE_PYTHON`. Jobs are throttled with `nice` 10 and pinned to
  a CPU budget (`TOWN_CPU_CORES`, default `min(4, available cores - 2)`;
  `TOWN_CPU_NICE` changes priority). Status reports the budget; for example a
  12-core host defaults to `CPU 4/12 cores`.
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

## Deploy on AWS (Amazon Linux 2023)

`deploy/` contains an Amazon Linux 2023 installer (`deploy/amazon-linux/bootstrap.sh`),
systemd service (`town-studio.service`), Xvfb launcher (`run-studio.sh`) and an EC2
launcher (`deploy/aws/launch.sh`). The launcher opens the app port (default TCP
8000) in a security group and launches an instance that runs the API + UI on
`0.0.0.0:8000` with Blender, FFmpeg and Python installed.

```bash
# Push the repos first: the server clones the refs below.
chmod +x deploy/aws/launch.sh deploy/amazon-linux/bootstrap.sh deploy/amazon-linux/run-studio.sh
deploy/aws/launch.sh --region us-east-1 --name town-studio --dry-run   # preview
deploy/aws/launch.sh --region us-east-1 --name town-studio             # provision
```

By default only your current public IP is allowed to reach the port; pass
`--allowed-cidr 0.0.0.0/0` to make it public. The app has no login yet, so keep
the security group restricted. The server keeps data in
`/var/lib/town-studio/storage` and starts at boot by systemd. See
[`deploy/README.md`](deploy/README.md) for options, manual install on an existing
AL2023 instance, CPU throttling and logs.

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
Storyboard → Town Stories → Library, wired to `/api/health`, `/api/transcripts`,
`/api/drafts`, `/api/validate`, `/api/script`, `/api/videos`, `/api/scripts` and
`/api/town/*`.

## Town Stories

The **Town Stories** panel appears below the storyboard. It shows engine status
(Blender, FFmpeg, Python packages), lists existing engine clips such as
`hear_thoughts` and `demo`, and lets you:

1. Create a starter story from plain text or the current **Script JSON**.
2. Edit narration (`script.txt`) and staging (`plan.json`), then save.
3. Run **Check** (no rendering), **Voice**, **Preview** (540×960), **Final**
   (1080×1920, slow) and **Post** jobs, watching live logs and cancelling if needed.
4. Play the latest video and open contact sheets. Studio-created stories can be
   removed; their folder is moved to `Backend/storage/data/town_trash/`. Engine
   clips are protected from deletion.

Auto-built starter plans are honestly marked `starter plan`: they include basic
sets, marks and faces, but usually still need staging fixes that **Check** lists
(hook motion, picture matches, camera/crowd collisions). `hear_thoughts` is the
verified flagship clip (317 words, 46 beats, 93 s, Check = 0 problems); only
partial preview videos exist for it so far, so use **Final** when you want the
full `out.mp4`. Job logs live in `Backend/storage/data/town_jobs/`.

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
| GET | `/api/town/status` | — | engine path, Python/Blender/FFmpeg readiness, clip/job counts |
| GET | `/api/town/cast` | — | town engine avatars with roles |
| GET | `/api/town/stories` | — | engine clips with words, beats, voice/video/check badges |
| POST | `/api/town/stories` | `{title?, script?, roblox_script?, target_seconds?}` | create starter story (`201`) |
| GET | `/api/town/stories/{name}` | — | story detail: script, plan, artifacts, media URLs, jobs |
| PUT | `/api/town/stories/{name}/script` | `{text}` | save narration |
| PUT | `/api/town/stories/{name}/plan` | `{plan}` | save staging JSON |
| DELETE | `/api/town/stories/{name}` | — | move a Studio-created story to `town_trash` (engine clips return `409`) |
| GET | `/api/town/stories/{name}/media/{filename}` | — | serve video/contact sheet (supports ranges) |
| POST | `/api/town/stories/{name}/jobs` | `{action, target_seconds?}` | start `check`/`voice`/`preview`/`final`/`post` (`202`) |
| GET | `/api/town/jobs` | `?story=` | recent jobs |
| GET | `/api/town/jobs/{id}` | — | job status, output, summary |
| POST | `/api/town/jobs/{id}/cancel` | — | stop a running job |

Tracked data lives in `Backend/storage/data/` (`shorts.db`, `files/`,
`town_jobs/`, `town_trash/`), created on first use and git-ignored. Override the
location with `SHORTS_STORAGE_DIR`. Town engine errors map to `422` (bad input),
`404` (missing story/job/media), `409` (busy job or protected engine clip) and
`503` (engine unavailable).

Fetch failures map to HTTP 400 (bad host/id), 422 (no captions / bad payload),
502 (upstream failed after retries).
