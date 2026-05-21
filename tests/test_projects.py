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


# ── has_running_tasks ────────────────────────────────────────────────────

import sqlite3
from command_center.projects import has_running_tasks


def _make_kanban_db(db_path, tasks):
    """Helper: create a kanban SQLite DB with the given task rows."""
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        "CREATE TABLE IF NOT EXISTS tasks ("
        "id TEXT PRIMARY KEY, title TEXT, status TEXT, assignee TEXT, "
        "workspace_kind TEXT, workspace_path TEXT, body TEXT, "
        "created_at INTEGER"
        ")"
    )
    for t in tasks:
        conn.execute(
            "INSERT INTO tasks (id, title, status, assignee) VALUES (?, ?, ?, ?)",
            (t["id"], t.get("title", ""), t["status"], t.get("assignee", "")),
        )
    conn.commit()
    conn.close()


def test_has_running_tasks_no_board_slug(tmp_path):
    """None slug returns False."""
    assert has_running_tasks(None) is False


def test_has_running_tasks_board_not_found(tmp_path):
    """Non-existent board returns False."""
    assert has_running_tasks("nonexistent-board") is False


def test_has_running_tasks_no_running_tasks(tmp_path):
    """Board exists but has no running tasks."""
    board_dir = tmp_path / "boards" / "test-board"
    board_dir.mkdir(parents=True)
    db_path = board_dir / "kanban.db"
    _make_kanban_db(db_path, [
        {"id": "t_1", "title": "done task", "status": "done"},
        {"id": "t_2", "title": "todo task", "status": "todo"},
        {"id": "t_3", "title": "blocked task", "status": "blocked"},
    ])

    # Patch the kanban home path to use tmp_path
    import command_center.projects as mod
    orig = mod._KANBAN_HOME
    mod._KANBAN_HOME = tmp_path
    try:
        assert has_running_tasks("test-board") is False
    finally:
        mod._KANBAN_HOME = orig


def test_has_running_tasks_one_running(tmp_path):
    """Board with one running task returns True."""
    board_dir = tmp_path / "boards" / "test-board"
    board_dir.mkdir(parents=True)
    db_path = board_dir / "kanban.db"
    _make_kanban_db(db_path, [
        {"id": "t_1", "title": "running task", "status": "running"},
        {"id": "t_2", "title": "todo task", "status": "todo"},
    ])

    import command_center.projects as mod
    orig = mod._KANBAN_HOME
    mod._KANBAN_HOME = tmp_path
    try:
        assert has_running_tasks("test-board") is True
    finally:
        mod._KANBAN_HOME = orig


def test_has_running_tasks_mixed_states(tmp_path):
    """Board with running, blocked, ready, and todo returns True."""
    board_dir = tmp_path / "boards" / "test-board"
    board_dir.mkdir(parents=True)
    db_path = board_dir / "kanban.db"
    _make_kanban_db(db_path, [
        {"id": "t_1", "title": "ready", "status": "ready"},
        {"id": "t_2", "title": "running", "status": "running"},
        {"id": "t_3", "title": "blocked", "status": "blocked"},
        {"id": "t_4", "title": "done", "status": "done"},
    ])

    import command_center.projects as mod
    orig = mod._KANBAN_HOME
    mod._KANBAN_HOME = tmp_path
    try:
        assert has_running_tasks("test-board") is True
    finally:
        mod._KANBAN_HOME = orig


def test_has_running_tasks_only_done_and_archived(tmp_path):
    """Board with only done/archived tasks returns False."""
    board_dir = tmp_path / "boards" / "test-board"
    board_dir.mkdir(parents=True)
    db_path = board_dir / "kanban.db"
    _make_kanban_db(db_path, [
        {"id": "t_1", "title": "done", "status": "done"},
        {"id": "t_2", "title": "archived", "status": "archived"},
    ])

    import command_center.projects as mod
    orig = mod._KANBAN_HOME
    mod._KANBAN_HOME = tmp_path
    try:
        assert has_running_tasks("test-board") is False
    finally:
        mod._KANBAN_HOME = orig


# ── Project.has_running_tasks() model method ─────────────────────────────


def test_project_has_running_tasks_method_true(tmp_path):
    """Project.has_running_tasks() returns True when board has running tasks."""
    board_dir = tmp_path / "boards" / "test-board"
    board_dir.mkdir(parents=True)
    _make_kanban_db(board_dir / "kanban.db", [
        {"id": "t_1", "title": "running task", "status": "running"},
    ])

    import command_center.projects as mod
    orig = mod._KANBAN_HOME
    mod._KANBAN_HOME = tmp_path
    try:
        p = Project(name="test", local_path="/tmp", kanban_board_slug="test-board")
        assert p.has_running_tasks() is True
    finally:
        mod._KANBAN_HOME = orig


def test_project_has_running_tasks_method_false(tmp_path):
    """Project.has_running_tasks() returns False when board has no running tasks."""
    board_dir = tmp_path / "boards" / "test-board"
    board_dir.mkdir(parents=True)
    _make_kanban_db(board_dir / "kanban.db", [
        {"id": "t_1", "title": "done task", "status": "done"},
    ])

    import command_center.projects as mod
    orig = mod._KANBAN_HOME
    mod._KANBAN_HOME = tmp_path
    try:
        p = Project(name="test", local_path="/tmp", kanban_board_slug="test-board")
        assert p.has_running_tasks() is False
    finally:
        mod._KANBAN_HOME = orig


def test_project_has_running_tasks_method_no_board(tmp_path):
    """Project.has_running_tasks() returns False when kanban_board_slug is None."""
    p = Project(name="test", local_path="/tmp", kanban_board_slug=None)
    assert p.has_running_tasks() is False


# ── has_running_tasks_batch ──────────────────────────────────────────────

from command_center.projects import has_running_tasks_batch


def test_has_running_tasks_batch_single_board(tmp_path):
    """Batch returns correct mapping for projects sharing one board."""
    board_dir = tmp_path / "boards" / "test-board"
    board_dir.mkdir(parents=True)
    _make_kanban_db(board_dir / "kanban.db", [
        {"id": "t_1", "title": "running", "status": "running"},
    ])

    import command_center.projects as mod
    orig = mod._KANBAN_HOME
    mod._KANBAN_HOME = tmp_path
    try:
        p1 = Project(name="a", local_path="/tmp", kanban_board_slug="test-board")
        p2 = Project(name="b", local_path="/tmp", kanban_board_slug="test-board")
        result = has_running_tasks_batch([p1, p2])
        assert result == {"test-board": True}
    finally:
        mod._KANBAN_HOME = orig


def test_has_running_tasks_batch_mixed_boards(tmp_path):
    """Batch returns correct mapping for projects on different boards."""
    board_a = tmp_path / "boards" / "board-a"
    board_b = tmp_path / "boards" / "board-b"
    board_a.mkdir(parents=True)
    board_b.mkdir(parents=True)
    _make_kanban_db(board_a / "kanban.db", [
        {"id": "t_1", "title": "running", "status": "running"},
    ])
    _make_kanban_db(board_b / "kanban.db", [
        {"id": "t_2", "title": "done", "status": "done"},
    ])

    import command_center.projects as mod
    orig = mod._KANBAN_HOME
    mod._KANBAN_HOME = tmp_path
    try:
        p_a = Project(name="a", local_path="/tmp", kanban_board_slug="board-a")
        p_b = Project(name="b", local_path="/tmp", kanban_board_slug="board-b")
        result = has_running_tasks_batch([p_a, p_b])
        assert result == {"board-a": True, "board-b": False}
    finally:
        mod._KANBAN_HOME = orig


def test_has_running_tasks_batch_includes_none_slug(tmp_path):
    """Batch handles projects with None board slug."""
    p = Project(name="no-board", local_path="/tmp", kanban_board_slug=None)
    result = has_running_tasks_batch([p])
    assert result == {None: False}


def test_has_running_tasks_batch_empty_list(tmp_path):
    """Batch returns empty dict for empty project list."""
    result = has_running_tasks_batch([])
    assert result == {}
