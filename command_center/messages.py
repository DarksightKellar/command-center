"""Message CRUD and query operations."""

from typing import Sequence

from command_center.db import Database
from command_center.models import Message


class MessageStore:
    """Create and query messages between user and agents."""

    def __init__(self, db: Database) -> None:
        self._db = db

    async def create(self, message: Message) -> Message:
        """Insert a new message and return it with its assigned id."""
        async with self._db.connection() as conn:
            cursor = await conn.execute(
                """INSERT INTO messages
                   (project_id, worktree_id, agent_name, sender_type, content, parent_id)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (
                    message.project_id,
                    message.worktree_id,
                    message.agent_name,
                    message.sender_type,
                    message.content,
                    message.parent_id,
                ),
            )
            await conn.commit()
            msg_id = cursor.lastrowid

        return await self.get_by_id(msg_id)  # type: ignore[return-value]

    async def list_by_project(self, project_id: int) -> Sequence[Message]:
        """Return all top-level messages for a project, newest first."""
        async with self._db.connection() as conn:
            cursor = await conn.execute(
                """SELECT id, project_id, worktree_id, agent_name, sender_type,
                   content, parent_id, is_read, created_at
                   FROM messages
                   WHERE project_id = ? AND parent_id IS NULL
                   ORDER BY id DESC""",
                (project_id,),
            )
            rows = await cursor.fetchall()
        return [_row_to_message(r) for r in rows]

    async def list_unread(self) -> Sequence[Message]:
        """Return all unread top-level messages across all projects, newest first."""
        async with self._db.connection() as conn:
            cursor = await conn.execute(
                """SELECT id, project_id, worktree_id, agent_name, sender_type,
                   content, parent_id, is_read, created_at
                   FROM messages
                   WHERE is_read = 0 AND parent_id IS NULL
                   ORDER BY id DESC"""
            )
            rows = await cursor.fetchall()
        return [_row_to_message(r) for r in rows]

    async def get_by_id(self, msg_id: int) -> Message | None:
        """Return a message by id, or None."""
        async with self._db.connection() as conn:
            cursor = await conn.execute(
                """SELECT id, project_id, worktree_id, agent_name, sender_type,
                   content, parent_id, is_read, created_at
                   FROM messages WHERE id = ?""",
                (msg_id,),
            )
            row = await cursor.fetchone()
        if row is None:
            return None
        return _row_to_message(row)

    async def get_thread(self, parent_id: int) -> Sequence[Message]:
        """Return a parent message and all its replies in chronological order."""
        async with self._db.connection() as conn:
            cursor = await conn.execute(
                """SELECT id, project_id, worktree_id, agent_name, sender_type,
                   content, parent_id, is_read, created_at
                   FROM messages
                   WHERE id = ? OR parent_id = ?
                   ORDER BY id ASC""",
                (parent_id, parent_id),
            )
            rows = await cursor.fetchall()
        return [_row_to_message(r) for r in rows]

    async def mark_read(self, msg_id: int) -> None:
        """Mark a message as read."""
        async with self._db.connection() as conn:
            await conn.execute(
                "UPDATE messages SET is_read = 1 WHERE id = ?", (msg_id,)
            )
            await conn.commit()

    async def delete(self, msg_id: int) -> None:
        """Delete a message and its replies (cascade)."""
        async with self._db.connection() as conn:
            await conn.execute("DELETE FROM messages WHERE id = ?", (msg_id,))
            await conn.commit()


def _row_to_message(row: tuple) -> Message:
    return Message(
        id=row[0],
        project_id=row[1],
        worktree_id=row[2],
        agent_name=row[3] or "",
        sender_type=row[4],
        content=row[5],
        parent_id=row[6],
        is_read=bool(row[7]),
        created_at=row[8],
    )
