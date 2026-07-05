"""Typer CLI for ptrainer. Thin wrappers over tools/ — parses/formats only."""

from __future__ import annotations

import json as json_lib
import subprocess
import sys
from pathlib import Path

import typer
from rich.console import Console
from rich.table import Table

from ptrainer.migrate_source import run_migration
from ptrainer.tools import logging as log_tools
from ptrainer.tools import reading as read_tools
from ptrainer.tools import research as research_tools

app = typer.Typer(help="ptrainer — personal fitness/nutrition logging service.")
log_app = typer.Typer(help="Write data: meals, sessions, sets, notes, foods, insights.")
show_app = typer.Typer(help="Read aggregated data.")
db_app = typer.Typer(help="Database maintenance: migrate/export.")
app.add_typer(log_app, name="log")
app.add_typer(show_app, name="show")
app.add_typer(db_app, name="db")

console = Console()
JsonOpt = typer.Option(False, "--json", help="Output raw JSON instead of a table.")


def _fmt(value: object) -> str:
    if isinstance(value, dict | list):
        return json_lib.dumps(value, default=str)
    return "" if value is None else str(value)


def _print_table(rows: list[dict]) -> None:
    table = Table()
    columns = list(rows[0].keys())
    for col in columns:
        table.add_column(col)
    for row in rows:
        table.add_row(*(_fmt(row.get(c)) for c in columns))
    console.print(table)


def _print_dict(data: dict) -> None:
    table = Table(show_header=False)
    table.add_column("field")
    table.add_column("value")
    for key, value in data.items():
        table.add_row(key, _fmt(value))
    console.print(table)


def _output(data: object, as_json: bool) -> None:
    if as_json:
        typer.echo(json_lib.dumps(data, indent=2, default=str))
        return
    if isinstance(data, list):
        if not data:
            console.print("(no results)")
        elif all(isinstance(item, dict) for item in data):
            _print_table(data)
        else:
            for item in data:
                console.print(item)
        return
    if isinstance(data, dict):
        _print_dict(data)
        return
    console.print(data)


def _fail(exc: ValueError) -> None:
    typer.secho(str(exc), fg=typer.colors.RED)
    raise typer.Exit(1)


# --- log group ---------------------------------------------------------


@log_app.command("meal")
def log_meal_cmd(
    description: str,
    kcal: int | None = typer.Option(None, "--kcal"),
    protein_g: float | None = typer.Option(None, "--protein", "-p"),
    carbs_g: float | None = typer.Option(None, "--carbs", "-c"),
    fat_g: float | None = typer.Option(None, "--fat", "-f"),
    date: str | None = typer.Option(None, "--date"),
    time: str | None = typer.Option(None, "--time"),
    source: str = typer.Option("manual", "--source"),
    confidence: str | None = typer.Option(None, "--confidence"),
    json: bool = JsonOpt,
) -> None:
    try:
        result = log_tools.log_meal(
            description,
            kcal=kcal,
            protein_g=protein_g,
            carbs_g=carbs_g,
            fat_g=fat_g,
            date=date,
            time=time,
            source=source,
            confidence=confidence,
        )
    except ValueError as e:
        _fail(e)
        return
    _output(result, json)


@log_app.command("day-targets")
def log_day_targets_cmd(
    date: str,
    day_type: str = typer.Argument(..., help="'rest' or 'training'"),
    kcal: int | None = typer.Option(None, "--kcal"),
    protein: int | None = typer.Option(None, "--protein"),
    json: bool = JsonOpt,
) -> None:
    try:
        result = log_tools.log_day_targets(
            date, day_type, kcal_target=kcal, protein_target=protein
        )
    except ValueError as e:
        _fail(e)
        return
    _output(result, json)


@log_app.command("session")
def log_session_cmd(
    split: str | None = typer.Option(None, "--split"),
    date: str | None = typer.Option(None, "--date"),
    duration: int | None = typer.Option(None, "--duration"),
    rpe: float | None = typer.Option(None, "--rpe"),
    notes: str | None = typer.Option(None, "--notes"),
    json: bool = JsonOpt,
) -> None:
    result = log_tools.log_session(
        date=date, split=split, duration_min=duration, session_rpe=rpe, notes=notes
    )
    _output(result, json)


def _parse_set_spec(spec: str) -> dict:
    parts = spec.split(":")
    if len(parts) < 3:
        raise typer.BadParameter(
            f"expected 'exercise:weight_kg:reps[:rir[:flags]]', got {spec!r}"
        )
    exercise, weight, reps, *rest = parts
    item: dict = {
        "exercise": exercise,
        "weight_kg": float(weight) if weight else None,
        "reps": int(reps),
    }
    if rest and rest[0]:
        item["rir"] = float(rest[0])
    if len(rest) > 1 and rest[1]:
        item["flags"] = rest[1].split(",")
    return item


@log_app.command("sets")
def log_sets_cmd(
    session_id: int,
    set_spec: list[str] = typer.Option(
        ..., "--set", help="exercise:weight_kg:reps[:rir[:flags]], repeatable"
    ),
    json: bool = JsonOpt,
) -> None:
    try:
        sets = [_parse_set_spec(s) for s in set_spec]
        result = log_tools.log_sets(session_id, sets)
    except ValueError as e:
        _fail(e)
        return
    _output(result, json)


@log_app.command("note")
def append_note_cmd(
    content: str,
    date: str | None = typer.Option(None, "--date"),
    session_id: int | None = typer.Option(None, "--session-id"),
    json: bool = JsonOpt,
) -> None:
    try:
        result = log_tools.append_session_note(content, date=date, session_id=session_id)
    except ValueError as e:
        _fail(e)
        return
    _output(result, json)


@log_app.command("food")
def upsert_food_cmd(
    name: str,
    brand: str | None = typer.Option(None, "--brand"),
    kcal: float | None = typer.Option(None, "--kcal"),
    protein: float | None = typer.Option(None, "--protein"),
    carbs: float | None = typer.Option(None, "--carbs"),
    fat: float | None = typer.Option(None, "--fat"),
    serving_desc: str | None = typer.Option(None, "--serving-desc"),
    serving_g: float | None = typer.Option(None, "--serving-g"),
    barcode: str | None = typer.Option(None, "--barcode"),
    tags: str | None = typer.Option(None, "--tags"),
    json: bool = JsonOpt,
) -> None:
    per_100g = {"kcal": kcal, "protein": protein, "carbs": carbs, "fat": fat}
    result = log_tools.upsert_food(
        name,
        brand=brand,
        per_100g=per_100g,
        serving_desc=serving_desc,
        serving_g=serving_g,
        barcode=barcode,
        tags=tags,
    )
    _output(result, json)


@log_app.command("insight")
def log_insight_cmd(
    kind: str,
    content: str,
    date: str | None = typer.Option(None, "--date"),
    json: bool = JsonOpt,
) -> None:
    result = log_tools.log_insight(kind, content, date=date)
    _output(result, json)


@log_app.command("bodyweight")
def log_bodyweight_cmd(
    weight_kg: float,
    date: str | None = typer.Option(None, "--date"),
    json: bool = JsonOpt,
) -> None:
    result = log_tools.log_bodyweight(weight_kg, date=date)
    _output(result, json)


# --- show group ---------------------------------------------------------


@show_app.command("day")
def show_day_cmd(
    date: str | None = typer.Option(None, "--date"), json: bool = JsonOpt
) -> None:
    _output(read_tools.get_day(date=date), json)


@show_app.command("summary")
def show_summary_cmd(days: int = typer.Option(7, "--days"), json: bool = JsonOpt) -> None:
    _output(read_tools.get_summary(days=days), json)


@show_app.command("sessions")
def show_sessions_cmd(
    split: str | None = typer.Option(None, "--split"),
    limit: int = typer.Option(3, "--limit"),
    json: bool = JsonOpt,
) -> None:
    _output(read_tools.get_recent_sessions(split=split, limit=limit), json)


@show_app.command("exercise")
def show_exercise_cmd(
    exercise: str, limit: int = typer.Option(10, "--limit"), json: bool = JsonOpt
) -> None:
    _output(read_tools.get_exercise_history(exercise, limit=limit), json)


@show_app.command("volume")
def show_volume_cmd(days: int = typer.Option(28, "--days"), json: bool = JsonOpt) -> None:
    _output(read_tools.get_volume_by_muscle(days=days), json)


@show_app.command("constraints")
def show_constraints_cmd(json: bool = JsonOpt) -> None:
    _output(read_tools.get_constraints(), json)


@show_app.command("foods")
def show_foods_cmd(query: str, json: bool = JsonOpt) -> None:
    _output(read_tools.search_foods(query), json)


@show_app.command("notes")
def show_notes_cmd(
    query: str, limit: int = typer.Option(5, "--limit"), json: bool = JsonOpt
) -> None:
    _output(read_tools.search_notes(query, limit=limit), json)


@show_app.command("insights")
def show_insights_cmd(
    kind: str | None = typer.Option(None, "--kind"),
    limit: int = typer.Option(5, "--limit"),
    json: bool = JsonOpt,
) -> None:
    _output(read_tools.get_insights(kind=kind, limit=limit), json)


@show_app.command("bodyweight")
def show_bodyweight_cmd(days: int = typer.Option(28, "--days"), json: bool = JsonOpt) -> None:
    _output(read_tools.get_bodyweight_history(days=days), json)


@show_app.command("research")
def show_research_cmd(
    query: str, limit: int = typer.Option(5, "--limit"), json: bool = JsonOpt
) -> None:
    _output(research_tools.search_research(query, limit=limit), json)


# --- top-level commands ---------------------------------------------------


@app.command("ingest")
def ingest_cmd(
    pdf_path: str,
    title: str | None = typer.Option(None, "--title"),
    authors: str | None = typer.Option(None, "--authors"),
    year: int | None = typer.Option(None, "--year"),
    tags: str | None = typer.Option(None, "--tags"),
    json: bool = JsonOpt,
) -> None:
    try:
        result = research_tools.ingest_research(
            pdf_path, title=title, authors=authors, year=year, tags=tags
        )
    except ValueError as e:
        _fail(e)
        return
    _output(result, json)


# --- db group ---------------------------------------------------------


@db_app.command("migrate-source")
def db_migrate_source_cmd(json: bool = JsonOpt) -> None:
    summary = run_migration()
    summary["exercises_seen"] = ", ".join(summary["exercises_seen"])
    _output(summary, json)


@db_app.command("export")
def db_export_cmd() -> None:
    script = Path(__file__).resolve().parent.parent.parent / "scripts" / "export_drive_json.py"
    subprocess.run([sys.executable, str(script)], check=True)


if __name__ == "__main__":
    app()
