"""Integration tests for the FastAPI application."""

import pytest
import pytest_asyncio
from httpx import AsyncClient, ASGITransport
from command_center.app import create_app
from command_center.db import Database


@pytest_asyncio.fixture
async def client(tmp_path):
    db = Database(tmp_path / "test.db")
    await db.initialize()
    app = create_app(db)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


@pytest.mark.asyncio
async def test_dashboard_loads(client):
    """The home page returns 200 and contains the app title."""
    resp = await client.get("/")
    assert resp.status_code == 200
    assert "Command Center" in resp.text


@pytest.mark.asyncio
async def test_dashboard_shows_no_projects_when_empty(client):
    """Dashboard shows a message when no projects exist."""
    resp = await client.get("/")
    assert resp.status_code == 200
    assert "No projects" in resp.text or "no projects" in resp.text.lower()
