"""Inbox composition service."""

from typing import Sequence

from command_center.db import Database
from command_center.models import Message
from command_center.projects import ProjectStore
from command_center.messages import MessageStore


class InboxService:
    """Compose inbox data with enriched project information."""

    def __init__(self, db: Database) -> None:
        self._msg_store = MessageStore(db)
        self._proj_store = ProjectStore(db)

    async def get_unread(self) -> list[dict]:
        """Return unread messages enriched with project metadata."""
        unread = await self._msg_store.list_unread()
        result = []
        for msg in unread:
            project_name = "Unknown"
            board_slug = None
            local_path = None
            if msg.project_id:
                p = await self._proj_store.get_by_id(msg.project_id)
                if p:
                    project_name = p.name
                    board_slug = p.kanban_board_slug
                    local_path = p.local_path
            result.append({
                "message": msg,
                "project_name": project_name,
                "kanban_board_slug": board_slug,
                "local_path": local_path,
            })
        return result

    async def get_unread_count(self) -> int:
        return len(await self._msg_store.list_unread())
