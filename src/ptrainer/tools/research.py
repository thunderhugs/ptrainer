"""Research paper ingestion and search — PDF text extraction backed by FTS5.

`search_research` never returns full paper text (only short snippets) to keep
MCP responses small; use `ingest_research` once per paper up front.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pdfplumber

from ptrainer import db


def ingest_research(
    pdf_path: str,
    title: str | None = None,
    authors: str | None = None,
    year: int | None = None,
    tags: str | None = None,
    db_path: Path | str | None = None,
) -> dict[str, Any]:
    path = Path(pdf_path)
    if not path.exists():
        raise ValueError(f"no such file: {pdf_path}")

    with pdfplumber.open(path) as pdf:
        full_text = "\n".join(page.extract_text() or "" for page in pdf.pages)

    title = title or path.stem
    file_name = path.name

    conn = db.get_connection(db_path)
    try:
        existing = conn.execute(
            "SELECT id FROM research WHERE file_name = ?", (file_name,)
        ).fetchone()
        if existing:
            research_id = existing["id"]
            conn.execute(
                "UPDATE research SET title=?, authors=?, year=?, tags=?, full_text=? WHERE id=?",
                (title, authors, year, tags, full_text, research_id),
            )
        else:
            cur = conn.execute(
                "INSERT INTO research (title, authors, year, tags, file_name, full_text) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (title, authors, year, tags, file_name, full_text),
            )
            research_id = cur.lastrowid
        conn.commit()

        row = conn.execute(
            "SELECT id, title, authors, year, tags, file_name, created_at FROM research "
            "WHERE id = ?",
            (research_id,),
        ).fetchone()
        result = dict(row)
        result["full_text_chars"] = len(full_text)
        result["preview"] = full_text[:300]
        return result
    finally:
        conn.close()


def search_research(
    query: str, limit: int = 5, db_path: Path | str | None = None
) -> list[dict[str, Any]]:
    conn = db.get_connection(db_path)
    try:
        rows = conn.execute(
            """
            SELECT r.title, r.authors, r.year, r.tags,
                   snippet(research_fts, 1, '', '', ' … ', 64) AS snippet
            FROM research_fts
            JOIN research r ON r.id = research_fts.rowid
            WHERE research_fts MATCH ?
            ORDER BY rank
            LIMIT ?
            """,
            (query, limit),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()
