import json

import pytest

from ptrainer import db
from ptrainer.migrate_source import parse_lift_detail, parse_serving_grams, run_migration


@pytest.fixture
def source_dir(tmp_path):
    src = tmp_path / "source"
    src.mkdir()
    training = {
        "collection_meta": {},
        "records": [
            {
                "date": "2026-01-01",
                "day_of_week": "Thursday",
                "deficit_day": 1,
                "training_day": True,
                "session_type": "legs",
                "date_confidence": "confirmed",
                "date_note": None,
                "nutrition": {
                    "calories": 2000,
                    "protein_g": 160,
                    "carbs_g": 200,
                    "fat_g": 50,
                    "target_calories": [2100, 2200],
                    "target_protein_g": [160, 170],
                    "vs_target": "on_target",
                },
                "exercise": {
                    "warm_up": "10 min bike",
                    "lifts": [
                        {"exercise": "Barbell Squat", "detail": "WU 10x20kg / 3x10x100kg"},
                        {
                            "exercise": "Overhead Press",
                            "detail": "attempted",
                            "note": "shoulder pain",
                        },
                    ],
                    "cool_down": None,
                },
                "bodyweight_kg": 80.0,
                "summary": "Test day.",
                "injuries": {
                    "left_bicep": {"flagged": False, "status": None},
                    "shoulder_overhead": {"flagged": True, "status": "pain"},
                },
                "supplements": {"creatine_g": 5, "other": []},
            },
            {
                "date": "2026-01-02",
                "day_of_week": "Friday",
                "deficit_day": 2,
                "training_day": None,
                "session_type": "no_log",
                "date_confidence": "missing",
                "date_note": "no data",
                "nutrition": None,
                "exercise": None,
                "bodyweight_kg": None,
                "summary": "No log recorded for this date.",
                "injuries": {
                    "left_bicep": {"flagged": False, "status": None},
                    "shoulder_overhead": {"flagged": False, "status": None},
                },
                "supplements": {"creatine_g": None, "other": []},
            },
        ],
    }
    food = {
        "collection_meta": {},
        "records": [
            {
                "name": "Test Chicken",
                "serving": "100g",
                "calories": 100,
                "protein_g": 20,
                "carbs_g": 0,
                "fat_g": 2,
                "source": "est",
                "notes": None,
                "summary": "Test Chicken, 100g: 100 kcal.",
            },
            {
                "name": "Test Pack Salad",
                "serving": "1 pack",
                "calories": 300,
                "protein_g": 18,
                "carbs_g": 33,
                "fat_g": 9,
                "source": "label",
                "notes": None,
                "summary": "Test Pack Salad, 1 pack.",
            },
        ],
    }
    (src / "training-nutrition-records.json").write_text(json.dumps(training))
    (src / "food-reference-records.json").write_text(json.dumps(food))
    return src


def test_parse_lift_detail_two_and_three_number_and_warmup():
    sets = parse_lift_detail("WU 10x20kg / 3x10x100kg")
    assert sets[0] == (10, 20.0, True)
    assert sets[1:] == [(10, 100.0, False)] * 3


def test_parse_lift_detail_repeated_arm_shorthand():
    assert parse_lift_detail("10x30kg/arm x3") == [(10, 30.0, False)] * 3


def test_parse_lift_detail_bodyweight_reps():
    assert parse_lift_detail("10, 8, 8") == [(10, 0.0, False), (8, 0.0, False), (8, 0.0, False)]


def test_parse_lift_detail_unparseable_returns_empty():
    assert parse_lift_detail("attempted") == []
    assert parse_lift_detail("light finisher, 3 sets moderate weight") == []


def test_parse_serving_grams():
    assert parse_serving_grams("100g") == 100.0
    assert parse_serving_grams("1 egg (~53g)") == 53.0
    assert parse_serving_grams("500ml") == 500.0
    assert parse_serving_grams("1 pack") is None


def test_migration_imports_expected_rows(tmp_path, source_dir):
    db_path = tmp_path / "test.db"
    summary = run_migration(db_path=db_path, source_dir=source_dir)
    assert summary["days"] == 2
    assert summary["bodyweight_readings"] == 1
    assert summary["meals"] == 1
    assert summary["sessions"] == 1
    assert summary["sets"] == 4
    assert summary["foods"] == 2
    assert summary["foods_unresolved_serving"] == ["Test Pack Salad"]
    assert summary["unparsed_lifts"] == [("2026-01-01", "Overhead Press", "attempted")]
    assert summary["no_log_days"] == ["2026-01-02"]


def test_migration_is_idempotent(tmp_path, source_dir):
    db_path = tmp_path / "test.db"
    run_migration(db_path=db_path, source_dir=source_dir)
    run_migration(db_path=db_path, source_dir=source_dir)

    conn = db.get_connection(db_path)
    assert conn.execute("SELECT COUNT(*) FROM days").fetchone()[0] == 2
    assert conn.execute("SELECT COUNT(*) FROM meals").fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(*) FROM sets").fetchone()[0] == 4
    assert conn.execute("SELECT COUNT(*) FROM foods").fetchone()[0] == 2
    assert conn.execute("SELECT COUNT(*) FROM bodyweight").fetchone()[0] == 1
    assert conn.execute("SELECT weight_kg FROM bodyweight WHERE date='2026-01-01'").fetchone()[
        0
    ] == 80.0
    conn.close()


def test_migration_preserves_qualitative_note_in_raw_notes(tmp_path, source_dir):
    db_path = tmp_path / "test.db"
    run_migration(db_path=db_path, source_dir=source_dir)
    conn = db.get_connection(db_path)
    rows = conn.execute(
        "SELECT content FROM raw_notes WHERE content LIKE '%shoulder pain%'"
    ).fetchall()
    assert any("Overhead Press note: shoulder pain" in r[0] for r in rows)
    conn.close()
