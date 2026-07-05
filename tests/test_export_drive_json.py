import json

from export_drive_json import run_export

from ptrainer.tools import logging as w


def test_export_produces_expected_json_shapes(tmp_path):
    db_path = tmp_path / "t.db"
    w.log_day_targets(
        "2026-02-01", "training", kcal_target=2100, protein_target=165, db_path=db_path
    )
    w.log_meal(
        "chicken and rice", kcal=2100, protein_g=165, carbs_g=200, fat_g=50,
        date="2026-02-01", db_path=db_path,
    )
    w.log_bodyweight(82.5, date="2026-02-01", db_path=db_path)
    session = w.log_session(date="2026-02-01", split="legs", db_path=db_path)
    w.log_sets(
        session["id"],
        [
            {"exercise": "Squat", "weight_kg": 20, "reps": 10, "flags": ["warmup"]},
            {"exercise": "Squat", "weight_kg": 100, "reps": 8},
            {"exercise": "Squat", "weight_kg": 100, "reps": 7},
        ],
        db_path=db_path,
    )
    w.upsert_food(
        "Oats",
        per_100g={"kcal": 367, "protein": 13, "carbs": 58, "fat": 7},
        serving_desc="100g",
        serving_g=100,
        tags="source:est",
        db_path=db_path,
    )

    output_dir = tmp_path / "export"
    summary = run_export(db_path=db_path, output_dir=output_dir)
    assert summary["training_records"] == 1
    assert summary["food_records"] == 1

    training = json.loads((output_dir / "training-nutrition-records.json").read_text())
    record = training["records"][0]
    assert record["date"] == "2026-02-01"
    assert record["day_of_week"] == "Sunday"
    assert record["training_day"] is True
    assert record["nutrition"]["calories"] == 2100
    assert record["bodyweight_kg"] == 82.5
    assert record["exercise"]["lifts"] == [
        {"exercise": "Squat", "detail": "WU 10x20kg / 8x100kg,7x100kg"}
    ]

    food = json.loads((output_dir / "food-reference-records.json").read_text())
    food_record = food["records"][0]
    assert food_record["name"] == "Oats"
    assert food_record["calories"] == 367.0
    assert food_record["source"] == "est"


def test_export_rest_day_no_session_no_lifts(tmp_path):
    db_path = tmp_path / "t.db"
    w.log_meal("m", kcal=1800, protein_g=150, date="2026-02-02", db_path=db_path)

    output_dir = tmp_path / "export"
    run_export(db_path=db_path, output_dir=output_dir)
    training = json.loads((output_dir / "training-nutrition-records.json").read_text())
    record = training["records"][0]
    assert record["training_day"] is False
    assert record["exercise"] is None
