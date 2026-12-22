# Backlog — Roblox Shorts pipeline

Review snapshot: 2 commits on `main`, working tree clean, 30 tests passing,
`Backend/script.json` valid (16 scenes, 113 words). Storage DB is empty
(0 videos). Dev server was running on `:8000` (`--reload`).

Legend: `[x]` done · `[ ]` open · `⚠` needs review

## Done

### Script
- [x] 9:16 Shorts script in `Backend/script.json` (100–130 words, ≤12 words/line, 2 dialogue lines, twist ending).

### Fetch layer
- [x] `scripts/fetch/scripts/interface.py` — abstract `ScriptSource`, `Transaction`, `TransactionLog`.
- [x] `scripts/fetch/scripts/errors.py` — `InvalidRequest`, `PermanentFetchError`, `RetryableFetchError`, `RetryExhausted`, `TranscriptUnavailable`, `ValidationError`.
- [x] `scripts/fetch/scripts/youtube.py` — yt-dlp metadata + captions (json3/vtt), manual→auto fallback, noise-cue filter, exponential backoff + jitter, bounded retries, per-attempt transaction/response counters, CLI.
- [x] 13 offline tests (retry caps, permanent fail-fast, parsing, URL normalisation, validation).

### Validation
- [x] `scripts/validation.py` — single source of truth for enums + rules (word budget, line length, dialogue count, banned openers, question ending).
- [x] `Backend/validate_script.py` CLI on top of it.

### API
- [x] FastAPI app `api/main.py` serving `Frontend/` + `/api/*`.
- [x] Routes: `health`, `transcripts`, `drafts`, `validate`, `script` (GET/PUT), `videos` (list/detail/delete), `scripts` (list/detail).
- [x] `api/services/draft.py` — deterministic transcript→draft builder (chunking, enum cycling, dialogue promotion, budget clamp).
- [x] 5 draft unit tests. Error mapping 400/404/422/502.

### Storage
- [x] SQLite DB layer: `schema.sql`, `database.py` (WAL, FK on, per-op connection, migrate), `repository.py` (upserts, versioning, counts).
- [x] File layer: `file_store.py` (per-video folders, atomic writes, sha256, path-traversal guard, folder removal).
- [x] Facade `ShortsStorage`: transcript records DB row + artifact + transactions; script records new version + artifact; delete video cleans rows/files/folder; standalone scripts kept under `_standalone/`.
- [x] 12 storage tests. Runtime data under `Backend/storage/data/` (git-ignored, `SHORTS_STORAGE_DIR` override).

### Frontend
- [x] `Frontend/` no-build ES modules: `index.html`, `styles.css`, `js/api.js`, `js/state.js`, `js/render.js`, `js/main.js`.
- [x] Panels: Source → Transcript → Script JSON → Storyboard → Library; transaction chips, issue list, budget bar, toast, Ctrl/Cmd+Enter validate, Shift-save force.
- [x] Library panel: tracked videos, transcript, script versions with Load, files with sizes, transactions, Forget.
- [x] Headless Chromium runs verified fetch → draft → validate → save versions → forget; screenshots checked.

### Town Stories integration
- [x] `api/services/town_starter.py` — pure plain-text / Roblox Script JSON → starter town `plan.json` mapper (sets, cast, faces, run marks) + slug/name rules.
- [x] `api/services/town.py` — engine discovery/status/cast, story list/detail/create/update, per-clip `studio.json`, job runner (`check`/`voice`/`preview`/`final`/`post`) with logs, polling, cancel, safe media serving, trash-move delete (engine clips protected).
- [x] `/api/town/*` routes + models; `/api/health` reports engine status.
- [x] 7 starter tests + 13 bridge tests (fake engine, real subprocesses); all 50 backend tests pass.
- [x] Frontend Town Stories panel (`Frontend/js/town.js`): engine status, story list/badges, starter creation from text or Script JSON, narration/plan editors, job buttons/live log/cancel, video player, contact sheets, remove (managed only).
- [x] Live smoke: `hear_thoughts` check = 0 problems in ~20 s; media range requests work; headless Chromium verified list/switch/create/edit/check polling focus/create from Script JSON/delete with no console errors.
- [x] Rolling YouTube `json3` caption cues end at the next cue start (no overlap); parser test added.
- [x] CPU throttling for town jobs: `nice` 10 + `taskset` CPU budget (`TOWN_CPU_CORES`, `TOWN_CPU_NICE`); status/UI show the budget.
- [x] Docs updated (`README.md`, `Backend/README.md`, `Frontend/README.md`).
- [x] Amazon Linux 2023 deployment: `deploy/amazon-linux/bootstrap.sh` (AL2023 packages, Blender 5.2.6, static FFmpeg, Python 3.11 venvs, systemd + Xvfb), `deploy/aws/launch.sh` (AL2023 AMI, security group port 8000, EC2 launch, health wait), `deploy/README.md`.
- [ ] `hear_thoughts` still has only partial preview videos — run **Final** in Town Stories to produce full 1080×1920 `out.mp4`.

### Docs
- [x] `README.md`, `Backend/README.md`, `Backend/storage/README.md`, `Frontend/README.md`.

## Open

- [ ] API route tests (currently only smoke-tested by hand / headless browser; unit tests cover services, not `routes.py`).
- [ ] Commit the headless e2e scripts (currently in `/tmp/opencode`, not in repo).
- [ ] Connector for "transcript → real Shorts script" is still the writer (me), the draft builder is heuristic only.
- [ ] Pagination/query on `GET /api/videos` (repository supports `limit/offset`, route does not expose them).
- [ ] Script version pruning / delete endpoint (old `<slug>-v<n>.json` artifacts accumulate).
- [ ] Authentication / HTTPS before exposing the app to untrusted users (the AWS launcher scopes port 8000 to a CIDR, default your IP /32).
- [ ] Optional: audio/thumbnail artifact kinds already allowed by `files.kind` but nothing writes them yet.

## Review for mistakes (from a pass over the code)

`⚠ 1` **Saving can attach to the wrong video** — `loadSaved()` loads `script.json` but leaves `state.videoId` from whatever library row was last selected; pressing Save then versions it under that video. Fix: clear `videoId` on Load saved, or store the owner in the loaded file.
`⚠ 2` **Standalone artifact name collision** — standalone scripts version per *title*, and the file is `<slug>-v<n>.json`; two different titles with the same slug (e.g. `Ten Arms!` / `Ten Arms`) overwrite each other. Versions in SQLite stay distinct.
`⚠ 3` **Health check creates the data dir** — `GET /api/health` calls `get_storage()`, which mkdirs `storage/data` and creates `shorts.db`; harmless but a GET with a side effect.
`⚠ 4` **Draft dialogue can be a fragment** — when no 3–6 word line exists, `_split_dialogue` cuts the tail tokens (e.g. `"I never bought."`), producing grammar that the writer must fix. Valid for the validator, ugly for humans.
`⚠ 5` **Deleting a video deletes its script history** — by design, but irreversible; no soft-delete / archive.
`⚠ 6` **Transcript timestamps are second-resolution** — `fetched_at` uses `isoformat(timespec="seconds")`; two language rows fetched in the same second tie-break by `pk`, so "latest" could be ambiguous.
`⚠ 7` **Short transcripts cannot draft valid scripts** — under ~100 words the draft stays below the 100-word floor; the UI shows the validation error rather than inventing content (expected, but worth confirming).
`⚠ 8` **Local-dev defaults** — CORS `*`, no auth, `--reload` server; fine for localhost, not for exposure.

## Commands

```bash
cd Backend
.venv/bin/uvicorn api.main:app --reload --port 8000   # app + UI
.venv/bin/python validate_script.py script.json
.venv/bin/python -m unittest discover -s scripts/fetch/tests -t .
.venv/bin/python -m unittest discover -s api/tests -t .
.venv/bin/python -m unittest discover -s storage/tests -t .
```
