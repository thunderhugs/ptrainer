# ptrainer

Personal fitness/nutrition logging service. Three surfaces over one shared
service layer:

- **CLI** (`ptrainer`) — Typer, for direct terminal use
- **MCP server** (`ptrainer-mcp`) — FastMCP over stdio, for Claude Desktop
- **SQLite** (`data/ptrainer.db`, WAL mode) — the source of truth

There is no LLM code, no vision code, and no web UI in this project. Claude
(via MCP) is the intelligence layer; this service only stores, validates,
aggregates, and retrieves. All business logic lives in `src/ptrainer/tools/`
— the CLI and MCP layers are thin wrappers that parse/format only.

## Setup

```bash
uv sync
```

## Migrating source data

Place the two source JSON files at `data/source/training-nutrition-records.json`
and `data/source/food-reference-records.json`, then run:

```bash
uv run ptrainer db migrate-source
```

Safe to re-run (upserts by date/name; never modifies the source files).
Prints an import summary including anything that couldn't be cleanly parsed
(preserved verbatim in `raw_notes` rather than dropped).

## CLI examples

```bash
# Log a meal — kcal must be within 15% of 4*protein + 4*carbs + 9*fat when all three are given
ptrainer log meal "chicken wrap" --kcal 520 -p 42 -c 55 -f 12

# Set a day's targets
ptrainer log day-targets 2026-07-05 training --kcal 2150 --protein 165

# Start a session, then log sets against it
ptrainer log session --split legs --json          # note the returned id
ptrainer log sets 1 --set "Squat:100:8" --set "Squat:100:7"

# Bodyweight, notes, food reference
ptrainer log bodyweight 82.5
ptrainer log note "shoulder felt fine today" --session-id 1
ptrainer log food "Oats" --kcal 367 --protein 13 --carbs 58 --fat 7 --serving-desc 100g --serving-g 100

# Reads — every read command supports --json
ptrainer show day
ptrainer show summary --days 7
ptrainer show exercise "Squat"
ptrainer show constraints

# Research
ptrainer ingest paper.pdf --year 2026
ptrainer show research "progressive overload"

# Backup export (regenerates the source JSON shapes from current DB state)
ptrainer db export
```

## Claude Desktop config

Add to `claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "ptrainer": {
      "command": "uv",
      "args": ["run", "--directory", "/home/dan/gitz/ptrainer", "ptrainer-mcp"]
    }
  }
}
```

## Backup

`data/ptrainer.db` plus its `-wal`/`-shm` files are the source of truth — copy
all three nightly. `ptrainer db export` additionally regenerates
`data/export/*.json` in the original source shapes for anyone who wants a
human-readable/Drive-syncable backup; it's a best-effort reconstruction, not a
lossless inverse of the migration (see the docstring in
`scripts/export_drive_json.py` for what's approximated).

## Tests & quality

```bash
uv run pytest
uv run ruff check src/ tests/ scripts/
```
