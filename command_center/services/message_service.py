"""Message business logic layer."""

from typing import Optional, Sequence

from command_center.db import Database
from command_center.models import Message
from command_center.messages import MessageStore


class MessageService:
    """High-level message operations."""

    def __init__(self, db: Database) -> None:
        self._store = MessageStore(db)

    async def create(self, message: Message) -> Message:
        return await self._store.create(message)

    async def list_by_project(self, project_id: int) -> Sequence[Message]:
        return await self._store.list_by_project(project_id)

    async def list_unread(self) -> Sequence[Message]:
        return await self._store.list_unread()

    async def get_by_id(self, msg_id: int) -> Optional[Message]:
        return await self._store.get_by_id(msg_id)

    async def get_thread(self, parent_id: int) -> Sequence[Message]:
        return await self._store.get_thread(parent_id)

    async def mark_read(self, msg_id: int) -> None:
        await self._store.mark_read(msg_id)

    async def delete(self, msg_id: int) -> None:
        await self._store.delete(msg_id)

    async def reply(self, parent_id: int, content: str, sender_type: str = "user") -> Message:
        """Reply to a message, preserving the agent name."""
        parent = await self._store.get_by_id(parent_id)
        if parent is None:
            raise ValueError(f"Message {parent_id} not found")

        return await self._store.create(
            Message(
                project_id=parent.project_id,
                sender_type=sender_type,
                agent_name="" if sender_type == "user" else parent.agent_name,
                content=content,
                parent_id=parent_id,
            )
        )

    async def get_threads(self, project_id: int) -> list[Sequence[Message]]:
        """Expand all top-level messages into threads for a project."""
        messages = await self._store.list_by_project(project_id)
        threads = []
        for msg in messages:
            if msg.parent_id is None:
                thread = await self._store.get_thread(msg.id)
                threads.append(thread)
        return threads

    async def build_branch_messages(self, project_id: int) -> dict[str, str]:
        """Build a mapping of cc/msg-{id} → message content for a project."""
        messages = await self._store.list_by_project(project_id)
        return {
            f"cc/msg-{msg.id}": msg.content
            for msg in messages
        }
