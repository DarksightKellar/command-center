"""Project CRUD operations."""

import logging
import sqlite3
from pathlib import Path
from typing import Optional, Sequence

from command_center.db import Database
from command_center.models import Project

logger = logging.getLogger(__name__)

# Overridable for tests
_KANBAN_HOME: Path = Path.home() / ".hermes" / "kanban"


def _board_db_path(kanban_board_slug: str | None) -> Path | None:
    """Return the kanban.db path for a board slug, or None if absent."""
    if not kanban_board_slug:
        return None
    db_path = _KANBAN_HOME / "boards" / kanban_board_slug / "kanban.db"
    return db_path if db_path.exists() else None


def has_running_tasks(kanban_board_slug: str | None) -> bool:
    """Return True if the kanban board has at least one task in 'running' status.

    Uses an EXISTS subquery so the DB engine short-circuits on the first match.
    Returns False when slug is None, board doesn't exist, or no running tasks.
    """
    db_path = _board_db_path(kanban_board_slug)
    if db_path is None:
        return False

    try:
        conn = sqlite3.connect(str(db_path))
        row = conn.execute(
            "SELECT EXISTS(SELECT 1 FROM tasks WHERE status = 'running' LIMIT 1)"
        ).fetchone()
        conn.close()
        return row is not None and bool(row[0])
    except (sqlite3.Error, OSError) as e:
        logger.warning("Failed to query running tasks for board %s: %s", kanban_board_slug, e)
        return False


def has_running_tasks_batch(
    projects: "Sequence[Project]",
) -> dict[str | None, bool]:
    """Return a dict mapping each project's kanban_board_slug → has_running flag.

    Queries each unique board at most once, avoiding the N+1 connection problem
    when called on collections.  Slugs that are None or whose board file doesn't
    exist map to False.
    """
    from command_center.models import Project  # noqa: F811

    slugs: set[str | None] = {p.kanban_board_slug for p in projects}
    result: dict[str | None, bool] = {}

    for slug in slugs:
        result[slug] = has_running_tasks(slug)

    return result


class ProjectStore:
    """Create, read, and update projects in the database."""

    def __init__(self, db: Database) -> None:
        self._db = db

    async def create(self, project: Project) -> Project:
        """Insert a new project and return it with its assigned id."""
        async with self._db.connection() as conn:
            cursor = await conn.execute(
                """INSERT INTO projects (name, repo_url, local_path, description, status, kanban_board_slug)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (
                    project.name,
                    project.repo_url,
                    project.local_path,
                    project.description,
                    project.status,
                    project.kanban_board_slug,
                ),
            )
            await conn.commit()
            project_id = cursor.lastrowid

        return await self.get_by_id(project_id)  # type: ignore[return-value]

    async def list_all(self) -> Sequence[Project]:
        """Return all projects, most recent first."""
        async with self._db.connection() as conn:
            cursor = await conn.execute(
                "SELECT id, name, repo_url, local_path, description, status, "
                "kanban_board_slug, created_at, updated_at FROM projects ORDER BY id DESC"
            )
            rows = await cursor.fetchall()
        return [_row_to_project(r) for r in rows]

    async def get_by_id(self, project_id: int) -> Optional[Project]:
        """Return a project by id, or None if not found."""
        async with self._db.connection() as conn:
            cursor = await conn.execute(
                "SELECT id, name, repo_url, local_path, description, status, "
                "kanban_board_slug, created_at, updated_at FROM projects WHERE id = ?",
                (project_id,),
            )
            row = await cursor.fetchone()
        if row is None:
            return None
        return _row_to_project(row)

    async def update_status(self, project_id: int, status: str) -> None:
        """Update a project's status."""
        async with self._db.connection() as conn:
            await conn.execute(
                "UPDATE projects SET status = ?, updated_at = datetime('now') "
                "WHERE id = ?",
                (status, project_id),
            )
            await conn.commit()

    async def update_board_slug(self, project_id: int, slug: str | None) -> None:
        """Update a project's kanban board slug."""
        async with self._db.connection() as conn:
            await conn.execute(
                "UPDATE projects SET kanban_board_slug = ?, updated_at = datetime('now') "
                "WHERE id = ?",
                (slug, project_id),
            )
            await conn.commit()

    async def update(self, project_id: int, project: Project) -> Project:
        """Update all editable fields on a project and return it."""
        async with self._db.connection() as conn:
            await conn.execute(
                """UPDATE projects SET name = ?, repo_url = ?, local_path = ?,
                   description = ?, status = ?, kanban_board_slug = ?,
                   updated_at = datetime('now')
                   WHERE id = ?""",
                (
                    project.name,
                    project.repo_url,
                    project.local_path,
                    project.description,
                    project.status,
                    project.kanban_board_slug,
                    project_id,
                ),
            )
            await conn.commit()
        return await self.get_by_id(project_id)  # type: ignore[return-value]

    async def set_hidden(self, project_id: int, hidden: bool) -> bool:
        """Set or clear the hidden flag for a project. Returns whether project exists."""
        async with self._db.connection() as conn:
            cursor = await conn.execute(
                """INSERT INTO project_hidden (project_id, hidden) VALUES (?, ?)
                   ON CONFLICT(project_id) DO UPDATE SET hidden = excluded.hidden""",
                (project_id, 1 if hidden else 0),
            )
            await conn.commit()
            return cursor.rowcount > 0

    async def is_hidden(self, project_id: int) -> bool:
        """Check if a project is hidden."""
        async with self._db.connection() as conn:
            cursor = await conn.execute(
                "SELECT hidden FROM project_hidden WHERE project_id = ?",
                (project_id,),
            )
            row = await cursor.fetchone()
            return row is not None and bool(row[0])

    async def list_visible(self) -> Sequence[Project]:
        """Return all non-hidden projects, most recent first."""
        async with self._db.connection() as conn:
            cursor = await conn.execute(
                """SELECT p.id, p.name, p.repo_url, p.local_path, p.description, p.status,
                   p.kanban_board_slug, p.created_at, p.updated_at
                   FROM projects p
                   LEFT JOIN project_hidden h ON p.id = h.project_id
                   WHERE h.hidden IS NULL OR h.hidden = 0
                   ORDER BY p.id DESC"""
            )
            rows = await cursor.fetchall()
        return [_row_to_project(r) for r in rows]

    async def list_hidden(self) -> Sequence[Project]:
        """Return all hidden projects, most recent first."""
        async with self._db.connection() as conn:
            cursor = await conn.execute(
                """SELECT p.id, p.name, p.repo_url, p.local_path, p.description, p.status,
                   p.kanban_board_slug, p.created_at, p.updated_at
                   FROM projects p
                   INNER JOIN project_hidden h ON p.id = h.project_id
                   WHERE h.hidden = 1
                   ORDER BY p.id DESC"""
            )
            rows = await cursor.fetchall()
        return [_row_to_project(r) for r in rows]


def _row_to_project(row: tuple) -> Project:
    return Project(
        id=row[0],
        name=row[1],
        repo_url=row[2],
        local_path=row[3],
        description=row[4],
        status=row[5],
        kanban_board_slug=row[6],
        created_at=row[7],
        updated_at=row[8],
    )
