"""Tests for the streamable-HTTP entry point: healthz, auth gate, PTRAINER_DB override."""

from __future__ import annotations

import pytest
from fastmcp.server.auth.providers.debug import DebugTokenVerifier
from starlette.testclient import TestClient

from ptrainer import db, mcp_server

INITIALIZE_BODY = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-06-18",
        "capabilities": {},
        "clientInfo": {"name": "test", "version": "0"},
    },
}
MCP_HEADERS = {"Accept": "application/json, text/event-stream"}


@pytest.fixture(autouse=True)
def _reset_auth():
    yield
    mcp_server.mcp.auth = None


def test_healthz_returns_200_without_auth():
    mcp_server.mcp.auth = None
    with TestClient(mcp_server.mcp.http_app()) as client:
        response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "schema_version": db.SCHEMA_VERSION}


def test_mcp_route_requires_auth():
    mcp_server.mcp.auth = DebugTokenVerifier(validate=lambda token: token == "valid-token")
    with TestClient(mcp_server.mcp.http_app()) as client:
        response = client.post("/mcp", json=INITIALIZE_BODY, headers=MCP_HEADERS)
    assert response.status_code == 401


def test_mcp_route_succeeds_with_valid_token():
    mcp_server.mcp.auth = DebugTokenVerifier(validate=lambda token: token == "valid-token")
    with TestClient(mcp_server.mcp.http_app()) as client:
        response = client.post(
            "/mcp",
            json=INITIALIZE_BODY,
            headers={**MCP_HEADERS, "Authorization": "Bearer valid-token"},
        )
    assert response.status_code == 200


def test_ptrainer_db_env_override_respected(tmp_path, monkeypatch):
    custom_path = tmp_path / "custom.db"
    monkeypatch.setenv("PTRAINER_DB", str(custom_path))
    conn = db.get_connection()
    conn.close()
    assert custom_path.exists()
