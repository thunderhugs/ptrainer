"""Connection management and versioned schema migrations for the ptrainer SQLite store."""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path

SCHEMA_VERSION = 2

DEFAULT_DB_PATH = Path(__file__).resolve().parent.parent.parent / "data" / "ptrainer.db"

DEFAULT_REST_KCAL = 1850
DEFAULT_REST_PROTEIN = 150
DEFAULT_TRAINING_KCAL = 2150
DEFAULT_TRAINING_PROTEIN = 165

SCHEMA_SQL_V1 = """
CREATE TABLE IF NOT EXISTS days (
    date TEXT PRIMARY KEY,
    day_type TEXT CHECK(day_type IN ('rest', 'training')),
    kcal_target INTEGER,
    protein_target INTEGER,
    notes TEXT
);

CREATE TABLE IF NOT EXISTS meals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    date TEXT NOT NULL REFERENCES days(date),
    time TEXT,
    description TEXT NOT NULL,
    source TEXT CHECK(source IN ('manual', 'label_photo', 'dish_photo', 'estimate')),
    kcal INTEGER,
    protein_g REAL,
    carbs_g REAL,
    fat_g REAL,
    confidence TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_meals_date ON meals(date);

CREATE TABLE IF NOT EXISTS foods (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    brand TEXT,
    barcode TEXT,
    per_100g_kcal REAL,
    per_100g_protein REAL,
    per_100g_carbs REAL,
    per_100g_fat REAL,
    serving_desc TEXT,
    serving_g REAL,
    tags TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE(name, brand)
);

CREATE TABLE IF NOT EXISTS sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    date TEXT NOT NULL REFERENCES days(date),
    split TEXT,
    duration_min INTEGER,
    session_rpe REAL,
    notes TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_sessions_date ON sessions(date);

CREATE TABLE IF NOT EXISTS sets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER NOT NULL REFERENCES sessions(id),
    exercise TEXT NOT NULL REFERENCES exercises(name),
    set_no INTEGER NOT NULL,
    weight_kg REAL,
    reps INTEGER,
    rir REAL,
    flags TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_sets_session ON sets(session_id);
CREATE INDEX IF NOT EXISTS idx_sets_exercise ON sets(exercise);

CREATE TABLE IF NOT EXISTS exercises (
    name TEXT PRIMARY KEY,
    muscle_groups TEXT,
    equipment TEXT,
    constraint_tags TEXT
);

CREATE TABLE IF NOT EXISTS constraints (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tag TEXT NOT NULL,
    description TEXT NOT NULL,
    active_from TEXT,
    active_to TEXT
);

CREATE TABLE IF NOT EXISTS raw_notes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER REFERENCES sessions(id),
    date TEXT,
    content TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_raw_notes_date ON raw_notes(date);

CREATE VIRTUAL TABLE IF NOT EXISTS raw_notes_fts USING fts5(
    content, content='raw_notes', content_rowid='id'
);
CREATE TRIGGER IF NOT EXISTS raw_notes_ai AFTER INSERT ON raw_notes BEGIN
    INSERT INTO raw_notes_fts(rowid, content) VALUES (new.id, new.content);
END;
CREATE TRIGGER IF NOT EXISTS raw_notes_ad AFTER DELETE ON raw_notes BEGIN
    INSERT INTO raw_notes_fts(raw_notes_fts, rowid, content) VALUES ('delete', old.id, old.content);
END;
CREATE TRIGGER IF NOT EXISTS raw_notes_au AFTER UPDATE ON raw_notes BEGIN
    INSERT INTO raw_notes_fts(raw_notes_fts, rowid, content) VALUES ('delete', old.id, old.content);
    INSERT INTO raw_notes_fts(rowid, content) VALUES (new.id, new.content);
END;

CREATE TABLE IF NOT EXISTS research (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    authors TEXT,
    year INTEGER,
    tags TEXT,
    file_name TEXT,
    full_text TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE VIRTUAL TABLE IF NOT EXISTS research_fts USING fts5(
    title, full_text, content='research', content_rowid='id'
);
CREATE TRIGGER IF NOT EXISTS research_ai AFTER INSERT ON research BEGIN
    INSERT INTO research_fts(rowid, title, full_text) VALUES (new.id, new.title, new.full_text);
END;
CREATE TRIGGER IF NOT EXISTS research_ad AFTER DELETE ON research BEGIN
    INSERT INTO research_fts(research_fts, rowid, title, full_text)
        VALUES ('delete', old.id, old.title, old.full_text);
END;
CREATE TRIGGER IF NOT EXISTS research_au AFTER UPDATE ON research BEGIN
    INSERT INTO research_fts(research_fts, rowid, title, full_text)
        VALUES ('delete', old.id, old.title, old.full_text);
    INSERT INTO research_fts(rowid, title, full_text) VALUES (new.id, new.title, new.full_text);
END;

CREATE TABLE IF NOT EXISTS insights (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    date TEXT NOT NULL,
    kind TEXT NOT NULL,
    content TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_insights_date ON insights(date);
"""

SCHEMA_SQL_V2 = """
CREATE TABLE IF NOT EXISTS bodyweight (
    date TEXT PRIMARY KEY REFERENCES days(date),
    weight_kg REAL NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
"""

MIGRATIONS: list[tuple[int, str]] = [
    (1, SCHEMA_SQL_V1),
    (2, SCHEMA_SQL_V2),
]

SEED_CONSTRAINTS = [
    (
        "overhead_press_excluded",
        "shoulder impingement — no overhead pressing of any kind",
        "2026-05-31",
        None,
    ),
    (
        "bicep_load_caution",
        "left bicep tendon — avoid heavy direct bicep loading, monitor on pulls",
        "2026-05-31",
        None,
    ),
]


def get_connection(db_path: Path | str | None = None) -> sqlite3.Connection:
    path = Path(db_path) if db_path else Path(os.environ.get("PTRAINER_DB_PATH", DEFAULT_DB_PATH))
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA foreign_keys = ON")
    migrate(conn)
    return conn


def migrate(conn: sqlite3.Connection) -> None:
    current_version = conn.execute("PRAGMA user_version").fetchone()[0]
    for version, sql in MIGRATIONS:
        if version <= current_version:
            continue
        conn.executescript(sql)
        if version == 1:
            _seed_constraints(conn)
        conn.execute(f"PRAGMA user_version = {version}")
    conn.commit()


def _seed_constraints(conn: sqlite3.Connection) -> None:
    existing = {row[0] for row in conn.execute("SELECT tag FROM constraints")}
    for tag, description, active_from, active_to in SEED_CONSTRAINTS:
        if tag in existing:
            continue
        conn.execute(
            "INSERT INTO constraints (tag, description, active_from, active_to) "
            "VALUES (?, ?, ?, ?)",
            (tag, description, active_from, active_to),
        )
