"""Read-side business logic for ptrainer — computed aggregates, never raw table dumps.

Every function opens its own connection and returns plain dicts/lists ready to
be echoed by the CLI or MCP layer. Dates are ISO `YYYY-MM-DD`.
"""

from __future__ import annotations

from datetime import date as date_cls
from datetime import timedelta
from pathlib import Path
from typing import Any

from ptrainer import db
from ptrainer.tools.logging import today

_TREND_EPSILON = 0.3  # kg or kg-e1RM noise band below which we call a trend "stable"


def _epley_e1rm(weight_kg: float, reps: int) -> float:
    return round(weight_kg * (1 + reps / 30), 1)


def get_day(date: str | None = None, db_path: Path | str | None = None) -> dict[str, Any]:
    date = date or today()
    conn = db.get_connection(db_path)
    try:
        day = conn.execute("SELECT * FROM days WHERE date = ?", (date,)).fetchone()
        meals = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM meals WHERE date = ? ORDER BY id", (date,)
            ).fetchall()
        ]
        sessions = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM sessions WHERE date = ? ORDER BY id", (date,)
            ).fetchall()
        ]
        for s in sessions:
            s["set_count"] = conn.execute(
                "SELECT COUNT(*) FROM sets WHERE session_id = ?", (s["id"],)
            ).fetchone()[0]
        bw = conn.execute("SELECT weight_kg FROM bodyweight WHERE date = ?", (date,)).fetchone()

        totals = {
            "kcal": sum(m["kcal"] or 0 for m in meals),
            "protein_g": round(sum(m["protein_g"] or 0 for m in meals), 1),
            "carbs_g": round(sum(m["carbs_g"] or 0 for m in meals), 1),
            "fat_g": round(sum(m["fat_g"] or 0 for m in meals), 1),
        }

        remaining = None
        if day and day["kcal_target"] is not None:
            remaining = {
                "kcal": day["kcal_target"] - totals["kcal"],
                "protein_g": round((day["protein_target"] or 0) - totals["protein_g"], 1),
            }

        return {
            "date": date,
            "day_type": day["day_type"] if day else None,
            "kcal_target": day["kcal_target"] if day else None,
            "protein_target": day["protein_target"] if day else None,
            "notes": day["notes"] if day else None,
            "bodyweight_kg": bw["weight_kg"] if bw else None,
            "meals": meals,
            "totals": totals,
            "remaining": remaining,
            "sessions": sessions,
        }
    finally:
        conn.close()


def get_summary(days: int = 7, db_path: Path | str | None = None) -> dict[str, Any]:
    end = date_cls.fromisoformat(today())
    start = end - timedelta(days=days - 1)
    conn = db.get_connection(db_path)
    try:
        per_day = []
        on_target_flags = []
        kcals, proteins = [], []
        training_days = 0
        cursor_date = start
        while cursor_date <= end:
            d = cursor_date.isoformat()
            day = conn.execute("SELECT * FROM days WHERE date = ?", (d,)).fetchone()
            totals = conn.execute(
                "SELECT COALESCE(SUM(kcal), 0) AS kcal, COALESCE(SUM(protein_g), 0) AS protein_g "
                "FROM meals WHERE date = ?",
                (d,),
            ).fetchone()

            has_data = day is not None
            entry = {
                "date": d,
                "day_type": day["day_type"] if day else None,
                "kcal": totals["kcal"],
                "protein_g": round(totals["protein_g"], 1),
                "kcal_target": day["kcal_target"] if day else None,
                "protein_target": day["protein_target"] if day else None,
            }
            per_day.append(entry)

            if has_data and day["day_type"] == "training":
                training_days += 1

            if has_data and totals["kcal"] > 0:
                kcals.append(totals["kcal"])
                proteins.append(totals["protein_g"])
                if day["kcal_target"] is not None:
                    kcal_gap = abs(totals["kcal"] - day["kcal_target"])
                    within_kcal = kcal_gap / day["kcal_target"] <= 0.1
                    meets_protein = totals["protein_g"] >= (day["protein_target"] or 0)
                    on_target_flags.append(within_kcal and meets_protein)

            cursor_date += timedelta(days=1)

        averages = {
            "kcal": round(sum(kcals) / len(kcals), 0) if kcals else None,
            "protein_g": round(sum(proteins) / len(proteins), 1) if proteins else None,
        }
        adherence_pct = (
            round(100 * sum(on_target_flags) / len(on_target_flags), 1)
            if on_target_flags
            else None
        )

        return {
            "start": start.isoformat(),
            "end": end.isoformat(),
            "days": per_day,
            "averages": averages,
            "adherence_pct": adherence_pct,
            "training_day_count": training_days,
        }
    finally:
        conn.close()


def get_recent_sessions(
    split: str | None = None, limit: int = 3, db_path: Path | str | None = None
) -> list[dict[str, Any]]:
    conn = db.get_connection(db_path)
    try:
        query = "SELECT * FROM sessions"
        params: list[Any] = []
        if split:
            query += " WHERE split = ?"
            params.append(split)
        query += " ORDER BY date DESC, id DESC LIMIT ?"
        params.append(limit)

        sessions = []
        for row in conn.execute(query, params).fetchall():
            session = dict(row)
            sets = conn.execute(
                "SELECT exercise, set_no, weight_kg, reps, rir, flags FROM sets "
                "WHERE session_id = ? ORDER BY exercise, set_no",
                (session["id"],),
            ).fetchall()
            by_exercise: dict[str, list[dict[str, Any]]] = {}
            for s in sets:
                by_exercise.setdefault(s["exercise"], []).append(dict(s))
            session["exercises"] = by_exercise
            sessions.append(session)
        return sessions
    finally:
        conn.close()


def get_exercise_history(
    exercise: str, limit: int = 10, db_path: Path | str | None = None
) -> dict[str, Any]:
    conn = db.get_connection(db_path)
    try:
        session_dates = conn.execute(
            """
            SELECT DISTINCT s.date, se.session_id FROM sessions s
            JOIN sets se ON se.session_id = s.id
            WHERE se.exercise = ?
            ORDER BY s.date DESC
            LIMIT ?
            """,
            (exercise, limit),
        ).fetchall()

        history = []
        for row in session_dates:
            sets = conn.execute(
                "SELECT weight_kg, reps FROM sets WHERE session_id = ? AND exercise = ? "
                "AND weight_kg IS NOT NULL AND reps IS NOT NULL",
                (row["session_id"], exercise),
            ).fetchall()
            if not sets:
                continue
            top = max(sets, key=lambda s: _epley_e1rm(s["weight_kg"], s["reps"]))
            volume = sum(s["weight_kg"] * s["reps"] for s in sets)
            history.append(
                {
                    "date": row["date"],
                    "top_set": {
                        "weight_kg": top["weight_kg"],
                        "reps": top["reps"],
                        "e1rm": _epley_e1rm(top["weight_kg"], top["reps"]),
                    },
                    "volume_kg": volume,
                }
            )

        history.sort(key=lambda h: h["date"])
        trend = "no_data"
        if len(history) >= 2:
            delta = history[-1]["top_set"]["e1rm"] - history[0]["top_set"]["e1rm"]
            if delta > _TREND_EPSILON:
                trend = "increasing"
            elif delta < -_TREND_EPSILON:
                trend = "decreasing"
            else:
                trend = "flat"
        elif len(history) == 1:
            trend = "insufficient_data"

        return {"exercise": exercise, "sessions": history, "trend": trend}
    finally:
        conn.close()


def get_volume_by_muscle(days: int = 28, db_path: Path | str | None = None) -> dict[str, Any]:
    end = date_cls.fromisoformat(today())
    start = end - timedelta(days=days - 1)
    conn = db.get_connection(db_path)
    try:
        rows = conn.execute(
            """
            SELECT ex.muscle_groups, COUNT(*) AS n_sets
            FROM sets se
            JOIN sessions s ON s.id = se.session_id
            JOIN exercises ex ON ex.name = se.exercise
            WHERE s.date BETWEEN ? AND ? AND ex.muscle_groups IS NOT NULL
            GROUP BY ex.muscle_groups
            """,
            (start.isoformat(), end.isoformat()),
        ).fetchall()

        totals: dict[str, int] = {}
        for row in rows:
            for muscle in row["muscle_groups"].split(","):
                muscle = muscle.strip()
                if muscle:
                    totals[muscle] = totals.get(muscle, 0) + row["n_sets"]

        weeks = days / 7
        return {
            "period_days": days,
            "muscle_groups": {
                muscle: {"total_sets": n, "sets_per_week": round(n / weeks, 1)}
                for muscle, n in sorted(totals.items())
            },
        }
    finally:
        conn.close()


def get_constraints(db_path: Path | str | None = None) -> list[dict[str, Any]]:
    today_str = today()
    conn = db.get_connection(db_path)
    try:
        rows = conn.execute(
            "SELECT tag, description, active_from, active_to FROM constraints "
            "WHERE active_from <= ? AND (active_to IS NULL OR active_to >= ?) ORDER BY tag",
            (today_str, today_str),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def search_foods(query: str, db_path: Path | str | None = None) -> list[dict[str, Any]]:
    conn = db.get_connection(db_path)
    try:
        rows = conn.execute(
            "SELECT * FROM foods WHERE name LIKE ? ORDER BY name", (f"%{query}%",)
        ).fetchall()
        results = []
        for row in rows:
            food = dict(row)
            per_serving = None
            if food["serving_g"] is not None:
                factor = food["serving_g"] / 100.0
                per_serving = {
                    "kcal": round((food["per_100g_kcal"] or 0) * factor, 1),
                    "protein_g": round((food["per_100g_protein"] or 0) * factor, 1),
                    "carbs_g": round((food["per_100g_carbs"] or 0) * factor, 1),
                    "fat_g": round((food["per_100g_fat"] or 0) * factor, 1),
                }
            results.append(
                {
                    "name": food["name"],
                    "brand": food["brand"],
                    "serving_desc": food["serving_desc"],
                    "serving_g": food["serving_g"],
                    "per_100g": {
                        "kcal": food["per_100g_kcal"],
                        "protein_g": food["per_100g_protein"],
                        "carbs_g": food["per_100g_carbs"],
                        "fat_g": food["per_100g_fat"],
                    },
                    "per_serving": per_serving,
                    "tags": food["tags"],
                }
            )
        return results
    finally:
        conn.close()


def search_notes(
    query: str, limit: int = 5, db_path: Path | str | None = None
) -> list[dict[str, Any]]:
    conn = db.get_connection(db_path)
    try:
        rows = conn.execute(
            """
            SELECT rn.date, rn.session_id, rn.content FROM raw_notes_fts
            JOIN raw_notes rn ON rn.id = raw_notes_fts.rowid
            WHERE raw_notes_fts MATCH ?
            ORDER BY rank
            LIMIT ?
            """,
            (query, limit),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def get_insights(
    kind: str | None = None, limit: int = 5, db_path: Path | str | None = None
) -> list[dict[str, Any]]:
    conn = db.get_connection(db_path)
    try:
        query = "SELECT * FROM insights"
        params: list[Any] = []
        if kind:
            query += " WHERE kind = ?"
            params.append(kind)
        query += " ORDER BY date DESC, id DESC LIMIT ?"
        params.append(limit)
        return [dict(r) for r in conn.execute(query, params).fetchall()]
    finally:
        conn.close()


def get_bodyweight_history(
    days: int = 28, db_path: Path | str | None = None
) -> dict[str, Any]:
    end = date_cls.fromisoformat(today())
    start = end - timedelta(days=days - 1)
    conn = db.get_connection(db_path)
    try:
        rows = [
            dict(r)
            for r in conn.execute(
                "SELECT date, weight_kg FROM bodyweight WHERE date BETWEEN ? AND ? "
                "ORDER BY date",
                (start.isoformat(), end.isoformat()),
            ).fetchall()
        ]
        trend = "no_data"
        change_kg = None
        if len(rows) >= 2:
            change_kg = round(rows[-1]["weight_kg"] - rows[0]["weight_kg"], 1)
            if change_kg > _TREND_EPSILON:
                trend = "increasing"
            elif change_kg < -_TREND_EPSILON:
                trend = "decreasing"
            else:
                trend = "stable"
        elif len(rows) == 1:
            trend = "insufficient_data"

        return {"readings": rows, "trend": trend, "change_kg": change_kg}
    finally:
        conn.close()
