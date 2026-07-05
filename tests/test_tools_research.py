from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from ptrainer.tools import research as r


class FakePage:
    def __init__(self, text):
        self._text = text

    def extract_text(self):
        return self._text


@contextmanager
def fake_pdf_open(pages_text):
    yield SimpleNamespace(pages=[FakePage(t) for t in pages_text])


def test_ingest_research_extracts_text_and_stores(tmp_path, monkeypatch):
    pdf_path = tmp_path / "paper.pdf"
    pdf_path.write_bytes(b"%PDF-1.4 fake")
    monkeypatch.setattr(
        r.pdfplumber,
        "open",
        lambda p: fake_pdf_open(["Progressive overload drives hypertrophy.", "Second page."]),
    )

    db_path = tmp_path / "t.db"
    result = r.ingest_research(str(pdf_path), authors="Smith", year=2020, db_path=db_path)
    assert result["title"] == "paper"
    assert result["authors"] == "Smith"
    assert result["year"] == 2020
    assert "full_text" not in result
    assert result["full_text_chars"] > 0
    assert "Progressive overload" in result["preview"]


def test_ingest_research_missing_file_raises(tmp_path):
    with pytest.raises(ValueError, match="no such file"):
        r.ingest_research(str(tmp_path / "missing.pdf"), db_path=tmp_path / "t.db")


def test_ingest_research_is_idempotent_by_file_name(tmp_path, monkeypatch):
    pdf_path = tmp_path / "paper.pdf"
    pdf_path.write_bytes(b"%PDF-1.4 fake")
    monkeypatch.setattr(
        r.pdfplumber, "open", lambda p: fake_pdf_open(["hypertrophy training volume"])
    )

    db_path = tmp_path / "t.db"
    first = r.ingest_research(str(pdf_path), title="v1", db_path=db_path)
    second = r.ingest_research(str(pdf_path), title="v2", db_path=db_path)
    assert first["id"] == second["id"]

    import sqlite3

    conn = sqlite3.connect(db_path)
    count = conn.execute("SELECT COUNT(*) FROM research").fetchone()[0]
    assert count == 1
    conn.close()


def test_search_research_returns_snippet_never_full_text(tmp_path, monkeypatch):
    pdf_path = tmp_path / "paper.pdf"
    pdf_path.write_bytes(b"%PDF-1.4 fake")
    monkeypatch.setattr(
        r.pdfplumber,
        "open",
        lambda p: fake_pdf_open(["Progressive overload is the key driver of hypertrophy."]),
    )
    db_path = tmp_path / "t.db"
    r.ingest_research(str(pdf_path), title="Hypertrophy Paper", db_path=db_path)

    results = r.search_research("hypertrophy", db_path=db_path)
    assert len(results) == 1
    assert results[0]["title"] == "Hypertrophy Paper"
    assert "full_text" not in results[0]
    assert "hypertrophy" in results[0]["snippet"].lower()
