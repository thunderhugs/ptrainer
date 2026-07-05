import json

import pytest
from typer.testing import CliRunner

from ptrainer.cli import app

runner = CliRunner()


@pytest.fixture(autouse=True)
def db_env(tmp_path, monkeypatch):
    monkeypatch.setenv("PTRAINER_DB_PATH", str(tmp_path / "cli_test.db"))


def test_log_meal_and_show_day_json_round_trip():
    result = runner.invoke(
        app, ["log", "meal", "chicken wrap", "--kcal", "520", "--date", "2026-02-01"]
    )
    assert result.exit_code == 0

    result = runner.invoke(app, ["show", "day", "--date", "2026-02-01", "--json"])
    assert result.exit_code == 0
    data = json.loads(result.stdout)
    assert data["totals"]["kcal"] == 520


def test_log_meal_macro_check_failure_exits_nonzero():
    result = runner.invoke(
        app, ["log", "meal", "bad", "--kcal", "1000", "-p", "10", "-c", "10", "-f", "10"]
    )
    assert result.exit_code == 1
    assert "not within 15%" in result.stdout


def test_log_session_and_sets_flow():
    result = runner.invoke(
        app, ["log", "session", "--split", "legs", "--date", "2026-02-01", "--json"]
    )
    session = json.loads(result.stdout)

    result = runner.invoke(
        app,
        [
            "log",
            "sets",
            str(session["id"]),
            "--set",
            "Squat:100:8",
            "--set",
            "Squat:100:7",
            "--json",
        ],
    )
    assert result.exit_code == 0
    data = json.loads(result.stdout)
    assert [s["set_no"] for s in data["sets"]] == [1, 2]


def test_show_constraints_json():
    result = runner.invoke(app, ["show", "constraints", "--json"])
    assert result.exit_code == 0
    tags = {c["tag"] for c in json.loads(result.stdout)}
    assert tags == {"overhead_press_excluded", "bicep_load_caution"}
