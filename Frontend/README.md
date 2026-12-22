# Shorts Studio — Frontend

No build step. Plain HTML, CSS and ES modules, served by the backend at
`http://127.0.0.1:8000/` (or `http://<server-ip>:8000/` after the AWS deployment
in `../deploy/`). The Town Stories status line also shows the engine CPU budget,
for example `CPU 4/12 cores`.

## Files

| File | Role |
| --- | --- |
| `index.html` | Source → Transcript → Script JSON → Storyboard → Town Stories → Library |
| `styles.css` | Dark theme, responsive 2-column grid, card chips, Town Stories layout, toast |
| `js/api.js` | Only place that talks to the backend (`fetch` + error normalisation) |
| `js/state.js` | Tiny observable store shared by the panels |
| `js/render.js` | Pure DOM rendering from state (transcript, transactions, issues, storyboard, library, town status/job) |
| `js/town.js` | Town Stories panel: story list/detail editors, media, job actions and polling |
| `js/main.js` | Event wiring and the action flow (fetch, draft, validate, save, load, copy, town boot) |

## Connection order

```
index.html
  └─ js/main.js          events: submit, click, input, Ctrl/Cmd+Enter
       ├─ js/state.js    setState(...) → subscribers re-render
       ├─ js/api.js      fetch("/api/...") → ApiError(detail)
       └─ js/render.js   renders state into the four panels
                         │
                         ▼
Backend/api/routes.py    /api/health, /api/transcripts, /api/drafts,
                         /api/validate, /api/script, /api/town/*
  ├─ services/transcripts.py → scripts/fetch/scripts/youtube.py (yt-dlp + retries)
  ├─ services/draft.py       → scripts/validation.py (word budget, enums)
  ├─ services/scripts_store.py → Backend/script.json (atomic write)
  ├─ services/town.py + town_starter.py → ../town-story-engine/make_video.py
  └─ api/deps.py → storage/ShortsStorage
       ├─ storage/repository.py  → SQLite (storage/data/shorts.db)
       └─ storage/file_store.py  → storage/data/files/<video_id>/…
```

## What each panel does

1. **Source** — paste a URL or 11-character id, pick caption languages and retry
   count, press *Fetch transcript*. Shows per-transaction chips
   (`#1 fetch success · 1× · 2.5s`) and the retry/response counters.
2. **Transcript** — caption cues with mm:ss timestamps, metadata line, copy text,
   *Draft scenes*.
3. **Script JSON** — fetch/draft auto-fills a draft; edit by hand or paste your
   own. *Validate* checks all writer rules (Ctrl/Cmd+Enter). *Save script.json*
   refuses invalid scripts; Shift-click forces the save. *Load saved* reads the
   current `Backend/script.json`.
4. **Storyboard** — live scene cards with speaker, text and emotion/camera/
   setting/sfx chips, plus a word-budget bar that turns green inside 100–130.
5. **Town Stories** — engine connection status with Refresh; create a starter
   story from text or from the current Script JSON; pick a clip from the list
   (engine clips show an `engine` chip, Studio-created ones `studio`); edit
   narration and staging (`plan.json`) and save; run Check, Voice, Preview,
   Final or Post and watch the live job log (Cancel stops a running job); play
   the latest video and browse contact sheets. Starter plans show a `starter
   plan` badge until the plan is saved or Check passes. Removing a Studio story
   moves it to `Backend/storage/data/town_trash/`; engine clips cannot be removed
   here. Polling updates only the job log/buttons, so it does not replace the
   editor or steal focus; editors become read-only while a job runs.
6. **Library** — every video tracked in SQLite: transcript count, saved script
   versions and files. Pick a video to inspect its transcript, script versions
   (Load puts one back in the editor), stored file paths and logged
   transactions. *Forget* removes the video, its rows and its folder.
   Saving while a video is selected attaches a new version to it; fetching a
   transcript auto-selects that video.

The editor re-renders the storyboard as you type (parsed locally, no network);
the API is only called on explicit *Validate* / *Save* / *Load* / *Fetch*.

## Run

```bash
cd Backend
.venv/bin/uvicorn api.main:app --reload --port 8000
# open http://127.0.0.1:8000
```

If you open `index.html` from the filesystem instead, start the API with CORS
enabled (it is on by default) and point `BASE` in `js/api.js` at
`http://127.0.0.1:8000/api`.
