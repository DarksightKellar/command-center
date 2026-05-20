"""Worktree CRUD operations."""

from typing import Optional, Sequence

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

    async def get_by_id(self, wt_id: int) -> Optional[Worktree]:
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

    async def update_status(self, wt_id: int, status: str) -> None:
        """Update a worktree's status."""
        async with self._db.connection() as conn:
            await conn.execute(
                "UPDATE worktrees SET status = ? WHERE id = ?",
                (status, wt_id),
            )
            await conn.commit()

    async def get_active_for_project(self, project_id: int) -> Optional[Worktree]:
        """Return the most recent active worktree for a project, or None."""
        async with self._db.connection() as conn:
            cursor = await conn.execute(
                "SELECT id, project_id, name, path, branch, purpose, agent_name, "
                "status, created_at FROM worktrees "
                "WHERE project_id = ? AND status = 'active' "
                "ORDER BY id DESC LIMIT 1",
                (project_id,),
            )
            row = await cursor.fetchone()
        if row is None:
            return None
        return _row_to_worktree(row)

    async def list_all(
        self, status: Optional[str] = None, project_id: Optional[int] = None
    ) -> Sequence[Worktree]:
        """Return all worktrees, most recent first, with optional filters."""
        query = (
            "SELECT w.id, w.project_id, w.name, w.path, w.branch, w.purpose, "
            "w.agent_name, w.status, w.created_at, p.name AS project_name "
            "FROM worktrees w "
            "LEFT JOIN projects p ON w.project_id = p.id "
            "WHERE 1=1"
        )
        params: list = []
        if status:
            query += " AND w.status = ?"
            params.append(status)
        if project_id:
            query += " AND w.project_id = ?"
            params.append(project_id)
        query += " ORDER BY w.id DESC"

        async with self._db.connection() as conn:
            cursor = await conn.execute(query, tuple(params))
            rows = await cursor.fetchall()
        # _row_to_worktree expects 9 columns; we have 10 with project_name
        # Just use the first 9 columns
        return [Worktree(
            id=row[0],
            project_id=row[1],
            name=row[2],
            path=row[3],
            branch=row[4],
            purpose=row[5] or "",
            agent_name=row[6] or "",
            status=row[7],
            created_at=row[8],
        ) for row in rows]

    async def find_by_path(self, cwd: str) -> Optional[Worktree]:
        """Return the active worktree whose path is a prefix of cwd, or None."""
        async with self._db.connection() as conn:
            cursor = await conn.execute(
                "SELECT id, project_id, name, path, branch, purpose, agent_name, "
                "status, created_at FROM worktrees "
                "WHERE status = 'active' "
                "ORDER BY id DESC"
            )
            rows = await cursor.fetchall()
        for row in rows:
            wt_path = row[3]
            if cwd == wt_path or cwd.startswith(wt_path + "/"):
                return _row_to_worktree(row)
        return None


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
