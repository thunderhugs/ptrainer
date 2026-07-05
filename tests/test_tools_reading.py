from datetime import date, timedelta

from ptrainer.tools import logging as w
from ptrainer.tools import reading as r


def test_get_day_totals_and_remaining(tmp_path):
    db_path = tmp_path / "t.db"
    w.log_day_targets(
        "2026-02-01", "training", kcal_target=2000, protein_target=160, db_path=db_path
    )
    w.log_meal("meal 1", kcal=500, protein_g=40, date="2026-02-01", db_path=db_path)
    w.log_meal("meal 2", kcal=300, protein_g=20, date="2026-02-01", db_path=db_path)

    day = r.get_day("2026-02-01", db_path=db_path)
    assert day["totals"]["kcal"] == 800
    assert day["totals"]["protein_g"] == 60
    assert day["remaining"]["kcal"] == 1200
    assert day["remaining"]["protein_g"] == 100
    assert len(day["meals"]) == 2


def test_get_day_missing_date_returns_empty_shape(tmp_path):
    db_path = tmp_path / "t.db"
    day = r.get_day("2026-03-01", db_path=db_path)
    assert day["day_type"] is None
    assert day["meals"] == []
    assert day["remaining"] is None


def test_get_summary_adherence_and_averages(tmp_path):
    db_path = tmp_path / "t.db"
    yesterday = (date.today() - timedelta(days=1)).isoformat()
    today_str = date.today().isoformat()
    w.log_day_targets(yesterday, "rest", kcal_target=1800, protein_target=150, db_path=db_path)
    w.log_meal("m", kcal=1800, protein_g=150, date=yesterday, db_path=db_path)
    w.log_day_targets(today_str, "rest", kcal_target=1800, protein_target=150, db_path=db_path)
    w.log_meal("m", kcal=2500, protein_g=100, date=today_str, db_path=db_path)

    summary = r.get_summary(days=2, db_path=db_path)
    entries = {d["date"]: d for d in summary["days"]}
    assert entries[yesterday]["kcal"] == 1800
    assert entries[today_str]["kcal"] == 2500
    # yesterday: within 10% kcal and meets protein floor -> on target; today: kcal way over -> not
    assert summary["adherence_pct"] == 50.0


def test_get_recent_sessions_groups_sets_by_exercise(tmp_path):
    db_path = tmp_path / "t.db"
    session = w.log_session(date="2026-02-01", split="legs", db_path=db_path)
    w.log_sets(
        session["id"],
        [
            {"exercise": "Squat", "weight_kg": 100, "reps": 8},
            {"exercise": "Squat", "weight_kg": 100, "reps": 7},
        ],
        db_path=db_path,
    )
    sessions = r.get_recent_sessions(limit=1, db_path=db_path)
    assert len(sessions) == 1
    assert len(sessions[0]["exercises"]["Squat"]) == 2


def test_get_exercise_history_e1rm_and_trend(tmp_path):
    db_path = tmp_path / "t.db"
    s1 = w.log_session(date="2026-01-01", split="legs", db_path=db_path)
    w.log_sets(s1["id"], [{"exercise": "Squat", "weight_kg": 100, "reps": 5}], db_path=db_path)
    s2 = w.log_session(date="2026-01-08", split="legs", db_path=db_path)
    w.log_sets(s2["id"], [{"exercise": "Squat", "weight_kg": 110, "reps": 5}], db_path=db_path)

    history = r.get_exercise_history("Squat", db_path=db_path)
    assert history["trend"] == "increasing"
    assert history["sessions"][0]["date"] == "2026-01-01"
    # Epley: 100 * (1 + 5/30) = 116.7
    assert history["sessions"][0]["top_set"]["e1rm"] == 116.7
    assert history["sessions"][1]["top_set"]["e1rm"] == 128.3


def test_get_exercise_history_picks_top_set_by_e1rm(tmp_path):
    db_path = tmp_path / "t.db"
    session = w.log_session(date="2026-01-01", split="legs", db_path=db_path)
    w.log_sets(
        session["id"],
        [
            {"exercise": "Bench", "weight_kg": 100, "reps": 3},
            {"exercise": "Bench", "weight_kg": 90, "reps": 8},
        ],
        db_path=db_path,
    )
    history = r.get_exercise_history("Bench", db_path=db_path)
    # e1rm(100,3)=110.0 vs e1rm(90,8)=114.0 -> 90kgx8 wins
    assert history["sessions"][0]["top_set"]["weight_kg"] == 90


def test_get_volume_by_muscle(tmp_path):
    db_path = tmp_path / "t.db"
    import sqlite3

    today_str = date.today().isoformat()
    session = w.log_session(date=today_str, split="legs", db_path=db_path)
    w.log_sets(
        session["id"],
        [
            {"exercise": "Squat", "reps": 5, "weight_kg": 100},
            {"exercise": "Squat", "reps": 5, "weight_kg": 100},
        ],
        db_path=db_path,
    )
    conn = sqlite3.connect(db_path)
    conn.execute("UPDATE exercises SET muscle_groups='quads,glutes' WHERE name='Squat'")
    conn.commit()
    conn.close()

    volume = r.get_volume_by_muscle(days=28, db_path=db_path)
    assert volume["muscle_groups"]["quads"]["total_sets"] == 2
    assert volume["muscle_groups"]["glutes"]["total_sets"] == 2


def test_get_constraints_returns_seeded_active_rows(tmp_path):
    db_path = tmp_path / "t.db"
    constraints = r.get_constraints(db_path=db_path)
    tags = {c["tag"] for c in constraints}
    assert tags == {"overhead_press_excluded", "bicep_load_caution"}


def test_search_foods_computes_per_serving(tmp_path):
    db_path = tmp_path / "t.db"
    w.upsert_food(
        "Chicken breast",
        per_100g={"kcal": 115, "protein": 21.5, "carbs": 0, "fat": 3.3},
        serving_g=150,
        db_path=db_path,
    )
    results = r.search_foods("chicken", db_path=db_path)
    assert len(results) == 1
    assert results[0]["per_serving"]["kcal"] == 172.5


def test_search_notes_fts(tmp_path):
    db_path = tmp_path / "t.db"
    w.append_session_note("shoulder pain during overhead press", date="2026-02-01", db_path=db_path)
    w.append_session_note("legs felt great today", date="2026-02-02", db_path=db_path)
    results = r.search_notes("shoulder", db_path=db_path)
    assert len(results) == 1
    assert "shoulder pain" in results[0]["content"]


def test_get_insights_filters_by_kind(tmp_path):
    db_path = tmp_path / "t.db"
    w.log_insight("weekly_review", "week 1", date="2026-02-01", db_path=db_path)
    w.log_insight("note", "misc", date="2026-02-01", db_path=db_path)
    results = r.get_insights(kind="weekly_review", db_path=db_path)
    assert len(results) == 1
    assert results[0]["content"] == "week 1"


def test_get_bodyweight_history_trend(tmp_path):
    db_path = tmp_path / "t.db"
    w.log_bodyweight(84.0, date="2026-01-01", db_path=db_path)
    w.log_bodyweight(82.0, date="2026-01-08", db_path=db_path)
    history = r.get_bodyweight_history(days=365, db_path=db_path)
    assert history["trend"] == "decreasing"
    assert history["change_kg"] == -2.0
