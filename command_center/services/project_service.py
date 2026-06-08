"""Project business logic layer."""

from typing import Optional, Sequence

from command_center.db import Database
from command_center.models import Project
from command_center.projects import ProjectStore, has_running_tasks, has_running_tasks_batch


class ProjectService:
    """High-level project operations combining DB + kanban + git status."""

    def __init__(self, db: Database) -> None:
        self._store = ProjectStore(db)

    async def list_all(self) -> Sequence[Project]:
        return await self._store.list_all()

    async def list_visible(self) -> Sequence[Project]:
        return await self._store.list_visible()

    async def get_by_id(self, project_id: int) -> Optional[Project]:
        return await self._store.get_by_id(project_id)

    async def get_by_name(self, name: str) -> Optional[Project]:
        for p in await self._store.list_all():
            if p.name == name:
                return p
        return None

    async def create(self, project: Project) -> Project:
        return await self._store.create(project)

    async def update(self, project_id: int, project: Project) -> None:
        await self._store.update(project_id, project)

    async def update_board_slug(self, project_id: int, slug: Optional[str]) -> None:
        await self._store.update_board_slug(project_id, slug)

    async def set_hidden(self, project_id: int, hidden: bool) -> None:
        await self._store.set_hidden(project_id, hidden)

    async def has_running_tasks(self, project: Project) -> bool:
        return has_running_tasks(project.kanban_board_slug)

    async def running_tasks_batch(self, projects: Sequence[Project]) -> dict[str, bool]:
        return has_running_tasks_batch(projects)

    async def enrich_with_running_tasks(self, projects: Sequence[Project]) -> dict[int, bool]:
        running_map = await self.running_tasks_batch(projects)
        return {p.id: running_map.get(p.kanban_board_slug, False) for p in projects}
