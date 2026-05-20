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


# ── New methods for interrupt worktrees ───────────────────────────────────


@pytest.mark.asyncio
async def test_get_active_for_project_returns_most_recent(stores, project):
    """get_active_for_project returns the most recent active worktree."""
    _, wstore = stores
    await wstore.create(
        Worktree(
            project_id=project.id,
            name="interrupt-old",
            path="/tmp/test-interrupt-old",
            branch="cc/interrupt-20260520-170000",
            purpose="old fix",
        )
    )
    newest = await wstore.create(
        Worktree(
            project_id=project.id,
            name="interrupt-new",
            path="/tmp/test-interrupt-new",
            branch="cc/interrupt-20260520-180000",
            purpose="new fix",
        )
    )
    # Also create a merged worktree — should be skipped
    merged = await wstore.create(
        Worktree(
            project_id=project.id,
            name="interrupt-merged",
            path="/tmp/test-interrupt-merged",
            branch="cc/interrupt-20260520-160000",
            purpose="merged fix",
        )
    )
    await wstore.update_status(merged.id, "merged")

    active = await wstore.get_active_for_project(project.id)
    assert active is not None
    assert active.id == newest.id
    assert active.name == "interrupt-new"


@pytest.mark.asyncio
async def test_get_active_for_project_returns_none_when_no_active(stores, project):
    """get_active_for_project returns None when all worktrees are merged/abandoned."""
    _, wstore = stores
    # No worktrees at all
    assert await wstore.get_active_for_project(project.id) is None

    # Only non-active worktrees
    wt = await wstore.create(
        Worktree(
            project_id=project.id,
            name="interrupt-done",
            path="/tmp/test-done",
            branch="cc/interrupt-20260520-170000",
        )
    )
    await wstore.update_status(wt.id, "merged")
    assert await wstore.get_active_for_project(project.id) is None


@pytest.mark.asyncio
async def test_update_status_changes_worktree_status(stores, project):
    """update_status persists the status change."""
    _, wstore = stores
    wt = await wstore.create(
        Worktree(
            project_id=project.id,
            name="interrupt-test",
            path="/tmp/test-status",
            branch="cc/interrupt-20260520-170000",
        )
    )
    assert wt.status == "active"

    await wstore.update_status(wt.id, "merged")
    updated = await wstore.get_by_id(wt.id)
    assert updated is not None
    assert updated.status == "merged"

    await wstore.update_status(wt.id, "abandoned")
    updated = await wstore.get_by_id(wt.id)
    assert updated is not None
    assert updated.status == "abandoned"


@pytest.mark.asyncio
async def test_list_all_returns_all_worktrees(stores, project):
    """list_all returns worktrees across all projects, most recent first."""
    pstore, wstore = stores
    project2 = await pstore.create(
        Project(name="project-2", local_path="/tmp/p2")
    )
    wt1 = await wstore.create(
        Worktree(
            project_id=project.id,
            name="wt-a",
            path="/tmp/test/wt-a",
            branch="branch-a",
        )
    )
    wt2 = await wstore.create(
        Worktree(
            project_id=project2.id,
            name="wt-b",
            path="/tmp/p2/wt-b",
            branch="branch-b",
        )
    )

    all_wts = await wstore.list_all()
    assert len(all_wts) >= 2
    # Most recent first
    assert all_wts[0].id == wt2.id


@pytest.mark.asyncio
async def test_list_all_with_status_filter(stores, project):
    """list_all filters by status."""
    _, wstore = stores
    active_wt = await wstore.create(
        Worktree(
            project_id=project.id,
            name="active-wt",
            path="/tmp/test/active",
            branch="active-br",
            purpose="active one",
        )
    )
    merged_wt = await wstore.create(
        Worktree(
            project_id=project.id,
            name="merged-wt",
            path="/tmp/test/merged",
            branch="merged-br",
        )
    )
    await wstore.update_status(merged_wt.id, "merged")

    # Filter active only
    active = await wstore.list_all(status="active")
    assert len(active) == 1
    assert active[0].id == active_wt.id

    # Filter merged only
    merged = await wstore.list_all(status="merged")
    assert len(merged) == 1
    assert merged[0].id == merged_wt.id


@pytest.mark.asyncio
async def test_find_by_path_returns_worktree_when_cwd_matches(stores, project):
    """find_by_path returns the worktree whose path is a prefix of cwd."""
    _, wstore = stores
    wt = await wstore.create(
        Worktree(
            project_id=project.id,
            name="interrupt-x",
            path="/tmp/test-interrupt-x",
            branch="cc/interrupt-20260520-170000",
            purpose="test path match",
        )
    )
    # Exact match
    found = await wstore.find_by_path("/tmp/test-interrupt-x")
    assert found is not None
    assert found.id == wt.id

    # Subdirectory match
    found = await wstore.find_by_path("/tmp/test-interrupt-x/sub/dir")
    assert found is not None
    assert found.id == wt.id

    # No match
    found = await wstore.find_by_path("/tmp/other-path")
    assert found is None


@pytest.mark.asyncio
async def test_find_by_path_skips_non_active_worktrees(stores, project):
    """find_by_path ignores merged or abandoned worktrees."""
    _, wstore = stores
    wt = await wstore.create(
        Worktree(
            project_id=project.id,
            name="interrupt-old",
            path="/tmp/test-interrupt-old",
            branch="cc/interrupt-20260520-160000",
        )
    )
    await wstore.update_status(wt.id, "merged")
    # Path exists but worktree is merged — should not match
    found = await wstore.find_by_path("/tmp/test-interrupt-old")
    assert found is None
