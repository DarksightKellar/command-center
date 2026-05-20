"""Tests for database layer."""

import pytest
from command_center.db import Database


@pytest.mark.asyncio
async def test_database_creates_tables(tmp_path):
    """Database initialization creates the expected tables."""
    db_path = tmp_path / "test.db"
    db = Database(db_path)
    await db.initialize()

    async with db.connection() as conn:
        cursor = await conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
        )
        tables = [row[0] for row in await cursor.fetchall()]

    assert "projects" in tables
    assert "worktrees" in tables
    assert "messages" in tables


@pytest.mark.asyncio
async def test_database_foreign_keys_enabled(tmp_path):
    """Foreign key enforcement is active."""
    db_path = tmp_path / "test.db"
    db = Database(db_path)
    await db.initialize()

    async with db.connection() as conn:
        cursor = await conn.execute("PRAGMA foreign_keys")
        enabled = (await cursor.fetchone())[0]
        assert enabled == 1
