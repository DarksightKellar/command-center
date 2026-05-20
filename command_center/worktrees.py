"""Worktree CRUD operations."""

from typing import Sequence

from command_center.db import Database
from command_center.models import Worktree


class WorktreeStore:
    """Create, read, and delete worktrees in the database."""

    def __init__(self, db: Database) -> None:
        self._db = db

    async def create(self, worktree: Worktree) -> Worktree:
        """Insert a new worktree and return it with its assigned id."""
        async with self._db.connection() as conn:
            cursor = await conn.execute(
                """INSERT INTO worktrees (project_id, name, path, branch, purpose, agent_name, status)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (
                    worktree.project_id,
                    worktree.name,
                    worktree.path,
                    worktree.branch,
                    worktree.purpose,
                    worktree.agent_name,
                    worktree.status,
                ),
            )
            await conn.commit()
            wt_id = cursor.lastrowid

        return await self.get_by_id(wt_id)  # type: ignore[return-value]

    async def list_by_project(self, project_id: int) -> Sequence[Worktree]:
        """Return all worktrees for a project, most recent first."""
        async with self._db.connection() as conn:
            cursor = await conn.execute(
                "SELECT id, project_id, name, path, branch, purpose, agent_name, "
                "status, created_at FROM worktrees WHERE project_id = ? "
                "ORDER BY id DESC",
                (project_id,),
            )
            rows = await cursor.fetchall()
        return [_row_to_worktree(r) for r in rows]

    async def get_by_id(self, wt_id: int) -> Worktree | None:
        """Return a worktree by id, or None."""
        async with self._db.connection() as conn:
            cursor = await conn.execute(
                "SELECT id, project_id, name, path, branch, purpose, agent_name, "
                "status, created_at FROM worktrees WHERE id = ?",
                (wt_id,),
            )
            row = await cursor.fetchone()
        if row is None:
            return None
        return _row_to_worktree(row)

    async def delete(self, wt_id: int) -> None:
        """Delete a worktree by id."""
        async with self._db.connection() as conn:
            await conn.execute("DELETE FROM worktrees WHERE id = ?", (wt_id,))
            await conn.commit()


def _row_to_worktree(row: tuple) -> Worktree:
    return Worktree(
        id=row[0],
        project_id=row[1],
        name=row[2],
        path=row[3],
        branch=row[4],
        purpose=row[5] or "",
        agent_name=row[6] or "",
        status=row[7],
        created_at=row[8],
    )
