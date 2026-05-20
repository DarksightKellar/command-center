"""Tests for worktree operations."""

import pytest
import pytest_asyncio
from command_center.db import Database
from command_center.projects import ProjectStore
from command_center.worktrees import WorktreeStore
from command_center.models import Project, Worktree


@pytest_asyncio.fixture
async def stores(tmp_path):
    db = Database(tmp_path / "test.db")
    await db.initialize()
    return ProjectStore(db), WorktreeStore(db)


@pytest_asyncio.fixture
async def project(stores):
    pstore, _ = stores
    return await pstore.create(
        Project(name="test-project", repo_url="", local_path="/tmp/test")
    )


@pytest.mark.asyncio
async def test_create_worktree(stores, project):
    """Creating a worktree returns it with an id."""
    _, wstore = stores
    wt = await wstore.create(
        Worktree(
            project_id=project.id,
            name="feature-x",
            path="/tmp/test/feature-x",
            branch="feature-x",
            purpose="Testing feature X",
            agent_name="hermes",
        )
    )
    assert wt.id is not None
    assert wt.project_id == project.id
    assert wt.name == "feature-x"
    assert wt.status == "active"


@pytest.mark.asyncio
async def test_list_worktrees_by_project(stores, project):
    """list_by_project returns worktrees for that project only."""
    _, wstore = stores
    await wstore.create(
        Worktree(
            project_id=project.id,
            name="wt-1",
            path="/tmp/test/wt-1",
            branch="wt-1",
        )
    )
    await wstore.create(
        Worktree(
            project_id=project.id,
            name="wt-2",
            path="/tmp/test/wt-2",
            branch="wt-2",
        )
    )
    wts = await wstore.list_by_project(project.id)
    assert len(wts) == 2
    assert {w.name for w in wts} == {"wt-1", "wt-2"}


@pytest.mark.asyncio
async def test_delete_worktree(stores, project):
    """Deleting a worktree removes it from the project."""
    _, wstore = stores
    wt = await wstore.create(
        Worktree(
            project_id=project.id,
            name="to-delete",
            path="/tmp/test/to-delete",
            branch="to-delete",
        )
    )
    await wstore.delete(wt.id)
    remaining = await wstore.list_by_project(project.id)
    assert len(remaining) == 0
