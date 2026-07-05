import pytest

from ptrainer.tools import logging as t


def test_log_meal_creates_day_with_rest_defaults(tmp_path):
    db_path = tmp_path / "t.db"
    t.log_meal("chicken wrap", kcal=520, date="2026-02-01", db_path=db_path)
    import sqlite3

    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    day = conn.execute("SELECT * FROM days WHERE date = '2026-02-01'").fetchone()
    assert day["day_type"] == "rest"
    assert day["kcal_target"] == 1850
    assert day["protein_target"] == 150
    conn.close()


def test_log_meal_macro_check_passes_within_15_percent(tmp_path):
    db_path = tmp_path / "t.db"
    # computed = 4*42 + 4*55 + 9*12 = 496; 520 is within 15% of 496
    meal = t.log_meal(
        "chicken wrap", kcal=520, protein_g=42, carbs_g=55, fat_g=12, db_path=db_path
    )
    assert meal["kcal"] == 520


def test_log_meal_macro_check_fails_outside_15_percent(tmp_path):
    db_path = tmp_path / "t.db"
    with pytest.raises(ValueError, match="not within 15%"):
        t.log_meal("bad meal", kcal=1000, protein_g=10, carbs_g=10, fat_g=10, db_path=db_path)


def test_log_meal_macro_check_boundary_exactly_15_percent_passes(tmp_path):
    db_path = tmp_path / "t.db"
    # computed = 4*10 + 4*10 + 9*10 = 170; 170*1.15 = 195.5
    meal = t.log_meal("boundary", kcal=195, protein_g=10, carbs_g=10, fat_g=10, db_path=db_path)
    assert meal["kcal"] == 195


def test_log_meal_boundary_just_over_15_percent_fails(tmp_path):
    db_path = tmp_path / "t.db"
    with pytest.raises(ValueError):
        t.log_meal("over boundary", kcal=197, protein_g=10, carbs_g=10, fat_g=10, db_path=db_path)


def test_log_meal_skips_check_when_macros_incomplete(tmp_path):
    db_path = tmp_path / "t.db"
    meal = t.log_meal("no macros", kcal=99999, protein_g=1, db_path=db_path)
    assert meal["kcal"] == 99999


def test_log_day_targets_defaults_by_day_type(tmp_path):
    db_path = tmp_path / "t.db"
    day = t.log_day_targets("2026-02-01", "training", db_path=db_path)
    assert day["kcal_target"] == 2150
    assert day["protein_target"] == 165


def test_log_day_targets_rejects_bad_day_type(tmp_path):
    db_path = tmp_path / "t.db"
    with pytest.raises(ValueError):
        t.log_day_targets("2026-02-01", "bogus", db_path=db_path)


def test_log_session_creates_day(tmp_path):
    db_path = tmp_path / "t.db"
    session = t.log_session(date="2026-02-01", split="legs", db_path=db_path)
    assert session["date"] == "2026-02-01"
    assert session["id"] is not None


def test_log_sets_auto_numbers_per_exercise(tmp_path):
    db_path = tmp_path / "t.db"
    session = t.log_session(date="2026-02-01", split="legs", db_path=db_path)
    result = t.log_sets(
        session["id"],
        [
            {"exercise": "Squat", "weight_kg": 100, "reps": 8},
            {"exercise": "Squat", "weight_kg": 100, "reps": 7},
            {"exercise": "Leg Press", "weight_kg": 150, "reps": 10},
        ],
        db_path=db_path,
    )
    set_nos = [(s["exercise"], s["set_no"]) for s in result["sets"]]
    assert set_nos == [("Squat", 1), ("Squat", 2), ("Leg Press", 1)]


def test_log_sets_continues_numbering_across_calls(tmp_path):
    db_path = tmp_path / "t.db"
    session = t.log_session(date="2026-02-01", split="legs", db_path=db_path)
    t.log_sets(session["id"], [{"exercise": "Squat", "weight_kg": 100, "reps": 8}], db_path=db_path)
    result = t.log_sets(
        session["id"], [{"exercise": "Squat", "weight_kg": 100, "reps": 7}], db_path=db_path
    )
    assert result["sets"][0]["set_no"] == 2


def test_log_sets_upserts_unseen_exercise(tmp_path):
    db_path = tmp_path / "t.db"
    session = t.log_session(date="2026-02-01", split="legs", db_path=db_path)
    t.log_sets(session["id"], [{"exercise": "New Exercise", "reps": 5}], db_path=db_path)
    import sqlite3

    conn = sqlite3.connect(db_path)
    row = conn.execute("SELECT name FROM exercises WHERE name = 'New Exercise'").fetchone()
    assert row is not None
    conn.close()


def test_log_sets_warns_on_active_constraint(tmp_path):
    db_path = tmp_path / "t.db"
    session = t.log_session(date="2026-02-01", split="upper", db_path=db_path)
    import sqlite3

    conn = sqlite3.connect(db_path)
    conn.execute("INSERT INTO exercises (name) VALUES ('Overhead Press')")
    conn.execute(
        "UPDATE exercises SET constraint_tags = 'overhead_press_excluded' "
        "WHERE name = 'Overhead Press'"
    )
    conn.commit()
    conn.close()

    result = t.log_sets(
        session["id"], [{"exercise": "Overhead Press", "reps": 5}], db_path=db_path
    )
    assert "warnings" in result
    assert any("overhead_press_excluded" in w for w in result["warnings"])


def test_log_sets_raises_on_unknown_session(tmp_path):
    db_path = tmp_path / "t.db"
    with pytest.raises(ValueError, match="no session"):
        t.log_sets(999, [{"exercise": "X", "reps": 1}], db_path=db_path)


def test_append_session_note_uses_session_date(tmp_path):
    db_path = tmp_path / "t.db"
    session = t.log_session(date="2026-02-01", split="legs", db_path=db_path)
    note = t.append_session_note("felt strong today", session_id=session["id"], db_path=db_path)
    assert note["date"] == "2026-02-01"


def test_upsert_food_insert_then_update(tmp_path):
    db_path = tmp_path / "t.db"
    food1 = t.upsert_food("Oats", per_100g={"kcal": 367, "protein": 13}, db_path=db_path)
    food2 = t.upsert_food("Oats", per_100g={"kcal": 370, "protein": 14}, db_path=db_path)
    assert food1["id"] == food2["id"]
    assert food2["per_100g_kcal"] == 370


def test_log_insight_stores_row(tmp_path):
    db_path = tmp_path / "t.db"
    insight = t.log_insight("weekly_review", "good week", date="2026-02-01", db_path=db_path)
    assert insight["kind"] == "weekly_review"


def test_log_bodyweight_creates_day_and_upserts(tmp_path):
    db_path = tmp_path / "t.db"
    bw1 = t.log_bodyweight(82.5, date="2026-02-01", db_path=db_path)
    assert bw1["weight_kg"] == 82.5
    bw2 = t.log_bodyweight(82.9, date="2026-02-01", db_path=db_path)
    assert bw2["weight_kg"] == 82.9

    import sqlite3

    conn = sqlite3.connect(db_path)
    count = conn.execute("SELECT COUNT(*) FROM bodyweight WHERE date='2026-02-01'").fetchone()[0]
    assert count == 1
    conn.close()
