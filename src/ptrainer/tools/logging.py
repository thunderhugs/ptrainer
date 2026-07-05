"""Write-side business logic for ptrainer — the only code that mutates ptrainer.db.

Every function opens its own connection (SQLite WAL mode handles single-user
sequential access fine) and returns the stored row(s) as a dict so CLI/MCP
callers can echo/verify what was written. Dates are ISO `YYYY-MM-DD`,
defaulting to "today" in Europe/London. Validation failures raise `ValueError`
with a human-readable message.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from ptrainer import db

LONDON = ZoneInfo("Europe/London")


def today() -> str:
    return datetime.now(LONDON).date().isoformat()


def _ensure_day(conn: sqlite3.Connection, date: str) -> None:
    existing = conn.execute("SELECT 1 FROM days WHERE date = ?", (date,)).fetchone()
    if existing:
        return
    conn.execute(
        "INSERT INTO days (date, day_type, kcal_target, protein_target) VALUES (?, 'rest', ?, ?)",
        (date, db.DEFAULT_REST_KCAL, db.DEFAULT_REST_PROTEIN),
    )


def _row(conn: sqlite3.Connection, table: str, key_col: str, key_val: Any) -> dict[str, Any]:
    row = conn.execute(f"SELECT * FROM {table} WHERE {key_col} = ?", (key_val,)).fetchone()
    return dict(row) if row else {}


def log_meal(
    description: str,
    kcal: int | None = None,
    protein_g: float | None = None,
    carbs_g: float | None = None,
    fat_g: float | None = None,
    date: str | None = None,
    time: str | None = None,
    source: str = "manual",
    confidence: str | None = None,
    db_path: Path | str | None = None,
) -> dict[str, Any]:
    date = date or today()
    if None not in (kcal, protein_g, carbs_g, fat_g):
        computed = 4 * protein_g + 4 * carbs_g + 9 * fat_g
        if computed and abs(kcal - computed) / computed > 0.15:
            raise ValueError(
                f"kcal ({kcal}) is not within 15% of the macro-derived value "
                f"({computed:.0f} kcal from {protein_g}g protein, {carbs_g}g carbs, "
                f"{fat_g}g fat)"
            )

    conn = db.get_connection(db_path)
    try:
        _ensure_day(conn, date)
        cur = conn.execute(
            "INSERT INTO meals (date, time, description, source, kcal, protein_g, carbs_g, "
            "fat_g, confidence) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (date, time, description, source, kcal, protein_g, carbs_g, fat_g, confidence),
        )
        conn.commit()
        return _row(conn, "meals", "id", cur.lastrowid)
    finally:
        conn.close()


def log_day_targets(
    date: str,
    day_type: str,
    kcal_target: int | None = None,
    protein_target: int | None = None,
    db_path: Path | str | None = None,
) -> dict[str, Any]:
    if day_type not in ("rest", "training"):
        raise ValueError(f"day_type must be 'rest' or 'training', got {day_type!r}")
    if kcal_target is None:
        kcal_target = db.DEFAULT_TRAINING_KCAL if day_type == "training" else db.DEFAULT_REST_KCAL
    if protein_target is None:
        protein_target = (
            db.DEFAULT_TRAINING_PROTEIN if day_type == "training" else db.DEFAULT_REST_PROTEIN
        )

    conn = db.get_connection(db_path)
    try:
        existing = conn.execute("SELECT notes FROM days WHERE date = ?", (date,)).fetchone()
        notes = existing["notes"] if existing else None
        conn.execute(
            """
            INSERT INTO days (date, day_type, kcal_target, protein_target, notes)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(date) DO UPDATE SET
                day_type = excluded.day_type,
                kcal_target = excluded.kcal_target,
                protein_target = excluded.protein_target
            """,
            (date, day_type, kcal_target, protein_target, notes),
        )
        conn.commit()
        return _row(conn, "days", "date", date)
    finally:
        conn.close()


def log_session(
    date: str | None = None,
    split: str | None = None,
    duration_min: int | None = None,
    session_rpe: float | None = None,
    notes: str | None = None,
    db_path: Path | str | None = None,
) -> dict[str, Any]:
    date = date or today()
    conn = db.get_connection(db_path)
    try:
        _ensure_day(conn, date)
        cur = conn.execute(
            "INSERT INTO sessions (date, split, duration_min, session_rpe, notes) "
            "VALUES (?, ?, ?, ?, ?)",
            (date, split, duration_min, session_rpe, notes),
        )
        conn.commit()
        return _row(conn, "sessions", "id", cur.lastrowid)
    finally:
        conn.close()


def log_sets(
    session_id: int,
    sets: list[dict[str, Any]],
    db_path: Path | str | None = None,
) -> dict[str, Any]:
    conn = db.get_connection(db_path)
    try:
        if not conn.execute("SELECT 1 FROM sessions WHERE id = ?", (session_id,)).fetchone():
            raise ValueError(f"no session with id {session_id}")

        today_str = today()
        active_constraints = {
            row["tag"]: row["description"]
            for row in conn.execute(
                "SELECT tag, description FROM constraints WHERE active_from <= ? "
                "AND (active_to IS NULL OR active_to >= ?)",
                (today_str, today_str),
            )
        }

        stored = []
        warnings: list[str] = []
        next_set_no: dict[str, int] = {}
        for item in sets:
            exercise = item["exercise"]
            conn.execute(
                "INSERT INTO exercises (name) VALUES (?) ON CONFLICT(name) DO NOTHING",
                (exercise,),
            )

            if exercise not in next_set_no:
                row = conn.execute(
                    "SELECT COALESCE(MAX(set_no), 0) AS m FROM sets "
                    "WHERE session_id = ? AND exercise = ?",
                    (session_id, exercise),
                ).fetchone()
                next_set_no[exercise] = row["m"]
            next_set_no[exercise] += 1
            set_no = next_set_no[exercise]

            flags = item.get("flags")
            if isinstance(flags, list):
                flags = ",".join(flags)

            cur = conn.execute(
                "INSERT INTO sets (session_id, exercise, set_no, weight_kg, reps, rir, flags) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    session_id,
                    exercise,
                    set_no,
                    item.get("weight_kg"),
                    item.get("reps"),
                    item.get("rir"),
                    flags,
                ),
            )
            stored.append(_row(conn, "sets", "id", cur.lastrowid))

            constraint_tags = conn.execute(
                "SELECT constraint_tags FROM exercises WHERE name = ?", (exercise,)
            ).fetchone()["constraint_tags"]
            if constraint_tags:
                for tag in constraint_tags.split(","):
                    tag = tag.strip()
                    if tag in active_constraints:
                        warnings.append(f"{exercise}: {tag} — {active_constraints[tag]}")

        conn.commit()
        result: dict[str, Any] = {"sets": stored}
        if warnings:
            result["warnings"] = sorted(set(warnings))
        return result
    finally:
        conn.close()


def append_session_note(
    content: str,
    date: str | None = None,
    session_id: int | None = None,
    db_path: Path | str | None = None,
) -> dict[str, Any]:
    conn = db.get_connection(db_path)
    try:
        if session_id is not None and date is None:
            row = conn.execute("SELECT date FROM sessions WHERE id = ?", (session_id,)).fetchone()
            if not row:
                raise ValueError(f"no session with id {session_id}")
            date = row["date"]
        date = date or today()
        cur = conn.execute(
            "INSERT INTO raw_notes (session_id, date, content) VALUES (?, ?, ?)",
            (session_id, date, content),
        )
        conn.commit()
        return _row(conn, "raw_notes", "id", cur.lastrowid)
    finally:
        conn.close()


def upsert_food(
    name: str,
    brand: str | None = None,
    per_100g: dict[str, float] | None = None,
    serving_desc: str | None = None,
    serving_g: float | None = None,
    barcode: str | None = None,
    tags: str | None = None,
    db_path: Path | str | None = None,
) -> dict[str, Any]:
    per_100g = per_100g or {}
    conn = db.get_connection(db_path)
    try:
        if brand is None:
            existing = conn.execute(
                "SELECT id FROM foods WHERE name = ? AND brand IS NULL", (name,)
            ).fetchone()
        else:
            existing = conn.execute(
                "SELECT id FROM foods WHERE name = ? AND brand = ?", (name, brand)
            ).fetchone()

        values = (
            per_100g.get("kcal"),
            per_100g.get("protein"),
            per_100g.get("carbs"),
            per_100g.get("fat"),
            serving_desc,
            serving_g,
            barcode,
            tags,
        )
        if existing:
            food_id = existing["id"]
            conn.execute(
                "UPDATE foods SET per_100g_kcal=?, per_100g_protein=?, per_100g_carbs=?, "
                "per_100g_fat=?, serving_desc=?, serving_g=?, barcode=?, tags=? WHERE id=?",
                (*values, food_id),
            )
        else:
            cur = conn.execute(
                "INSERT INTO foods (name, brand, per_100g_kcal, per_100g_protein, "
                "per_100g_carbs, per_100g_fat, serving_desc, serving_g, barcode, tags) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (name, brand, *values),
            )
            food_id = cur.lastrowid
        conn.commit()
        return _row(conn, "foods", "id", food_id)
    finally:
        conn.close()


def log_insight(
    kind: str,
    content: str,
    date: str | None = None,
    db_path: Path | str | None = None,
) -> dict[str, Any]:
    date = date or today()
    conn = db.get_connection(db_path)
    try:
        cur = conn.execute(
            "INSERT INTO insights (date, kind, content) VALUES (?, ?, ?)", (date, kind, content)
        )
        conn.commit()
        return _row(conn, "insights", "id", cur.lastrowid)
    finally:
        conn.close()


def log_bodyweight(
    weight_kg: float,
    date: str | None = None,
    db_path: Path | str | None = None,
) -> dict[str, Any]:
    date = date or today()
    conn = db.get_connection(db_path)
    try:
        _ensure_day(conn, date)
        conn.execute(
            "INSERT INTO bodyweight (date, weight_kg) VALUES (?, ?) "
            "ON CONFLICT(date) DO UPDATE SET weight_kg = excluded.weight_kg",
            (date, weight_kg),
        )
        conn.commit()
        return _row(conn, "bodyweight", "date", date)
    finally:
        conn.close()
