"""FastMCP server exposing every ptrainer tool over stdio or streamable HTTP.

Thin wrappers only — all business logic lives in tools/. `main()` runs the
stdio transport for Claude Desktop's local MCP config; `main_http()` runs
streamable HTTP (for the Fly.io-hosted remote connector), protected by GitHub
OAuth restricted to a single allowed user.
"""

from __future__ import annotations

import os
from typing import Any

from fastmcp import FastMCP
from fastmcp.server.auth.oauth_proxy import OAuthProxy
from fastmcp.server.auth.providers.github import GitHubTokenVerifier
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from ptrainer import db
from ptrainer.tools import logging as log_tools
from ptrainer.tools import reading as read_tools
from ptrainer.tools import research as research_tools

mcp = FastMCP(
    "ptrainer",
    instructions=(
        "Personal fitness/nutrition logging for a single user. Always call "
        "get_constraints before proposing any training plan or exercise "
        "substitution — it returns currently active injury restrictions that "
        "must be respected."
    ),
)


@mcp.custom_route("/healthz", methods=["GET"])
async def healthz(request: Request) -> Response:
    return JSONResponse({"status": "ok", "schema_version": db.SCHEMA_VERSION})


# --- writes ---------------------------------------------------------


@mcp.tool()
def log_meal(
    description: str,
    kcal: int | None = None,
    protein_g: float | None = None,
    carbs_g: float | None = None,
    fat_g: float | None = None,
    date: str | None = None,
    time: str | None = None,
    source: str = "manual",
    confidence: str | None = None,
) -> dict[str, Any]:
    """Log a meal. kcal in kcal, macros in grams. date is YYYY-MM-DD (default
    today, Europe/London); time is free-text e.g. '08:30'. source is one of
    manual/label_photo/dish_photo/estimate. If kcal and all three macros are
    given, kcal must be within 15% of 4*protein+4*carbs+9*fat or this raises
    an error naming the computed value — drop a macro if you're unsure of it.
    Auto-creates the day (with default targets) if it doesn't exist yet.
    Returns the stored row.
    """
    return log_tools.log_meal(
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


@mcp.tool()
def log_day_targets(
    date: str,
    day_type: str,
    kcal_target: int | None = None,
    protein_target: int | None = None,
) -> dict[str, Any]:
    """Set or update a day's type and macro targets. date is YYYY-MM-DD.
    day_type must be 'rest' or 'training'. If targets are omitted, defaults
    apply (rest: 1850 kcal/150g protein; training: 2150 kcal/165g protein).
    Returns the stored day row.
    """
    return log_tools.log_day_targets(
        date, day_type, kcal_target=kcal_target, protein_target=protein_target
    )


@mcp.tool()
def log_session(
    date: str | None = None,
    split: str | None = None,
    duration_min: int | None = None,
    session_rpe: float | None = None,
    notes: str | None = None,
) -> dict[str, Any]:
    """Start a new training session. date is YYYY-MM-DD (default today).
    split is a free-text label like 'legs' or 'upper_bench'. session_rpe is
    0-10. Auto-creates the day if missing. Returns the stored session row
    including its id — pass that id to log_sets to record sets for this
    session.
    """
    return log_tools.log_session(
        date=date, split=split, duration_min=duration_min, session_rpe=session_rpe, notes=notes
    )


@mcp.tool()
def log_sets(session_id: int, sets: list[dict[str, Any]]) -> dict[str, Any]:
    """Log one or more sets for a session (from log_session). Each item in
    `sets` is a dict with: exercise (str, required), weight_kg (float),
    reps (int), rir (float, reps-in-reserve), flags (list[str] or comma
    string, e.g. 'pain,form_breakdown'). set_no is auto-numbered per exercise.
    Unseen exercise names are auto-registered. Call get_constraints first —
    if a logged exercise carries an active constraint tag, the returned dict
    includes a 'warnings' list; the set is still stored either way.
    """
    return log_tools.log_sets(session_id, sets)


@mcp.tool()
def append_session_note(
    content: str, date: str | None = None, session_id: int | None = None
) -> dict[str, Any]:
    """Append a free-text note (e.g. how a session felt, a form cue, an
    injury flare-up) to a session or a date. Provide session_id to attach it
    to a specific session (date is inferred), or date alone for a
    day-level note. Defaults to today if neither given. Searchable later via
    search_notes. Returns the stored row.
    """
    return log_tools.append_session_note(content, date=date, session_id=session_id)


@mcp.tool()
def upsert_food(
    name: str,
    brand: str | None = None,
    per_100g: dict[str, float] | None = None,
    serving_desc: str | None = None,
    serving_g: float | None = None,
    barcode: str | None = None,
    tags: str | None = None,
) -> dict[str, Any]:
    """Add or update a food reference item, keyed on (name, brand). per_100g
    is a dict with optional keys kcal, protein, carbs, fat — all per 100g.
    serving_desc is free text (e.g. '1 pouch (200g)'); serving_g is that
    serving's weight in grams, used to compute per-serving macros elsewhere.
    Returns the stored row.
    """
    return log_tools.upsert_food(
        name,
        brand=brand,
        per_100g=per_100g,
        serving_desc=serving_desc,
        serving_g=serving_g,
        barcode=barcode,
        tags=tags,
    )


@mcp.tool()
def log_insight(kind: str, content: str, date: str | None = None) -> dict[str, Any]:
    """Persist an insight — e.g. a weekly review, a pattern you noticed, a
    recommendation — for later recall via get_insights. kind is a free-text
    label (e.g. 'weekly_review'). date is YYYY-MM-DD, default today. Returns
    the stored row.
    """
    return log_tools.log_insight(kind, content, date=date)


@mcp.tool()
def log_bodyweight(weight_kg: float, date: str | None = None) -> dict[str, Any]:
    """Log a bodyweight reading in kg for a date (default today, YYYY-MM-DD).
    One reading per day — logging again for the same date overwrites it.
    Returns the stored row.
    """
    return log_tools.log_bodyweight(weight_kg, date=date)


# --- reads ---------------------------------------------------------


@mcp.tool()
def get_day(date: str | None = None) -> dict[str, Any]:
    """Get one day's full picture: targets, meals, nutrition totals,
    remaining kcal/protein vs target, bodyweight if logged, and sessions
    trained that day. date is YYYY-MM-DD, default today.
    """
    return read_tools.get_day(date=date)


@mcp.tool()
def get_summary(days: int = 7) -> dict[str, Any]:
    """Get a multi-day nutrition summary ending today: per-day kcal/protein
    vs target, averages, an adherence percentage (days within 10% of kcal
    target AND meeting the protein floor), and a count of training days.
    """
    return read_tools.get_summary(days=days)


@mcp.tool()
def get_recent_sessions(split: str | None = None, limit: int = 3) -> list[dict[str, Any]]:
    """Get recent training sessions (most recent first), each with its sets
    grouped by exercise. Optionally filter to a specific split label
    (e.g. 'legs'). Weights are in kg.
    """
    return read_tools.get_recent_sessions(split=split, limit=limit)


@mcp.tool()
def get_exercise_history(exercise: str, limit: int = 10) -> dict[str, Any]:
    """Get an exercise's history across its most recent sessions: each
    session's top set (by estimated 1-rep max, Epley formula), total volume
    in kg, and an overall trend ('increasing'/'decreasing'/'flat'/
    'no_data'/'insufficient_data'). Weights in kg.
    """
    return read_tools.get_exercise_history(exercise, limit=limit)


@mcp.tool()
def get_volume_by_muscle(days: int = 28) -> dict[str, Any]:
    """Get training volume (sets per week) grouped by muscle group over the
    trailing window, derived from each exercise's tagged muscle_groups.
    Exercises without muscle_groups metadata set are excluded — tag them via
    direct database edits or a future tagging tool if this looks sparse.
    """
    return read_tools.get_volume_by_muscle(days=days)


@mcp.tool()
def get_constraints() -> list[dict[str, Any]]:
    """Get currently active training constraints (injury restrictions).
    Always call this before proposing a training plan, programming changes,
    or an exercise substitution — e.g. shoulder impingement excludes all
    overhead pressing; left bicep tendon needs load caution on pulls.
    """
    return read_tools.get_constraints()


@mcp.tool()
def search_foods(query: str) -> list[dict[str, Any]]:
    """Search the food reference database by name (substring match).
    Returns each match's macros per 100g and, if a serving size is on file,
    per-serving too. Use this before logging a meal to reuse known macros.
    """
    return read_tools.search_foods(query)


@mcp.tool()
def search_notes(query: str, limit: int = 5) -> list[dict[str, Any]]:
    """Full-text search over session/day notes (e.g. injury mentions, form
    cues, how a session felt). Returns matching notes with their date and
    session_id.
    """
    return read_tools.search_notes(query, limit=limit)


@mcp.tool()
def get_insights(kind: str | None = None, limit: int = 5) -> list[dict[str, Any]]:
    """Get previously logged insights (see log_insight), most recent first.
    Optionally filter by kind (e.g. 'weekly_review').
    """
    return read_tools.get_insights(kind=kind, limit=limit)


@mcp.tool()
def get_bodyweight_history(days: int = 28) -> dict[str, Any]:
    """Get bodyweight readings (kg) over the trailing window, oldest first,
    plus a trend ('increasing'/'decreasing'/'stable'/'no_data'/
    'insufficient_data') and total change in kg.
    """
    return read_tools.get_bodyweight_history(days=days)


# --- research ---------------------------------------------------------


@mcp.tool()
def ingest_research(
    pdf_path: str,
    title: str | None = None,
    authors: str | None = None,
    year: int | None = None,
    tags: str | None = None,
) -> dict[str, Any]:
    """Extract text from a PDF (absolute path) and store it for later search
    via search_research. title defaults to the filename if omitted. Returns
    metadata plus a short preview — never the full extracted text (use
    search_research for that).
    """
    return research_tools.ingest_research(
        pdf_path, title=title, authors=authors, year=year, tags=tags
    )


@mcp.tool()
def search_research(query: str, limit: int = 5) -> list[dict[str, Any]]:
    """Full-text search over ingested research papers (see ingest_research).
    Returns title/authors/year/tags plus a short matching snippet
    (~500 chars) per result — never the full paper text.
    """
    return research_tools.search_research(query, limit=limit)


class SingleUserGitHubTokenVerifier(GitHubTokenVerifier):
    """Rejects any GitHub-authenticated token not belonging to the one allowed user."""

    def __init__(self, *, allowed_login: str, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._allowed_login = allowed_login

    async def verify_token(self, token: str) -> Any:
        result = await super().verify_token(token)
        if result is None or result.claims.get("login") != self._allowed_login:
            return None
        return result


def build_auth() -> OAuthProxy:
    """GitHub OAuth, restricted to one GitHub login — the auth Claude's custom
    connector UI requires (static bearer tokens aren't supported there; see
    DEPLOYMENT.md for the rationale and sources). Requires GITHUB_CLIENT_ID,
    GITHUB_CLIENT_SECRET, PTRAINER_BASE_URL, and PTRAINER_ALLOWED_GITHUB_LOGIN.
    """
    verifier = SingleUserGitHubTokenVerifier(
        allowed_login=os.environ["PTRAINER_ALLOWED_GITHUB_LOGIN"]
    )
    return OAuthProxy(
        upstream_authorization_endpoint="https://github.com/login/oauth/authorize",
        upstream_token_endpoint="https://github.com/login/oauth/access_token",
        upstream_client_id=os.environ["GITHUB_CLIENT_ID"],
        upstream_client_secret=os.environ["GITHUB_CLIENT_SECRET"],
        token_verifier=verifier,
        base_url=os.environ["PTRAINER_BASE_URL"],
        # Only Claude's own callback (and local loopback, for testing the
        # connector with e.g. the MCP inspector) may complete the OAuth
        # flow — see DEPLOYMENT.md for where this URI comes from.
        allowed_client_redirect_uris=[
            "https://claude.ai/api/mcp/auth_callback",
            "http://localhost:*",
        ],
    )


def main() -> None:
    mcp.run(transport="stdio")


def main_http() -> None:
    mcp.auth = build_auth()
    port = int(os.environ.get("PORT", 8080))
    mcp.run(transport="http", host="0.0.0.0", port=port)


if __name__ == "__main__":
    main()
