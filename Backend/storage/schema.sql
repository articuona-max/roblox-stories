PRAGMA journal_mode = WAL;

CREATE TABLE IF NOT EXISTS videos (
    pk INTEGER PRIMARY KEY AUTOINCREMENT,
    video_id TEXT NOT NULL UNIQUE,
    url TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL DEFAULT '',
    channel TEXT NOT NULL DEFAULT '',
    duration REAL NOT NULL DEFAULT 0,
    upload_date TEXT NOT NULL DEFAULT '',
    view_count INTEGER,
    is_live INTEGER NOT NULL DEFAULT 0,
    thumbnail TEXT NOT NULL DEFAULT '',
    language TEXT NOT NULL DEFAULT '',
    caption_source TEXT NOT NULL DEFAULT '',
    caption_format TEXT NOT NULL DEFAULT '',
    word_count INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS transcripts (
    pk INTEGER PRIMARY KEY AUTOINCREMENT,
    video_pk INTEGER NOT NULL REFERENCES videos(pk) ON DELETE CASCADE,
    language TEXT NOT NULL DEFAULT '',
    caption_source TEXT NOT NULL DEFAULT '',
    caption_format TEXT NOT NULL DEFAULT '',
    text TEXT NOT NULL DEFAULT '',
    word_count INTEGER NOT NULL DEFAULT 0,
    cues_json TEXT NOT NULL DEFAULT '[]',
    fetched_at TEXT NOT NULL,
    UNIQUE (video_pk, language, caption_source)
);

CREATE TABLE IF NOT EXISTS scripts (
    pk INTEGER PRIMARY KEY AUTOINCREMENT,
    video_pk INTEGER REFERENCES videos(pk) ON DELETE SET NULL,
    title TEXT NOT NULL,
    hook_summary TEXT NOT NULL DEFAULT '',
    body_json TEXT NOT NULL,
    word_count INTEGER NOT NULL DEFAULT 0,
    scene_count INTEGER NOT NULL DEFAULT 0,
    dialogue_lines INTEGER NOT NULL DEFAULT 0,
    valid INTEGER NOT NULL DEFAULT 0,
    version INTEGER NOT NULL DEFAULT 1,
    source TEXT NOT NULL DEFAULT 'manual',
    is_current INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_scripts_video ON scripts (video_pk, is_current);
CREATE INDEX IF NOT EXISTS idx_scripts_title ON scripts (title);

CREATE TABLE IF NOT EXISTS files (
    pk INTEGER PRIMARY KEY AUTOINCREMENT,
    video_pk INTEGER REFERENCES videos(pk) ON DELETE SET NULL,
    script_pk INTEGER REFERENCES scripts(pk) ON DELETE SET NULL,
    kind TEXT NOT NULL,
    rel_path TEXT NOT NULL UNIQUE,
    size_bytes INTEGER NOT NULL DEFAULT 0,
    sha256 TEXT NOT NULL DEFAULT '',
    mime TEXT NOT NULL DEFAULT 'application/json',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_files_video ON files (video_pk);

CREATE TABLE IF NOT EXISTS transactions (
    pk INTEGER PRIMARY KEY AUTOINCREMENT,
    video_pk INTEGER REFERENCES videos(pk) ON DELETE SET NULL,
    operation TEXT NOT NULL,
    target TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    error TEXT,
    duration REAL NOT NULL DEFAULT 0,
    payload_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_transactions_video ON transactions (video_pk);
