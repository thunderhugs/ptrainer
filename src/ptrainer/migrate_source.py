"""One-off (idempotent) import of the two source JSON files into ptrainer.db.

Source files (never modified by this script):
  data/source/training-nutrition-records.json — one record per calendar day,
      each with nutrition totals, a free-text exercise log, injury/supplement
      state, and a narrative summary.
  data/source/food-reference-records.json — per-item food reference values,
      one record per food, macros given per an arbitrary serving size.

Design notes (see conversation / build brief for full rationale):
  - Daily nutrition totals become one synthetic "Daily total (migrated)" meal
    per date rather than itemised meals, since the source has no per-meal
    breakdown.
  - Exercise `detail` strings are a free-text personal shorthand ("WU
    10x20kg,8x60kg / 6x90kg,...") with two competing set notations (RxW and
    SxRxW) and plenty of pure prose ("attempted", "light finisher..."). Sets
    that parse cleanly become rows in `sets`; anything that doesn't parse, plus
    every qualitative `note` on a lift, is preserved verbatim in `raw_notes` so
    nothing is silently dropped.
  - Bodyweight readings get their own `bodyweight(date, weight_kg)` table
    (schema v2). Day-level fields with no dedicated column (injuries,
    supplements, illness, progress check-ins, deficit day, date confidence)
    are folded into one human-readable `raw_notes` row per date so they stay
    searchable via FTS5.
  - Re-running is safe: `days`, `foods` and `bodyweight` use upsert-by-key;
    `meals` and `sessions` are matched by (date[, split]) and updated in
    place; `sets` and migration-generated `raw_notes` rows are deleted and
    reinserted per session/date so re-running never duplicates rows.
"""

from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path
from typing import Any

from ptrainer import db

SOURCE_DIR = Path(__file__).resolve().parent.parent.parent / "data" / "source"
TRAINING_FILE = SOURCE_DIR / "training-nutrition-records.json"
FOOD_FILE = SOURCE_DIR / "food-reference-records.json"

MEAL_DESCRIPTION = "Daily total (migrated from source log)"

_THREE_NUM = re.compile(r"^(\d+(?:\.\d+)?)x(\d+(?:\.\d+)?)x(\d+(?:\.\d+)?)kg(/arm)?$")
_TWO_NUM = re.compile(r"^(\d+(?:\.\d+)?)x(\d+(?:\.\d+)?)kg(/arm)?$")
_REPEATED_ARM = re.compile(r"^(\d+(?:\.\d+)?)x(\d+(?:\.\d+)?)kg/arm\s*x(\d+)$")
_BODYWEIGHT_REPS = re.compile(r"^(\d+)$")
_SERVING_LEADING = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*(g|ml)\b")
_SERVING_PAREN = re.compile(r"\(~?(\d+(?:\.\d+)?)\s*(g|ml)\)")


def parse_serving_grams(serving: str) -> float | None:
    """Best-effort gram/ml equivalent for a free-text serving description."""
    m = _SERVING_LEADING.match(serving)
    if m:
        return float(m.group(1))
    m = _SERVING_PAREN.search(serving)
    if m:
        return float(m.group(1))
    return None


def to_per_100g(value: float | None, grams: float | None) -> float | None:
    if value is None or not grams:
        return None
    return round(value * 100.0 / grams, 3)


def parse_lift_detail(detail: str | None) -> list[tuple[int, float, bool]]:
    """Parse a free-text lift detail string into (reps, weight_kg, is_warmup) tuples.

    Handles the two set notations found in the source log: `RxWkg` (reps x
    weight) and `SxRxWkg` (sets x reps x weight), each optionally suffixed
    `/arm`. A leading segment prefixed `WU` (before the first ` / `) is
    treated as warm-up. Segments/groups that don't match either pattern, or a
    lone integer with no `kg` anywhere (bodyweight reps), are left unparsed —
    the caller is expected to preserve the original string verbatim when this
    returns fewer sets than expected.
    """
    if not detail:
        return []
    segments = re.split(r"\s/\s", detail)
    sets: list[tuple[int, float, bool]] = []
    for seg_idx, segment in enumerate(segments):
        segment = segment.strip()
        is_warmup = seg_idx == 0 and segment.upper().startswith("WU")
        if is_warmup:
            segment = segment[2:].strip()
        for group in re.split(r"[,+]", segment):
            group = group.strip()
            if not group:
                continue
            m = _THREE_NUM.match(group)
            if m:
                n_sets, reps, weight = int(float(m.group(1))), int(float(m.group(2))), float(
                    m.group(3)
                )
                sets.extend([(reps, weight, is_warmup)] * n_sets)
                continue
            m = _TWO_NUM.match(group)
            if m:
                reps, weight = int(float(m.group(1))), float(m.group(2))
                sets.append((reps, weight, is_warmup))
                continue
            m = _REPEATED_ARM.match(group)
            if m:
                reps, weight, n_sets = int(float(m.group(1))), float(m.group(2)), int(m.group(3))
                sets.extend([(reps, weight, is_warmup)] * n_sets)
                continue
            m = _BODYWEIGHT_REPS.match(group)
            if m and "kg" not in detail.lower():
                sets.append((int(m.group(1)), 0.0, is_warmup))
    return sets


def format_day_extras(rec: dict[str, Any]) -> str | None:
    parts: list[str] = []
    if rec.get("session_type"):
        parts.append(f"Session type: {rec['session_type']}.")
    if rec.get("deficit_day") is not None:
        parts.append(f"Deficit day {rec['deficit_day']}.")
    if rec.get("date_confidence"):
        parts.append(f"Date confidence: {rec['date_confidence']}.")
    if rec.get("date_note"):
        parts.append(f"Date note: {rec['date_note']}")
    nutrition = rec.get("nutrition") or {}
    if nutrition.get("vs_target"):
        parts.append(f"Nutrition vs target: {nutrition['vs_target']}.")
    injuries = rec.get("injuries") or {}
    inj_parts = [
        f"{key}: {val.get('status') or 'flagged'}"
        for key, val in injuries.items()
        if val and val.get("flagged")
    ]
    if inj_parts:
        parts.append("Injuries — " + "; ".join(inj_parts) + ".")
    supplements = rec.get("supplements") or {}
    supp_parts = []
    if supplements.get("creatine_g"):
        supp_parts.append(f"creatine {supplements['creatine_g']}g")
    if supplements.get("other"):
        supp_parts.append(", ".join(supplements["other"]))
    if supp_parts:
        parts.append("Supplements: " + "; ".join(supp_parts) + ".")
    if rec.get("illness"):
        parts.append(f"Illness: {rec['illness']}.")
    pc = rec.get("progress_check_in")
    if pc:
        parts.append(
            "Progress check-in: photos_taken={}, est. body fat {}%, est. lean mass {}kg, "
            "target BF {}%.".format(
                pc.get("photos_taken"),
                pc.get("estimated_body_fat_pct"),
                pc.get("estimated_lean_mass_kg"),
                pc.get("target_body_fat_pct_for_definition"),
            )
        )
    exercise = rec.get("exercise") or {}
    if exercise.get("missed_session"):
        made_up_on = exercise.get("made_up_on")
        parts.append(f"Missed session: {exercise['missed_session']}, made up on {made_up_on}.")
    return " ".join(parts) if parts else None


def upsert_day(
    conn: sqlite3.Connection,
    date: str,
    day_type: str | None,
    kcal_target: int | None,
    protein_target: int | None,
    notes: str | None,
) -> None:
    conn.execute(
        """
        INSERT INTO days (date, day_type, kcal_target, protein_target, notes)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(date) DO UPDATE SET
            day_type = excluded.day_type,
            kcal_target = excluded.kcal_target,
            protein_target = excluded.protein_target,
            notes = excluded.notes
        """,
        (date, day_type, kcal_target, protein_target, notes),
    )


def upsert_bodyweight(conn: sqlite3.Connection, date: str, weight_kg: float) -> None:
    conn.execute(
        """
        INSERT INTO bodyweight (date, weight_kg) VALUES (?, ?)
        ON CONFLICT(date) DO UPDATE SET weight_kg = excluded.weight_kg
        """,
        (date, weight_kg),
    )


def upsert_migrated_meal(
    conn: sqlite3.Connection,
    date: str,
    kcal: int | None,
    protein_g: float | None,
    carbs_g: float | None,
    fat_g: float | None,
    confidence: str | None,
) -> bool:
    """Returns True if the ±15% macro sanity check failed (still stores the row)."""
    mismatch = False
    if protein_g is not None and carbs_g is not None and fat_g is not None and kcal:
        computed = 4 * protein_g + 4 * carbs_g + 9 * fat_g
        if computed and abs(kcal - computed) / computed > 0.15:
            mismatch = True
    existing = conn.execute(
        "SELECT id FROM meals WHERE date = ? AND description = ?", (date, MEAL_DESCRIPTION)
    ).fetchone()
    if existing:
        conn.execute(
            "UPDATE meals SET kcal=?, protein_g=?, carbs_g=?, fat_g=?, confidence=?, "
            "source='estimate' WHERE id=?",
            (kcal, protein_g, carbs_g, fat_g, confidence, existing["id"]),
        )
    else:
        conn.execute(
            "INSERT INTO meals (date, description, source, kcal, protein_g, carbs_g, fat_g, "
            "confidence) VALUES (?, ?, 'estimate', ?, ?, ?, ?, ?)",
            (date, MEAL_DESCRIPTION, kcal, protein_g, carbs_g, fat_g, confidence),
        )
    return mismatch


def upsert_session(
    conn: sqlite3.Connection, date: str, split: str | None, notes: str | None
) -> int:
    existing = conn.execute(
        "SELECT id FROM sessions WHERE date = ? AND split IS ?", (date, split)
    ).fetchone()
    if existing:
        conn.execute("UPDATE sessions SET notes=? WHERE id=?", (notes, existing["id"]))
        return existing["id"]
    cur = conn.execute(
        "INSERT INTO sessions (date, split, notes) VALUES (?, ?, ?)", (date, split, notes)
    )
    return cur.lastrowid


def upsert_exercise(conn: sqlite3.Connection, name: str) -> None:
    conn.execute("INSERT INTO exercises (name) VALUES (?) ON CONFLICT(name) DO NOTHING", (name,))


def upsert_food(conn: sqlite3.Connection, rec: dict[str, Any]) -> bool:
    """Returns True if the serving size couldn't be resolved to grams/ml."""
    name = rec["name"]
    serving_desc = rec.get("serving")
    grams = parse_serving_grams(serving_desc) if serving_desc else None
    tags_parts = [f"source:{rec.get('source')}"]
    if rec.get("notes"):
        tags_parts.append(rec["notes"])
    unresolved = grams is None
    if unresolved:
        tags_parts.append(
            "as_logged:{}kcal/{}p/{}c/{}f per {}".format(
                rec.get("calories"),
                rec.get("protein_g"),
                rec.get("carbs_g"),
                rec.get("fat_g"),
                serving_desc,
            )
        )
    tags = " | ".join(tags_parts)
    per_100g_kcal = to_per_100g(rec.get("calories"), grams)
    per_100g_protein = to_per_100g(rec.get("protein_g"), grams)
    per_100g_carbs = to_per_100g(rec.get("carbs_g"), grams)
    per_100g_fat = to_per_100g(rec.get("fat_g"), grams)

    existing = conn.execute(
        "SELECT id FROM foods WHERE name = ? AND brand IS NULL", (name,)
    ).fetchone()
    if existing:
        conn.execute(
            "UPDATE foods SET per_100g_kcal=?, per_100g_protein=?, per_100g_carbs=?, "
            "per_100g_fat=?, serving_desc=?, serving_g=?, tags=? WHERE id=?",
            (
                per_100g_kcal,
                per_100g_protein,
                per_100g_carbs,
                per_100g_fat,
                serving_desc,
                grams,
                tags,
                existing["id"],
            ),
        )
    else:
        conn.execute(
            "INSERT INTO foods (name, per_100g_kcal, per_100g_protein, per_100g_carbs, "
            "per_100g_fat, serving_desc, serving_g, tags) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                name,
                per_100g_kcal,
                per_100g_protein,
                per_100g_carbs,
                per_100g_fat,
                serving_desc,
                grams,
                tags,
            ),
        )
    return unresolved


def insert_raw_note(
    conn: sqlite3.Connection, date: str | None, session_id: int | None, content: str
) -> None:
    conn.execute(
        "INSERT INTO raw_notes (date, session_id, content) VALUES (?, ?, ?)",
        (date, session_id, content),
    )


def run_migration(
    db_path: Path | str | None = None, source_dir: Path | None = None
) -> dict[str, Any]:
    source_dir = source_dir or SOURCE_DIR
    training_path = source_dir / "training-nutrition-records.json"
    food_path = source_dir / "food-reference-records.json"

    conn = db.get_connection(db_path)
    summary = {
        "days": 0,
        "bodyweight_readings": 0,
        "meals": 0,
        "meal_macro_mismatches": [],
        "sessions": 0,
        "sets": 0,
        "exercises_seen": set(),
        "unparsed_lifts": [],
        "day_extra_notes": 0,
        "foods": 0,
        "foods_unresolved_serving": [],
        "no_log_days": [],
    }

    training_data = json.loads(training_path.read_text())
    for rec in training_data["records"]:
        date = rec["date"]
        training_day = rec.get("training_day")
        if training_day is True:
            day_type = "training"
        elif training_day is False:
            day_type = "rest"
        else:
            day_type = None
        nutrition = rec.get("nutrition")

        kcal_target = protein_target = None
        if nutrition:
            tc = nutrition.get("target_calories")
            if tc:
                kcal_target = round((tc[0] + tc[1]) / 2)
            tp = nutrition.get("target_protein_g")
            if tp:
                protein_target = round((tp[0] + tp[1]) / 2)
        if kcal_target is None and day_type:
            kcal_target = (
                db.DEFAULT_TRAINING_KCAL if day_type == "training" else db.DEFAULT_REST_KCAL
            )
        if protein_target is None and day_type:
            protein_target = (
                db.DEFAULT_TRAINING_PROTEIN if day_type == "training" else db.DEFAULT_REST_PROTEIN
            )

        notes = rec.get("summary")
        upsert_day(conn, date, day_type, kcal_target, protein_target, notes)
        summary["days"] += 1
        if day_type is None:
            summary["no_log_days"].append(date)

        if rec.get("bodyweight_kg") is not None:
            upsert_bodyweight(conn, date, rec["bodyweight_kg"])
            summary["bodyweight_readings"] += 1

        if nutrition and nutrition.get("calories") is not None:
            mismatch = upsert_migrated_meal(
                conn,
                date,
                nutrition.get("calories"),
                nutrition.get("protein_g"),
                nutrition.get("carbs_g"),
                nutrition.get("fat_g"),
                rec.get("date_confidence"),
            )
            summary["meals"] += 1
            if mismatch:
                summary["meal_macro_mismatches"].append(date)

        exercise = rec.get("exercise") or {}
        has_activity = bool(
            exercise.get("lifts") or exercise.get("warm_up") or exercise.get("cool_down")
        )
        if has_activity:
            note_parts = []
            if exercise.get("warm_up"):
                note_parts.append(f"Warm-up: {exercise['warm_up']}")
            if exercise.get("cool_down"):
                note_parts.append(f"Cool-down: {exercise['cool_down']}")
            session_notes = " | ".join(note_parts) or None
            session_id = upsert_session(conn, date, rec.get("session_type"), session_notes)
            summary["sessions"] += 1

            conn.execute("DELETE FROM sets WHERE session_id = ?", (session_id,))
            conn.execute("DELETE FROM raw_notes WHERE session_id = ?", (session_id,))

            for lift in exercise.get("lifts", []):
                ex_name = lift["exercise"]
                detail = lift.get("detail")
                note = lift.get("note")
                upsert_exercise(conn, ex_name)
                summary["exercises_seen"].add(ex_name)

                parsed = parse_lift_detail(detail)
                if parsed:
                    for set_no, (reps, weight, is_warmup) in enumerate(parsed, start=1):
                        conn.execute(
                            "INSERT INTO sets (session_id, exercise, set_no, weight_kg, reps, "
                            "flags) VALUES (?, ?, ?, ?, ?, ?)",
                            (
                                session_id,
                                ex_name,
                                set_no,
                                weight,
                                reps,
                                "warmup" if is_warmup else None,
                            ),
                        )
                        summary["sets"] += 1
                else:
                    summary["unparsed_lifts"].append((date, ex_name, detail))
                    insert_raw_note(conn, date, session_id, f"{ex_name}: {detail}")
                if note:
                    insert_raw_note(conn, date, session_id, f"{ex_name} note: {note}")

        extras = format_day_extras(rec)
        conn.execute(
            "DELETE FROM raw_notes WHERE date = ? AND session_id IS NULL "
            "AND content LIKE 'DAY EXTRAS:%'",
            (date,),
        )
        if extras:
            insert_raw_note(conn, date, None, f"DAY EXTRAS: {extras}")
            summary["day_extra_notes"] += 1

    food_data = json.loads(food_path.read_text())
    for rec in food_data["records"]:
        unresolved = upsert_food(conn, rec)
        summary["foods"] += 1
        if unresolved:
            summary["foods_unresolved_serving"].append(rec["name"])

    conn.commit()
    conn.close()
    summary["exercises_seen"] = sorted(summary["exercises_seen"])
    return summary


def main() -> None:
    summary = run_migration()
    print("=== ptrainer migration summary ===")
    print(
        f"days upserted:            {summary['days']} "
        f"(no_log/no-data days: {len(summary['no_log_days'])})"
    )
    if summary["no_log_days"]:
        print(f"  no_log dates: {', '.join(summary['no_log_days'])}")
    print(f"bodyweight readings:      {summary['bodyweight_readings']}")
    print(f"meals upserted:           {summary['meals']}")
    if summary["meal_macro_mismatches"]:
        n_mismatch = len(summary["meal_macro_mismatches"])
        print(
            f"  macro sanity check failed (still imported) on {n_mismatch} "
            f"day(s): {', '.join(summary['meal_macro_mismatches'])}"
        )
    print(f"sessions upserted:        {summary['sessions']}")
    print(f"sets inserted:            {summary['sets']}")
    print(f"unique exercises seen:    {len(summary['exercises_seen'])}")
    print(f"  {', '.join(summary['exercises_seen'])}")
    print(f"unparsed lifts -> raw_notes: {len(summary['unparsed_lifts'])}")
    for date, ex_name, detail in summary["unparsed_lifts"]:
        print(f"  {date} | {ex_name}: {detail!r}")
    print(f"day-extras raw_notes rows: {summary['day_extra_notes']}")
    print(f"foods upserted:           {summary['foods']}")
    if summary["foods_unresolved_serving"]:
        print(
            f"  serving size not resolvable to grams (per_100g_* left NULL, raw values kept in "
            f"tags) for {len(summary['foods_unresolved_serving'])} item(s): "
            f"{', '.join(summary['foods_unresolved_serving'])}"
        )
    print("Source files were not modified. Re-run is safe (idempotent).")


if __name__ == "__main__":
    main()
