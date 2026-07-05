"""Regenerate the two source JSON shapes from ptrainer.db into data/export/.

This is a nightly personal-backup utility, not a lossless inverse of
migrate_source.py: several source fields (deficit_day, date_note, injuries,
supplements) were folded into free-text `raw_notes` during migration because
the fixed schema has no dedicated columns for them, and re-parsing that text
back into structured fields would be fragile. Those fields are exported with
placeholder/default values instead — anything logged going forward through
the CLI/MCP tools lives in the structured tables and exports cleanly
(nutrition, exercise/sets, bodyweight, summary/notes). Drive upload is not
implemented here; the output folder is synced separately.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import date as date_cls
from pathlib import Path
from typing import Any

from ptrainer import db

EXPORT_DIR = Path(__file__).resolve().parent.parent / "data" / "export"


def _vs_target(kcal: float, kcal_target: int | None) -> str | None:
    if not kcal_target:
        return None
    diff_pct = (kcal - kcal_target) / kcal_target
    if abs(diff_pct) <= 0.05:
        return "on_target"
    return "over_target" if diff_pct > 0 else "under_target"


def _reconstruct_lifts(conn: sqlite3.Connection, session_id: int) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT exercise, weight_kg, reps, flags FROM sets WHERE session_id = ? "
        "ORDER BY exercise, set_no",
        (session_id,),
    ).fetchall()
    by_exercise: dict[str, list[sqlite3.Row]] = {}
    for row in rows:
        by_exercise.setdefault(row["exercise"], []).append(row)

    lifts = []
    for exercise, sets in by_exercise.items():
        is_warmup = [bool(s["flags"]) and "warmup" in s["flags"] for s in sets]
        warmup = [s for s, w in zip(sets, is_warmup, strict=True) if w]
        working = [s for s, w in zip(sets, is_warmup, strict=True) if not w]

        def fmt(group: list[sqlite3.Row]) -> str:
            return ",".join(
                f"{s['reps']}x{s['weight_kg']:g}kg" if s["weight_kg"] else f"{s['reps']}"
                for s in group
            )

        if warmup and working:
            detail = f"WU {fmt(warmup)} / {fmt(working)}"
        elif warmup:
            detail = f"WU {fmt(warmup)}"
        else:
            detail = fmt(working)
        lifts.append({"exercise": exercise, "detail": detail})
    return lifts


def export_training_nutrition(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    records = []
    for day in conn.execute("SELECT * FROM days ORDER BY date").fetchall():
        date = day["date"]
        totals = conn.execute(
            "SELECT COALESCE(SUM(kcal),0) AS kcal, COALESCE(SUM(protein_g),0) AS protein_g, "
            "COALESCE(SUM(carbs_g),0) AS carbs_g, COALESCE(SUM(fat_g),0) AS fat_g, "
            "MAX(confidence) AS confidence FROM meals WHERE date = ?",
            (date,),
        ).fetchone()
        has_meals = totals["kcal"] > 0

        session = conn.execute(
            "SELECT * FROM sessions WHERE date = ? ORDER BY id LIMIT 1", (date,)
        ).fetchone()
        bw = conn.execute("SELECT weight_kg FROM bodyweight WHERE date = ?", (date,)).fetchone()

        nutrition = None
        if has_meals:
            nutrition = {
                "calories": totals["kcal"],
                "protein_g": totals["protein_g"],
                "carbs_g": totals["carbs_g"] or None,
                "fat_g": totals["fat_g"] or None,
                "target_calories": [day["kcal_target"], day["kcal_target"]]
                if day["kcal_target"]
                else None,
                "target_protein_g": [day["protein_target"], day["protein_target"]]
                if day["protein_target"]
                else None,
                "vs_target": _vs_target(totals["kcal"], day["kcal_target"]),
            }

        exercise = None
        if session:
            exercise = {
                "warm_up": None,
                "lifts": _reconstruct_lifts(conn, session["id"]),
                "cool_down": None,
            }

        records.append(
            {
                "date": date,
                "day_of_week": date_cls.fromisoformat(date).strftime("%A"),
                "deficit_day": None,
                "training_day": {"training": True, "rest": False}.get(day["day_type"]),
                "session_type": session["split"] if session else day["day_type"],
                "date_confidence": totals["confidence"],
                "date_note": None,
                "nutrition": nutrition,
                "exercise": exercise,
                "bodyweight_kg": bw["weight_kg"] if bw else None,
                "summary": day["notes"],
                "injuries": {
                    "left_bicep": {"flagged": False, "status": None},
                    "shoulder_overhead": {"flagged": False, "status": None},
                },
                "supplements": {"creatine_g": None, "other": []},
            }
        )
    return records


def _parse_food_tags(tags: str | None) -> tuple[str, str | None]:
    source = "est"
    notes_parts = []
    for part in (tags or "").split(" | "):
        part = part.strip()
        if part.startswith("source:"):
            source = part.removeprefix("source:")
        elif part.startswith("as_logged:"):
            continue
        elif part:
            notes_parts.append(part)
    return source, ("; ".join(notes_parts) or None)


def export_food_reference(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    records = []
    for food in conn.execute("SELECT * FROM foods ORDER BY name").fetchall():
        serving_g = food["serving_g"] or 100.0
        factor = serving_g / 100.0
        calories = round((food["per_100g_kcal"] or 0) * factor, 1)
        protein_g = round((food["per_100g_protein"] or 0) * factor, 1)
        carbs_g = round((food["per_100g_carbs"] or 0) * factor, 1)
        fat_g = round((food["per_100g_fat"] or 0) * factor, 1)
        source, notes = _parse_food_tags(food["tags"])
        serving_desc = food["serving_desc"] or "100g"

        summary = (
            f"{food['name']}, {serving_desc}: {calories} kcal, {protein_g}g protein, "
            f"{carbs_g}g carbs, {fat_g}g fat."
        )
        if notes:
            summary += f" {notes}"

        records.append(
            {
                "name": food["name"],
                "serving": serving_desc,
                "calories": calories,
                "protein_g": protein_g,
                "carbs_g": carbs_g,
                "fat_g": fat_g,
                "source": source,
                "notes": notes,
                "summary": summary,
            }
        )
    return records


def run_export(
    db_path: Path | str | None = None, output_dir: Path | None = None
) -> dict[str, Any]:
    output_dir = output_dir or EXPORT_DIR
    output_dir.mkdir(parents=True, exist_ok=True)
    conn = db.get_connection(db_path)
    try:
        training_records = export_training_nutrition(conn)
        food_records = export_food_reference(conn)
    finally:
        conn.close()

    training_doc = {
        "collection_meta": {
            "name": "personal_training_nutrition_log",
            "record_count": len(training_records),
        },
        "records": training_records,
    }
    food_doc = {
        "collection_meta": {
            "name": "personal_food_nutrition_reference_db",
            "record_count": len(food_records),
        },
        "records": food_records,
    }

    (output_dir / "training-nutrition-records.json").write_text(json.dumps(training_doc, indent=2))
    (output_dir / "food-reference-records.json").write_text(json.dumps(food_doc, indent=2))

    return {
        "training_records": len(training_records),
        "food_records": len(food_records),
        "output_dir": str(output_dir),
    }


def main() -> None:
    summary = run_export()
    print("=== ptrainer export summary ===")
    print(f"training-nutrition records: {summary['training_records']}")
    print(f"food-reference records:     {summary['food_records']}")
    print(f"written to:                 {summary['output_dir']}")


if __name__ == "__main__":
    main()
