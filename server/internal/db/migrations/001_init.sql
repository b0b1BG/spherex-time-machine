CREATE TABLE IF NOT EXISTS fields (
    id         TEXT PRIMARY KEY,
    ra         REAL NOT NULL,
    dec        REAL NOT NULL,
    size       REAL NOT NULL,
    status     TEXT NOT NULL,          -- queued | running | ready | failed
    built_at   TEXT
);

CREATE TABLE IF NOT EXISTS jobs (
    id          TEXT PRIMARY KEY,
    field_id    TEXT NOT NULL,
    ra          REAL NOT NULL,
    dec         REAL NOT NULL,
    size        REAL NOT NULL,
    status      TEXT NOT NULL,         -- queued | running | done | failed
    progress    INTEGER NOT NULL DEFAULT 0,
    total       INTEGER NOT NULL DEFAULT 10,
    message     TEXT NOT NULL DEFAULT '',
    error       TEXT,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS jobs_field ON jobs(field_id, status);

CREATE TABLE IF NOT EXISTS candidates (
    id         TEXT PRIMARY KEY,       -- <field_id>:<candidate id>
    field_id   TEXT NOT NULL,
    data_json  TEXT NOT NULL,
    score      REAL NOT NULL,
    label      TEXT NOT NULL           -- known | unknown | test-moved | test-static
);
CREATE INDEX IF NOT EXISTS candidates_field ON candidates(field_id);

CREATE TABLE IF NOT EXISTS votes (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    candidate_id TEXT NOT NULL,
    session_id   TEXT NOT NULL,
    answer       TEXT NOT NULL,        -- moved | static | artifact | unsure
    nickname     TEXT,
    created_at   TEXT NOT NULL,
    UNIQUE(candidate_id, session_id)
);
CREATE INDEX IF NOT EXISTS votes_candidate ON votes(candidate_id);

CREATE TABLE IF NOT EXISTS sessions (
    id          TEXT PRIMARY KEY,
    tests_seen  INTEGER NOT NULL DEFAULT 0,
    tests_right INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT NOT NULL
);
