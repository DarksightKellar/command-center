"""Tests for project CRUD operations."""

import pytest
import pytest_asyncio
from command_center.db import Database
from command_center.projects import ProjectStore
from command_center.models import Project


@pytest_asyncio.fixture
async def store(tmp_path):
    db = Database(tmp_path / "test.db")
    await db.initialize()
    return ProjectStore(db)


@pytest.mark.asyncio
async def test_create_project(store):
    """Creating a project returns it with an id and defaults."""
    p = await store.create(
        Project(
            name="test-repo",
            repo_url="https://github.com/user/test",
            local_path="/tmp/test",
            description="A test project",
        )
    )
    assert p.id is not None
    assert p.name == "test-repo"
    assert p.status == "active"
    assert p.created_at is not None


@pytest.mark.asyncio
async def test_list_all_projects(store):
    """list_all returns all projects ordered by most recent first."""
    await store.create(
        Project(name="first", repo_url="", local_path="/tmp/first")
    )
    await store.create(
        Project(name="second", repo_url="", local_path="/tmp/second")
    )
    projects = await store.list_all()
    assert len(projects) == 2
    assert projects[0].name == "second"  # most recent first


@pytest.mark.asyncio
async def test_get_project_by_id(store):
    """get_by_id retrieves the correct project."""
    created = await store.create(
        Project(name="find-me", repo_url="", local_path="/tmp/find-me")
    )
    found = await store.get_by_id(created.id)
    assert found is not None
    assert found.name == "find-me"


@pytest.mark.asyncio
async def test_update_project_status(store):
    """update_status changes the project status."""
    created = await store.create(
        Project(name="status-test", repo_url="", local_path="/tmp/status")
    )
    await store.update_status(created.id, "archived")
    updated = await store.get_by_id(created.id)
    assert updated.status == "archived"


@pytest.mark.asyncio
async def test_get_by_id_returns_none_for_missing(store):
    """get_by_id returns None when no project matches."""
    result = await store.get_by_id(999)
    assert result is None


@pytest.mark.asyncio
async def test_kanban_board_slug_field(store):
    """Project can store an optional kanban_board_slug."""
    p = await store.create(
        Project(
            name="has-board",
            repo_url="",
            local_path="/tmp/has-board",
            kanban_board_slug="my-board",
        )
    )
    assert p.kanban_board_slug == "my-board"

    # Retrieve and verify
    found = await store.get_by_id(p.id)
    assert found.kanban_board_slug == "my-board"


@pytest.mark.asyncio
async def test_kanban_board_slug_defaults_to_none(store):
    """Projects without a board slug have it as None."""
    p = await store.create(
        Project(name="no-board", repo_url="", local_path="/tmp/no-board")
    )
    assert p.kanban_board_slug is None


@pytest.mark.asyncio
async def test_update_project_fields(store):
    """update() changes all editable fields on a project."""
    p = await store.create(
        Project(name="original", repo_url="old", local_path="/tmp/old", description="old desc")
    )

    updated = await store.update(p.id, Project(
        name="renamed",
        repo_url="https://new.url",
        local_path="/tmp/new-path",
        description="new desc",
        status="archived",
        kanban_board_slug="new-board",
    ))

    assert updated.name == "renamed"
    assert updated.repo_url == "https://new.url"
    assert updated.local_path == "/tmp/new-path"
    assert updated.description == "new desc"
    assert updated.status == "archived"
    assert updated.kanban_board_slug == "new-board"

    # Verify persistence
    refetched = await store.get_by_id(p.id)
    assert refetched.name == "renamed"


# ── Project Hidden ────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_set_hidden_flags_project(store):
    """set_hidden marks a project as hidden."""
    p = await store.create(
        Project(name="to-hide", repo_url="", local_path="/tmp/to-hide")
    )
    result = await store.set_hidden(p.id, True)
    assert result is True
    assert await store.is_hidden(p.id) is True


@pytest.mark.asyncio
async def test_set_hidden_can_unhide(store):
    """set_hidden can clear the hidden flag."""
    p = await store.create(
        Project(name="toggle", repo_url="", local_path="/tmp/toggle")
    )
    await store.set_hidden(p.id, True)
    assert await store.is_hidden(p.id) is True

    await store.set_hidden(p.id, False)
    assert await store.is_hidden(p.id) is False


@pytest.mark.asyncio
async def test_is_hidden_defaults_to_false(store):
    """Projects are not hidden by default."""
    p = await store.create(
        Project(name="default-visible", repo_url="", local_path="/tmp/visible")
    )
    assert await store.is_hidden(p.id) is False


@pytest.mark.asyncio
async def test_list_visible_excludes_hidden(store):
    """list_visible returns only non-hidden projects."""
    visible = await store.create(
        Project(name="visible", repo_url="", local_path="/tmp/visible")
    )
    hidden = await store.create(
        Project(name="hidden-one", repo_url="", local_path="/tmp/hidden")
    )
    await store.set_hidden(hidden.id, True)

    projects = await store.list_visible()
    names = [p.name for p in projects]
    assert "visible" in names
    assert "hidden-one" not in names


@pytest.mark.asyncio
async def test_list_visible_includes_unset(store):
    """Projects with no hidden row are treated as visible."""
    p = await store.create(
        Project(name="fresh", repo_url="", local_path="/tmp/fresh")
    )
    projects = await store.list_visible()
    names = [p.name for p in projects]
    assert "fresh" in names
