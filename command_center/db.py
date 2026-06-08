"""Database connection and schema management."""

import pathlib

import aiosqlite

# ── Schema ──────────────────────────────────────────────────────────────

SCHEMA = """
CREATE TABLE IF NOT EXISTS projects (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    repo_url TEXT,
    local_path TEXT NOT NULL,
    description TEXT DEFAULT '',
    status TEXT DEFAULT 'active',
    created_at TEXT DEFAULT (datetime('now')),
    updated_at TEXT DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS worktrees (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    path TEXT NOT NULL,
    branch TEXT NOT NULL,
    purpose TEXT DEFAULT '',
    agent_name TEXT DEFAULT '',
    status TEXT DEFAULT 'active',
    created_at TEXT DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER REFERENCES projects(id) ON DELETE CASCADE,
    worktree_id INTEGER REFERENCES worktrees(id) ON DELETE SET NULL,
    agent_name TEXT DEFAULT '',
    sender_type TEXT NOT NULL CHECK(sender_type IN ('user', 'agent')),
    content TEXT NOT NULL,
    parent_id INTEGER REFERENCES messages(id) ON DELETE CASCADE,
    is_read INTEGER DEFAULT 0,
    created_at TEXT DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS project_hidden (
    project_id INTEGER PRIMARY KEY REFERENCES projects(id) ON DELETE CASCADE,
    hidden INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS schema_migrations (
    version INTEGER PRIMARY KEY,
    applied_at TEXT DEFAULT (datetime('now'))
);
"""

# ── Migrations ─────────────────────────────────────────────────────────

MIGRATIONS: list[tuple[int, str]] = [
    (
        1,
        "ALTER TABLE projects ADD COLUMN kanban_board_slug TEXT",
    ),
]


async def _run_migrations(db: aiosqlite.Connection) -> None:
    """Apply pending schema migrations in order."""
    cursor = await db.execute(
        "SELECT version FROM schema_migrations ORDER BY version DESC LIMIT 1"
    )
    row = await cursor.fetchone()
    current_version = row[0] if row else 0

    for version, sql in MIGRATIONS:
        if version <= current_version:
            continue
        try:
            await db.execute(sql)
            await db.execute(
                "INSERT INTO schema_migrations (version) VALUES (?)",
                (version,),
            )
            await db.commit()
        except aiosqlite.OperationalError as e:
            if "duplicate column" in str(e).lower() or "already exists" in str(e).lower():
                # Column already exists — mark as applied
                await db.execute(
                    "INSERT OR IGNORE INTO schema_migrations (version) VALUES (?)",
                    (version,),
                )
                await db.commit()
            else:
                raise


# ── Database ────────────────────────────────────────────────────────────

class Database:
    """Async SQLite database manager with schema initialization."""

    def __init__(self, path: pathlib.Path) -> None:
        self.path = path

    async def initialize(self) -> None:
        """Create database file, tables, enable foreign keys, and run migrations."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        async with aiosqlite.connect(str(self.path)) as db:
            await db.execute("PRAGMA foreign_keys = ON")
            await db.executescript(SCHEMA)
            await db.commit()
            await _run_migrations(db)

    def connection(self) -> "_ConnectionContext":
        """Return an async context manager for a new database connection."""
        return _ConnectionContext(self.path)


class _ConnectionContext:
    """Async context manager that opens a connection with foreign keys enabled."""

    def __init__(self, path: pathlib.Path) -> None:
        self._path = path
        self._conn: aiosqlite.Connection | None = None

    async def __aenter__(self) -> aiosqlite.Connection:
        self._conn = await aiosqlite.connect(str(self._path))
        await self._conn.execute("PRAGMA foreign_keys = ON")
        return self._conn

    async def __aexit__(self, *args: object) -> None:
        if self._conn:
            await self._conn.close()
