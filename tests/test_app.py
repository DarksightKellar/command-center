"""Integration tests for the FastAPI application."""

import subprocess
from pathlib import Path

import pytest
import pytest_asyncio
from httpx import AsyncClient, ASGITransport
from command_center.app import create_app
from command_center.db import Database
from command_center.models import Project
from command_center.projects import ProjectStore


@pytest_asyncio.fixture
async def client(tmp_path):
    db = Database(tmp_path / "test.db")
    await db.initialize()
    app = create_app(db)
    # Trigger lifespan startup explicitly for testing
    async with app.router.lifespan_context(app):
        pass
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


@pytest_asyncio.fixture
async def client_with_project(tmp_path):
    """Client that already has one project in the database."""
    db = Database(tmp_path / "test.db")
    await db.initialize()
    pstore = ProjectStore(db)
    await pstore.create(
        Project(
            name="test-project",
            repo_url="https://github.com/user/test",
            local_path="/tmp/test",
            description="A test project",
        )
    )
    app = create_app(db)
    async with app.router.lifespan_context(app):
        pass
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


# ── Dashboard ────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_dashboard_loads(client):
    """The home page returns 200 and contains the app title."""
    resp = await client.get("/")
    assert resp.status_code == 200
    assert "Command Center" in resp.text


@pytest.mark.asyncio
async def test_dashboard_shows_self_registered_project(client):
    """Dashboard shows the self-registered command-center project."""
    resp = await client.get("/")
    assert resp.status_code == 200
    # The lifespan auto-registers command-center
    assert "command-center" in resp.text.lower()
    assert "project tracking dashboard" in resp.text.lower()


@pytest.mark.asyncio
async def test_rate_limiter_blocks_after_100_requests_per_minute(client):
    """The app allows 100 requests/min per IP and blocks the 101st."""
    for _ in range(100):
        resp = await client.get("/api/inbox/count")
        assert resp.status_code == 200

    blocked = await client.get("/api/inbox/count")
    assert blocked.status_code == 429


@pytest.mark.asyncio
async def test_dashboard_has_htmx_refresh_button_and_partial_route(client_with_project):
    """Dashboard supports HTMX project-list refresh without full page reload."""
    dashboard = await client_with_project.get("/")
    assert dashboard.status_code == 200
    assert 'hx-get="/projects/partial/list"' in dashboard.text
    assert 'hx-target="#project-list"' in dashboard.text
    assert 'hx-swap="innerHTML"' in dashboard.text

    partial = await client_with_project.get("/projects/partial/list")
    assert partial.status_code == 200
    assert "project-grid" in partial.text
    assert "test-project" in partial.text
    assert "<html" not in partial.text.lower()


@pytest.mark.asyncio
async def test_toggle_button_has_semantic_state_attributes(client_with_project):
    """Dashboard toggle button exposes semantic toggle state attributes."""
    resp = await client_with_project.get("/")
    assert resp.status_code == 200

    assert 'data-toggle-target="add-project-form"' in resp.text
    assert 'aria-controls="add-project-form"' in resp.text
    assert 'aria-pressed="false"' in resp.text


@pytest.mark.asyncio
async def test_toggle_buttons_have_semantic_state_attributes(client_with_project):
    """All audited project-detail toggles expose semantic state attributes."""
    # Seed an unread agent message so the Reply toggle is present.
    await client_with_project.post(
        "/projects/1/messages",
        data={
            "sender_type": "agent",
            "agent_name": "builder",
            "content": "Need your reply.",
        },
    )

    resp = await client_with_project.get("/projects/1")
    assert resp.status_code == 200

    expected_targets = [
        "edit-board-form",
        "add-worktree-form",
        "new-message-form",
        "reply-form-1",
    ]
    for target_id in expected_targets:
        assert f'data-toggle-target="{target_id}"' in resp.text
        assert f'aria-controls="{target_id}"' in resp.text

    # One default false state per audited project-detail toggle.
    assert resp.text.count('aria-pressed="false"') >= len(expected_targets)


# ── Create Project ───────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_create_project(client):
    """POST /projects creates a project and redirects to its detail page."""
    resp = await client.post(
        "/projects",
        data={
            "name": "new-project",
            "repo_url": "",
            "local_path": "/tmp/new",
            "description": "Fresh project",
        },
        follow_redirects=False,
    )
    assert resp.status_code in (302, 303)
    assert "/projects/" in resp.headers["location"]


# ── Project Detail ───────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_project_detail_page(client_with_project):
    """GET /projects/{id} shows project info."""
    resp = await client_with_project.get("/projects/1")
    assert resp.status_code == 200
    assert "test-project" in resp.text
    assert "A test project" in resp.text


@pytest.mark.asyncio
async def test_project_detail_404(client):
    """GET /projects/{id} returns 404 for missing project."""
    resp = await client.get("/projects/999")
    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_project_detail_shows_worktree_section(client_with_project):
    """Project detail page has a worktree section."""
    resp = await client_with_project.get("/projects/1")
    assert resp.status_code == 200
    assert "Worktrees" in resp.text


@pytest.mark.asyncio
async def test_project_detail_shows_messages_section(client_with_project):
    """Project detail page has a messages section."""
    resp = await client_with_project.get("/projects/1")
    assert resp.status_code == 200
    assert "Messages" in resp.text


# ── Create Worktree ──────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_create_worktree_route(client_with_project):
    """POST /projects/{id}/worktrees creates a worktree."""
    resp = await client_with_project.post(
        "/projects/1/worktrees",
        data={
            "name": "feature-x",
            "branch": "feature-x",
            "purpose": "Testing feature X",
            "agent_name": "hermes",
        },
        follow_redirects=False,
    )
    assert resp.status_code in (302, 303)
    assert "/projects/1" in resp.headers["location"]


# ── Delete Worktree ──────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_delete_worktree_route(client_with_project):
    """POST /projects/{id}/worktrees/{wt_id}/delete deletes a worktree."""
    # Create first
    await client_with_project.post(
        "/projects/1/worktrees",
        data={
            "name": "to-delete",
            "branch": "to-delete",
            "purpose": "",
            "agent_name": "",
        },
    )
    resp = await client_with_project.post(
        "/projects/1/worktrees/1/delete", follow_redirects=False
    )
    assert resp.status_code in (302, 303)


# ── Messages ─────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_post_message(client_with_project):
    """POST /projects/{id}/messages creates a message."""
    resp = await client_with_project.post(
        "/projects/1/messages",
        data={
            "sender_type": "user",
            "agent_name": "",
            "content": "Hello, agent!",
        },
        follow_redirects=False,
    )
    assert resp.status_code in (302, 303)
    assert "/projects/1" in resp.headers["location"]


@pytest.mark.asyncio
async def test_reply_to_message(client_with_project):
    """POST /messages/{id}/reply creates a threaded reply."""
    # Create parent message first
    await client_with_project.post(
        "/projects/1/messages",
        data={
            "sender_type": "agent",
            "agent_name": "builder",
            "content": "Need help with config.",
        },
    )
    resp = await client_with_project.post(
        "/messages/1/reply",
        data={
            "sender_type": "user",
            "content": "Set API_KEY in .env.",
        },
        follow_redirects=False,
    )
    assert resp.status_code in (302, 303)


@pytest.mark.asyncio
async def test_thread_delete_control_uses_single_confirmation_step(client_with_project):
    """Thread delete should not use browser confirm() alert before showing confirm button."""
    await client_with_project.post(
        "/projects/1/messages",
        data={
            "sender_type": "agent",
            "agent_name": "builder",
            "content": "Please delete this thread.",
        },
    )

    resp = await client_with_project.get("/projects/1")
    assert resp.status_code == 200
    assert "Delete entire thread?" not in resp.text
    assert "confirm('Delete entire thread?')" not in resp.text


@pytest.mark.asyncio
async def test_mark_message_read(client_with_project):
    """POST /messages/{id}/read marks a message as read."""
    await client_with_project.post(
        "/projects/1/messages",
        data={
            "sender_type": "agent",
            "agent_name": "builder",
            "content": "I'm blocked.",
        },
    )
    resp = await client_with_project.post("/messages/1/read")
    assert resp.status_code == 200


# ── Inbox ────────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_inbox_page_loads(client_with_project):
    """GET /inbox renders the inbox page."""
    await client_with_project.post(
        "/projects/1/messages",
        data={
            "sender_type": "agent",
            "agent_name": "builder",
            "content": "Blocked on setup.",
        },
    )
    resp = await client_with_project.get("/inbox")
    assert resp.status_code == 200
    assert "Blocked on setup" in resp.text
    assert "Inbox" in resp.text


# ── Self-Registration ────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_self_registration_adds_only_once(client):
    """Self-registration happens on startup and doesn't duplicate."""
    # Refresh the page; still only one command-center project
    resp = await client.get("/")
    assert resp.status_code == 200
    # Verify command-center appears (in nav title + project card)
    # Should appear more than once but not duplicated
    count = resp.text.lower().count("command-center")
    assert count >= 2, f"Expected at least 2 occurrences, got {count}"
    # Should not appear an excessive number of times (no duplicates)
    assert count <= 5, f"Too many occurrences: {count}"


@pytest_asyncio.fixture
async def client_with_git_repo(tmp_path: Path):
    """Client with a project backed by a real git repo and feature worktree."""
    db = Database(tmp_path / "test.db")
    await db.initialize()

    repo_dir = tmp_path / "repo"
    repo_dir.mkdir()
    subprocess.run(["git", "init", "-b", "master"], cwd=repo_dir, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo_dir, check=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=repo_dir, check=True)

    (repo_dir / "README.md").write_text("hello\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=repo_dir, check=True)
    subprocess.run(["git", "commit", "-m", "initial"], cwd=repo_dir, check=True)

    feature_wt = tmp_path / "feature-wt"
    subprocess.run(
        ["git", "worktree", "add", "-b", "feature/one", str(feature_wt), "master"],
        cwd=repo_dir,
        check=True,
    )
    (feature_wt / "feature.txt").write_text("feature\n", encoding="utf-8")
    subprocess.run(["git", "add", "feature.txt"], cwd=feature_wt, check=True)
    subprocess.run(["git", "commit", "-m", "feature commit"], cwd=feature_wt, check=True)

    pstore = ProjectStore(db)
    await pstore.create(
        Project(
            name="git-project",
            repo_url="",
            local_path=str(repo_dir),
            description="git-backed project",
        )
    )

    app = create_app(db)
    async with app.router.lifespan_context(app):
        pass
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


@pytest.mark.asyncio
async def test_project_detail_shows_merge_action_for_needs_merge_branch(client_with_git_repo):
    """Pending work with needs merge status should expose a merge action."""
    resp = await client_with_git_repo.get("/projects/1")
    assert resp.status_code == 200
    assert "needs merge" in resp.text
    assert '/projects/1/branches/feature/one/merge' in resp.text


@pytest.mark.asyncio
async def test_merge_branch_route_merges_and_cleans_up_worktree(client_with_git_repo):
    """Merging from Command Center removes the corresponding feature worktree."""
    merge_resp = await client_with_git_repo.post(
        "/projects/1/branches/feature/one/merge", follow_redirects=False
    )
    assert merge_resp.status_code in (302, 303)

    detail = await client_with_git_repo.get("/projects/1")
    assert detail.status_code == 200
    assert "feature/one" not in detail.text
    assert "needs merge" not in detail.text
