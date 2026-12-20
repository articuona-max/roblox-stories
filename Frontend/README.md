# Shorts Studio — Frontend

No build step. Plain HTML, CSS and ES modules, served by the backend at
`http://127.0.0.1:8000/`.

## Files

| File | Role |
| --- | --- |
| `index.html` | Source → Transcript → Script JSON → Storyboard, plus the Library panel |
| `styles.css` | Dark theme, responsive 2-column grid, card chips, toast |
| `js/api.js` | Only place that talks to the backend (`fetch` + error normalisation) |
| `js/state.js` | Tiny observable store shared by the panels |
| `js/render.js` | Pure DOM rendering from state (transcript, transactions, issues, storyboard, toast) |
| `js/main.js` | Event wiring and the action flow (fetch, draft, validate, save, load, copy) |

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
                         /api/validate, /api/script
  ├─ services/transcripts.py → scripts/fetch/scripts/youtube.py (yt-dlp + retries)
  ├─ services/draft.py       → scripts/validation.py (word budget, enums)
  ├─ services/scripts_store.py → Backend/script.json (atomic write)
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
5. **Library** — every video tracked in SQLite: transcript count, saved script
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
