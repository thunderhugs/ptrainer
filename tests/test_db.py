import sqlite3

from ptrainer import db


def test_schema_version_set(conn):
    assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION


def test_all_tables_created(conn):
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE type IN ('table', 'view') "
        "AND name NOT LIKE 'sqlite_%'"
    ).fetchall()
    names = {r[0] for r in rows}
    expected = {
        "days",
        "meals",
        "foods",
        "sessions",
        "sets",
        "exercises",
        "constraints",
        "raw_notes",
        "raw_notes_fts",
        "research",
        "research_fts",
        "insights",
        "bodyweight",
    }
    assert expected <= names


def test_constraints_seeded(conn):
    rows = conn.execute("SELECT tag FROM constraints ORDER BY tag").fetchall()
    tags = [r[0] for r in rows]
    assert tags == ["bicep_load_caution", "overhead_press_excluded"]


def test_migrate_is_idempotent(conn):
    db.migrate(conn)
    db.migrate(conn)
    rows = conn.execute("SELECT tag FROM constraints").fetchall()
    assert len(rows) == 2


def test_wal_mode_enabled(conn):
    mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
    assert mode == "wal"


def test_foreign_keys_enabled(conn):
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1


def test_day_type_check_constraint(conn):
    import pytest

    conn.execute("INSERT INTO days (date, day_type) VALUES ('2026-01-01', 'training')")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO days (date, day_type) VALUES ('2026-01-02', 'bogus')")


def test_incremental_migration_from_v1(tmp_path):
    path = tmp_path / "v1.db"
    conn = sqlite3.connect(path)
    conn.executescript(db.SCHEMA_SQL_V1)
    conn.execute("PRAGMA user_version = 1")
    conn.commit()
    conn.close()

    upgraded = db.get_connection(path)
    assert upgraded.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION
    upgraded.execute("INSERT INTO days (date) VALUES ('2026-01-01')")
    upgraded.execute("INSERT INTO bodyweight (date, weight_kg) VALUES ('2026-01-01', 80.5)")
    upgraded.commit()
    row = upgraded.execute("SELECT weight_kg FROM bodyweight WHERE date = '2026-01-01'").fetchone()
    assert row[0] == 80.5
    upgraded.close()


def test_raw_notes_fts_search(conn):
    conn.execute(
        "INSERT INTO raw_notes (date, content) "
        "VALUES ('2026-01-01', 'shoulder pain on overhead press')"
    )
    conn.commit()
    rows = conn.execute(
        "SELECT rowid FROM raw_notes_fts WHERE raw_notes_fts MATCH 'shoulder'"
    ).fetchall()
    assert len(rows) == 1


def test_research_fts_search(conn):
    conn.execute(
        "INSERT INTO research (title, full_text) "
        "VALUES ('Progressive Overload Study', 'volume and hypertrophy')"
    )
    conn.commit()
    rows = conn.execute(
        "SELECT rowid FROM research_fts WHERE research_fts MATCH 'hypertrophy'"
    ).fetchall()
    assert len(rows) == 1
