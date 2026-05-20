"""Project CRUD operations."""

from typing import Optional, Sequence

from command_center.db import Database
from command_center.models import Project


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
