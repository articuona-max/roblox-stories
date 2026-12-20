# Storage layer

Two layers under one folder:

- **DB layer** (`database.py`, `repository.py`) — SQLite tracking of videos,
  transcripts, versioned scripts, tracked files and fetch transactions.
- **File layer** (`file_store.py`) — per-video folders on disk with atomic
  writes and sha256 checksums.
- **Facade** (`service.py`) — `ShortsStorage` ties both together so one call
  records a transcript or a script version in SQL *and* writes the artifact.

Runtime data lives in `storage/data/` (git-ignored) and is created on first use:

```
storage/data/
├─ shorts.db                                   SQLite (WAL)
└─ files/
   ├─ <video_id>/transcripts/en-manual.json
   ├─ <video_id>/scripts/the-fifth-arm-v1.json
   ├─ <video_id>/scripts/the-fifth-arm-v2.json
   └─ _standalone/scripts/<title-slug>-v1.json  scripts saved without a video
```

## Schema (`schema.sql`, `PRAGMA user_version = 1`)

| Table | Holds | Key columns |
| --- | --- | --- |
| `videos` | one row per tracked YouTube video | `video_id UNIQUE`, title/channel/duration, caption meta, timestamps |
| `transcripts` | latest transcript per `(video, language, source)` | `text`, `word_count`, `cues_json`, `fetched_at`; FK → `videos` CASCADE |
| `scripts` | every saved script version | `version`, `is_current`, `source`, `valid`, counts, `body_json`; FK → `videos` SET NULL |
| `files` | every artifact written to the file layer | `rel_path UNIQUE`, `kind`, `size_bytes`, `sha256`, `mime`; FKs → `videos`, `scripts` |
| `transactions` | fetch/caption attempts logged from the API report | `operation`, `status`, `attempts`, `duration`, `payload_json` |

Rules:

- Re-fetching the same video upserts the `videos` row, replaces the transcript
  row for that language/source, overwrites the same JSON artifact and appends
  new transaction rows (nothing duplicates).
- Saving a script inserts a new row with `version = max + 1` (per video, or
  per title for standalone scripts), flips the previous version's
  `is_current` to 0 and writes `<slug>-v<n>.json`.
- Invalid scripts are still tracked, flagged `valid = 0`.
- Deleting a video removes its rows, its file rows, its folder on disk and its
  scripts; standalone scripts are untouched.

## File layer safety

`FileStore` validates every path segment (`folder`, `kind`, `name`), writes via
temp file + `os.replace`, and `resolve()` refuses anything that climbs out of
the storage root (`../`, absolute paths). `remove_folder` only accepts a single
validated folder name.

## Use from Python

```python
from storage import ShortsStorage

storage = ShortsStorage()                          # defaults to storage/data
storage.record_transcript(transcript, report)      # video + transcript + file + transactions
storage.record_script(script, video_id="dQw4w9WgXcQ")  # or omit video_id for standalone

storage.list_videos()                              # summaries with counts
storage.get_video("dQw4w9WgXcQ")                   # video, transcript, scripts, files, transactions
storage.get_script(script_pk)                      # one version incl. parsed script body
storage.read_file("dQw4w9WgXcQ/scripts/the-fifth-arm-v1.json")
storage.delete_video("dQw4w9WgXcQ")
storage.stats()
```

Point the API at another root with `SHORTS_STORAGE_DIR=/path/to/data`.

## Tests

```bash
cd Backend
.venv/bin/python -m unittest discover -s storage/tests -t . -v
```
