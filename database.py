"""SQLite connection handling and the database schema."""
import sqlite3

from flask import current_app, g

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    name          TEXT NOT NULL,
    student_id    TEXT NOT NULL UNIQUE,
    email         TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    gender        TEXT,
    department    TEXT,
    habits        TEXT NOT NULL DEFAULT '[]',   -- JSON list, e.g. ["Non-smoker","Early riser"]
    preferred_time TEXT,                         -- "HH:MM", used by the match score
    area_name     TEXT,                          -- the user's chosen area, e.g. "Dhanmondi"
    area_lat      REAL,
    area_lng      REAL,
    radius_km     REAL NOT NULL DEFAULT 5,
    budget_min    REAL,
    budget_max    REAL,
    created_at    TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS mate_requests (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id         INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    category        TEXT NOT NULL CHECK (category IN ('Transport','Restaurant','Roommate','Housemate')),
    title           TEXT NOT NULL,
    reason          TEXT,                        -- "Why do you need a mate?"
    event_date      TEXT,                        -- YYYY-MM-DD (move-in date for Roommate/Housemate)
    event_time      TEXT,                        -- HH:MM (optional for Roommate/Housemate)
    location_name   TEXT,                        -- pickup / restaurant / housing location
    location_lat    REAL,
    location_lng    REAL,
    destination_name TEXT,                       -- Transport only
    destination_lat REAL,
    destination_lng REAL,
    area            TEXT,                        -- neighbourhood, used by the area filter
    mates_needed    INTEGER NOT NULL DEFAULT 1 CHECK (mates_needed BETWEEN 1 AND 20),
    mates_joined    INTEGER NOT NULL DEFAULT 0 CHECK (mates_joined >= 0),
    budget          REAL,                        -- BDT per mate
    requirements    TEXT NOT NULL DEFAULT '[]',  -- JSON list of requirement chips
    accompany_note  TEXT,                        -- "Who will accompany whom?"
    status          TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('draft','active','closed')),
    created_at      TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at      TEXT NOT NULL DEFAULT (datetime('now')),
    closed_at       TEXT
);

CREATE INDEX IF NOT EXISTS idx_requests_user     ON mate_requests(user_id);
CREATE INDEX IF NOT EXISTS idx_requests_browse   ON mate_requests(status, category, event_date);
"""


def get_db():
    """One SQLite connection per request."""
    if "db" not in g:
        conn = sqlite3.connect(current_app.config["DATABASE_PATH"])
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        g.db = conn
    return g.db


def close_db(exception=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db(path):
    """Create the tables if they do not exist yet."""
    conn = sqlite3.connect(path)
    conn.executescript(SCHEMA)
    conn.commit()
    conn.close()
