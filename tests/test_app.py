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
    assert 'hx-get="/projects/partial/list?show=visible"' in dashboard.text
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


@pytest.mark.asyncio
async def test_merge_nonexistent_branch_shows_error(client_with_git_repo):
    """Merging a branch that doesn't exist redirects with an error message."""
    merge_resp = await client_with_git_repo.post(
        "/projects/1/branches/nope/merge", follow_redirects=False
    )
    # Should redirect (303) back to project page with error
    assert merge_resp.status_code == 303
    location = merge_resp.headers["location"]
    assert "merge_error=" in location

    # Following redirect shows error banner on project page
    detail = await client_with_git_repo.get(location)
    assert detail.status_code == 200
    assert "nope" in detail.text
    assert "flash-error" in detail.text
    assert "check failed" in detail.text.lower()


@pytest.mark.asyncio
async def test_merge_dirty_working_tree_shows_error(client_with_git_repo):
    """Merging with uncommitted changes on master shows a dirty-tree error."""
    # Create a second feature branch after the first merge test,
    # dirty master, then attempt merge

    # Create feature/two
    # Find the repo path from the existing project
    detail = await client_with_git_repo.get("/projects/1")
    import re
    match = re.search(r'<code>([^<]+)</code>', detail.text)
    assert match is not None, "Could not determine repo path from project page"
    repo_path = Path(match.group(1))

    # Create a clean second branch
    feature2_wt = repo_path.parent / "feature-wt2"
    subprocess.run(
        ["git", "worktree", "add", "-b", "feature/two", str(feature2_wt), "master"],
        cwd=repo_path, check=True,
    )
    (feature2_wt / "two.txt").write_text("two\n", encoding="utf-8")
    subprocess.run(["git", "add", "two.txt"], cwd=feature2_wt, check=True)
    subprocess.run(["git", "commit", "-m", "feature two"], cwd=feature2_wt, check=True)

    # Dirty master
    (repo_path / "README.md").write_text("modified\n", encoding="utf-8")

    # Try to merge — should fail with dirty tree error
    merge_resp = await client_with_git_repo.post(
        "/projects/1/branches/feature/two/merge", follow_redirects=False
    )
    assert merge_resp.status_code == 303
    location = merge_resp.headers["location"]
    assert "merge_error=" in location

    detail = await client_with_git_repo.get(location)
    assert detail.status_code == 200
    assert "dirty" in detail.text.lower()
    assert "flash-error" in detail.text

    # Cleanup
    subprocess.run(["git", "checkout", "--", "README.md"], cwd=repo_path, check=True)
    subprocess.run(["git", "worktree", "remove", str(feature2_wt), "--force"], cwd=repo_path, check=True)
    subprocess.run(["git", "branch", "-D", "feature/two"], cwd=repo_path, check=True)


# ── Pull from origin after merge ────────────────────────────────────────────


@pytest_asyncio.fixture
async def client_with_git_repo_and_remote(tmp_path: Path):
    """Client with a project backed by a git repo with an origin remote.

    The remote is a bare repo in the same tmpdir, simulating a real remote.
    """
    db = Database(tmp_path / "test.db")
    await db.initialize()

    # Bare "remote" repo
    remote_dir = tmp_path / "remote.git"
    remote_dir.mkdir()
    subprocess.run(["git", "init", "--bare", "-b", "master"], cwd=remote_dir, check=True)

    # Local repo cloned from the bare remote
    repo_dir = tmp_path / "repo"
    subprocess.run(
        ["git", "clone", str(remote_dir), str(repo_dir)],
        cwd=tmp_path, check=True,
    )
    subprocess.run(
        ["git", "config", "user.email", "test@example.com"],
        cwd=repo_dir, check=True,
    )
    subprocess.run(
        ["git", "config", "user.name", "Test User"],
        cwd=repo_dir, check=True,
    )
    (repo_dir / "README.md").write_text("hello\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=repo_dir, check=True)
    subprocess.run(["git", "commit", "-m", "initial"], cwd=repo_dir, check=True)
    subprocess.run(["git", "push", "-u", "origin", "master"], cwd=repo_dir, check=True)

    # Create a feature branch and push it
    feature_wt = tmp_path / "feature-wt"
    subprocess.run(
        ["git", "worktree", "add", "-b", "feature/one", str(feature_wt), "master"],
        cwd=repo_dir, check=True,
    )
    (feature_wt / "feature.txt").write_text("feature\n", encoding="utf-8")
    subprocess.run(["git", "add", "feature.txt"], cwd=feature_wt, check=True)
    subprocess.run(["git", "commit", "-m", "feature commit"], cwd=feature_wt, check=True)

    pstore = ProjectStore(db)
    await pstore.create(
        Project(
            name="git-project",
            repo_url=str(remote_dir),
            local_path=str(repo_dir),
            description="git-backed project with remote",
        )
    )

    app = create_app(db)
    async with app.router.lifespan_context(app):
        pass
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


@pytest.mark.asyncio
async def test_merge_pulls_from_origin_after_local_merge(
    client_with_git_repo_and_remote,
):
    """Merge pulls from origin/master after local merge succeeds."""
    # The merge should succeed (branch is ahead, remote hasn't changed)
    merge_resp = await client_with_git_repo_and_remote.post(
        "/projects/1/branches/feature/one/merge", follow_redirects=False
    )
    assert merge_resp.status_code in (302, 303)


@pytest.mark.asyncio
async def test_merge_succeeds_with_no_remote(client_with_git_repo):
    """Merge succeeds when there's no origin remote (pull step is a no-op)."""
    merge_resp = await client_with_git_repo.post(
        "/projects/1/branches/feature/one/merge", follow_redirects=False
    )
    assert merge_resp.status_code in (302, 303)


@pytest.mark.asyncio
async def test_merge_pull_still_completes_with_fast_forward_remote(
    client_with_git_repo_and_remote, tmp_path,
):
    """Merge succeeds even when origin is ahead — pull fast-forwards."""
    # Push the feature branch so master on remote stays at initial
    # Then make a second commit to master on remote (simulating another worker)
    repo_dir = tmp_path / "repo"
    remote_dir = tmp_path / "remote.git"
    feature_wt = tmp_path / "feature-wt"

    # Merge feature into master first to get a common ancestor
    subprocess.run(
        ["git", "merge", "--no-ff", "feature/one"],
        cwd=repo_dir, check=True,
    )
    subprocess.run(["git", "push", "origin", "master"], cwd=repo_dir, check=True)

    # Now create another feature branch that branches from before the merge
    subprocess.run(
        ["git", "worktree", "add", "-b", "feature/two", str(tmp_path / "feature-wt2"), "master~1"],
        cwd=repo_dir, check=True,
    )
    (tmp_path / "feature-wt2" / "two.txt").write_text("two\n", encoding="utf-8")
    subprocess.run(["git", "add", "two.txt"], cwd=tmp_path / "feature-wt2", check=True)
    subprocess.run(["git", "commit", "-m", "feature two"], cwd=tmp_path / "feature-wt2", check=True)

    # Merge feature/two — local merge succeeds, pull from origin fast-forwards
    merge_resp = await client_with_git_repo_and_remote.post(
        "/projects/1/branches/feature/two/merge", follow_redirects=False
    )
    assert merge_resp.status_code in (302, 303)

    # Cleanup
    subprocess.run(["git", "worktree", "remove", str(tmp_path / "feature-wt2"), "--force"],
                   cwd=repo_dir, check=False)
    subprocess.run(["git", "branch", "-D", "feature/two"],
                   cwd=repo_dir, check=False)


# ── Interrupt Worktree API ────────────────────────────────────────────────────


@pytest_asyncio.fixture
async def client_with_git_project(tmp_path: Path):
    """Client with one project backed by a clean git repo (no existing worktrees)."""
    import subprocess

    db = Database(tmp_path / "test.db")
    await db.initialize()

    repo_dir = tmp_path / "repo"
    repo_dir.mkdir()
    subprocess.run(["git", "init", "-b", "master"], cwd=repo_dir, check=True)
    subprocess.run(
        ["git", "config", "user.email", "test@example.com"],
        cwd=repo_dir, check=True,
    )
    subprocess.run(
        ["git", "config", "user.name", "Test User"],
        cwd=repo_dir, check=True,
    )
    (repo_dir / "README.md").write_text("hello\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=repo_dir, check=True)
    subprocess.run(["git", "commit", "-m", "initial"], cwd=repo_dir, check=True)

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


# ── POST /api/projects/<name>/interrupt ───────────────────────────────────────


@pytest.mark.asyncio
async def test_interrupt_api_creates_worktree_and_returns_json(client_with_git_project):
    """POST /api/projects/git-project/interrupt creates a worktree and returns JSON."""
    resp = await client_with_git_project.post(
        "/api/projects/git-project/interrupt",
        json={"purpose": "fix login bug", "agent_name": "hermes-worker"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "active"
    assert data["branch"].startswith("cc/interrupt-")
    assert "path" in data
    assert data["worktree_id"] is not None

    # Worktree record exists in DB
    # Verify via the list endpoint
    list_resp = await client_with_git_project.get("/api/worktrees")
    assert list_resp.status_code == 200
    wts = list_resp.json()["worktrees"]
    assert len(wts) == 1
    assert wts[0]["status"] == "active"


@pytest.mark.asyncio
async def test_interrupt_api_project_not_found(client):
    """POST /api/projects/unknown/interrupt returns 404."""
    resp = await client.post(
        "/api/projects/unknown/interrupt",
        json={"purpose": "test"},
    )
    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_interrupt_api_dirty_main_branch_rejected(client_with_git_project, tmp_path):
    """POST interrupt when main branch has uncommitted changes returns 409."""
    # Look up the project's repo path
    import subprocess
    from pathlib import Path

    # Dirtify the repo: modify README.md
    repo_dir = tmp_path / "repo"
    (repo_dir / "README.md").write_text("dirty\n", encoding="utf-8")

    resp = await client_with_git_project.post(
        "/api/projects/git-project/interrupt",
        json={"purpose": "should fail"},
    )
    assert resp.status_code == 409
    assert "error" in resp.json()


@pytest.mark.asyncio
async def test_interrupt_api_branch_collision_retries(client_with_git_project, tmp_path):
    """Branch name collision retries with incremented timestamp."""
    import subprocess
    import time

    # Create many branches that would collide with current timestamp
    repo_dir = tmp_path / "repo"

    # Get current timestamp prefix
    timestamp = time.strftime("%Y%m%d-%H%M%S")

    # Create 3 branches with the same prefix but different suffixes
    for i in range(3):
        branch = f"cc/interrupt-{timestamp}-{i:03d}"
        subprocess.run(
            ["git", "branch", branch, "master"],
            cwd=repo_dir, check=True,
        )

    # This should still succeed by finding a unique suffix
    resp = await client_with_git_project.post(
        "/api/projects/git-project/interrupt",
        json={"purpose": "collision test"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["branch"].startswith("cc/interrupt-")


# ── POST /api/projects/<name>/resume ──────────────────────────────────────────


@pytest.mark.asyncio
async def test_resume_api_merges_and_cleans_up(client_with_git_project, tmp_path):
    """Full interrupt→resume cycle: create, commit, merge, cleanup."""
    import subprocess
    import json as _json

    # 1. Create interrupt
    interrupt_resp = await client_with_git_project.post(
        "/api/projects/git-project/interrupt",
        json={"purpose": "test resume", "agent_name": "test-agent"},
    )
    assert interrupt_resp.status_code == 200
    interrupt_data = interrupt_resp.json()
    wt_path = interrupt_data["path"]
    branch = interrupt_data["branch"]

    # 2. Make a commit in the worktree
    wt_dir = Path(wt_path)
    assert wt_dir.exists()
    (wt_dir / "feature.txt").write_text("new feature\n", encoding="utf-8")
    subprocess.run(
        ["git", "config", "user.email", "test@example.com"],
        cwd=wt_dir, check=True,
    )
    subprocess.run(
        ["git", "config", "user.name", "Test User"],
        cwd=wt_dir, check=True,
    )
    subprocess.run(["git", "add", "feature.txt"], cwd=wt_dir, check=True)
    subprocess.run(
        ["git", "commit", "-m", "feature from interrupt"],
        cwd=wt_dir, check=True,
    )

    # 3. Resume
    resume_resp = await client_with_git_project.post(
        "/api/projects/git-project/resume",
        json={},
    )
    assert resume_resp.status_code == 200
    resume_data = resume_resp.json()
    assert resume_data["merged"] is True
    assert resume_data["worktree_removed"] is True

    # 4. Worktree should be gone
    assert not wt_dir.exists()

    # 5. Verify merge in git log
    repo_dir = tmp_path / "repo"
    log = subprocess.run(
        ["git", "log", "master", "--format=%s"],
        capture_output=True, text=True, cwd=repo_dir, timeout=5,
    )
    assert "feature from interrupt" in log.stdout


@pytest.mark.asyncio
async def test_resume_api_no_active_interrupt(client_with_git_project):
    """Resume with no active interrupt returns 404."""
    resp = await client_with_git_project.post(
        "/api/projects/git-project/resume",
        json={},
    )
    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_resume_api_merge_conflict_returns_409(client_with_git_project, tmp_path):
    """Merge conflict on resume returns 409 and preserves worktree."""
    import subprocess

    # 1. Create interrupt
    interrupt_resp = await client_with_git_project.post(
        "/api/projects/git-project/interrupt",
        json={"purpose": "conflict test"},
    )
    assert interrupt_resp.status_code == 200
    interrupt_data = interrupt_resp.json()
    wt_path = interrupt_data["path"]

    # 2. Create conflicting changes: modify same file in master and worktree
    repo_dir = tmp_path / "repo"
    (repo_dir / "shared.txt").write_text("master version\n", encoding="utf-8")
    subprocess.run(["git", "add", "shared.txt"], cwd=repo_dir, check=True)
    subprocess.run(
        ["git", "commit", "-m", "master change"],
        cwd=repo_dir, check=True,
    )

    wt_dir = Path(wt_path)
    (wt_dir / "shared.txt").write_text("interrupt version\n", encoding="utf-8")
    subprocess.run(["git", "add", "shared.txt"], cwd=wt_dir, check=True)
    subprocess.run(
        ["git", "commit", "-m", "interrupt change"],
        cwd=wt_dir, check=True,
    )

    # 3. Resume — should get conflict
    resume_resp = await client_with_git_project.post(
        "/api/projects/git-project/resume",
        json={},
    )
    assert resume_resp.status_code == 409
    assert "error" in resume_resp.json()

    # 4. Worktree should still exist
    assert wt_dir.exists()

    # 5. Abort any in-progress merge
    subprocess.run(
        ["git", "merge", "--abort"],
        cwd=repo_dir, capture_output=True, timeout=5,
    )


# ── POST /api/worktrees/<id>/abandon ──────────────────────────────────────────


@pytest.mark.asyncio
async def test_abandon_api_discards_worktree(client_with_git_project, tmp_path):
    """Abandoning an interrupt discards the worktree and branch without merging."""
    import subprocess

    # 1. Create interrupt
    interrupt_resp = await client_with_git_project.post(
        "/api/projects/git-project/interrupt",
        json={"purpose": "to abandon"},
    )
    assert interrupt_resp.status_code == 200
    interrupt_data = interrupt_resp.json()
    wt_id = interrupt_data["worktree_id"]
    wt_path = interrupt_data["path"]
    branch = interrupt_data["branch"]

    # 2. Make a commit
    wt_dir = Path(wt_path)
    (wt_dir / "draft.txt").write_text("discard me\n", encoding="utf-8")
    subprocess.run(
        ["git", "config", "user.email", "test@example.com"],
        cwd=wt_dir, check=True,
    )
    subprocess.run(
        ["git", "config", "user.name", "Test User"],
        cwd=wt_dir, check=True,
    )
    subprocess.run(["git", "add", "draft.txt"], cwd=wt_dir, check=True)
    subprocess.run(
        ["git", "commit", "-m", "draft"],
        cwd=wt_dir, check=True,
    )

    # 3. Abandon
    abandon_resp = await client_with_git_project.post(
        f"/api/worktrees/{wt_id}/abandon",
        json={},
    )
    assert abandon_resp.status_code == 200
    data = abandon_resp.json()
    assert data["abandoned"] is True

    # 4. Worktree gone
    assert not wt_dir.exists()

    # 5. Branch gone
    repo_dir = tmp_path / "repo"
    branch_list = subprocess.run(
        ["git", "branch", "--format=%(refname:short)"],
        capture_output=True, text=True, cwd=repo_dir, timeout=5,
    )
    assert branch not in branch_list.stdout


@pytest.mark.asyncio
async def test_abandon_api_not_found(client):
    """Abandon with invalid worktree id returns 404."""
    resp = await client.post(
        "/api/worktrees/999/abandon",
        json={},
    )
    assert resp.status_code == 404


# ── GET /api/worktrees ────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_list_worktrees_api(client_with_git_project):
    """GET /api/worktrees returns all active worktrees by default."""
    # Create an interrupt
    await client_with_git_project.post(
        "/api/projects/git-project/interrupt",
        json={"purpose": "first"},
    )

    resp = await client_with_git_project.get("/api/worktrees")
    assert resp.status_code == 200
    data = resp.json()
    assert len(data["worktrees"]) == 1
    assert data["worktrees"][0]["status"] == "active"
    assert data["worktrees"][0]["project_name"] == "git-project"


@pytest.mark.asyncio
async def test_list_worktrees_api_with_status_filter(client_with_git_project):
    """GET /api/worktrees?status=active filters by status."""
    # Create an interrupt
    await client_with_git_project.post(
        "/api/projects/git-project/interrupt",
        json={"purpose": "active one"},
    )

    resp = await client_with_git_project.get("/api/worktrees?status=active")
    assert resp.status_code == 200
    data = resp.json()
    assert len(data["worktrees"]) == 1

    resp = await client_with_git_project.get("/api/worktrees?status=merged")
    assert resp.status_code == 200
    data = resp.json()
    assert len(data["worktrees"]) == 0


@pytest.mark.asyncio
async def test_list_worktrees_api_with_project_filter(client_with_git_project):
    """GET /api/worktrees?project=name filters by project."""
    await client_with_git_project.post(
        "/api/projects/git-project/interrupt",
        json={"purpose": "test"},
    )

    resp = await client_with_git_project.get("/api/worktrees?project=git-project")
    assert resp.status_code == 200
    assert len(resp.json()["worktrees"]) == 1

    resp = await client_with_git_project.get("/api/worktrees?project=other")
    assert resp.status_code == 200
    assert len(resp.json()["worktrees"]) == 0


# ── GET /api/worktrees/current ────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_worktree_status_api_inside_worktree(client_with_git_project):
    """GET /api/worktrees/current with cwd inside a worktree returns match."""
    # Create interrupt
    interrupt_resp = await client_with_git_project.post(
        "/api/projects/git-project/interrupt",
        json={"purpose": "status test"},
    )
    assert interrupt_resp.status_code == 200
    wt_path = interrupt_resp.json()["path"]

    resp = await client_with_git_project.get(
        f"/api/worktrees/current?path={wt_path}"
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["in_worktree"] is True
    assert data["worktree"] is not None
    assert data["worktree"]["status"] == "active"


@pytest.mark.asyncio
async def test_worktree_status_api_outside_worktree(client_with_git_project):
    """GET /api/worktrees/current with cwd outside returns no match."""
    resp = await client_with_git_project.get(
        "/api/worktrees/current?path=/tmp/not-a-worktree"
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["in_worktree"] is False
    assert data["worktree"] is None


# ── GET /api/projects/<name>/messages ────────────────────────────────────────


@pytest.mark.asyncio
async def test_project_messages_api_returns_messages(client_with_project, tmp_path):
    """GET /api/projects/<name>/messages returns messages for a project."""
    # Post a message first via the form endpoint
    resp = await client_with_project.post(
        "/projects/1/messages",
        data={
            "sender_type": "agent",
            "agent_name": "test-agent",
            "content": "Hello from test",
        },
    )
    assert resp.status_code == 303  # redirect

    # Now fetch via API
    resp = await client_with_project.get("/api/projects/test-project/messages")
    assert resp.status_code == 200
    data = resp.json()
    assert data["project_name"] == "test-project"
    assert len(data["messages"]) >= 1
    assert data["messages"][0]["content"] == "Hello from test"
    assert data["messages"][0]["agent_name"] == "test-agent"


@pytest.mark.asyncio
async def test_project_messages_api_project_not_found(client):
    """GET /api/projects/<name>/messages returns 404 for unknown project."""
    resp = await client.get("/api/projects/nonexistent/messages")
    assert resp.status_code == 404


# ── POST /api/projects/<name>/resume — uncommitted changes check ──────────────


@pytest.mark.asyncio
async def test_resume_api_rejects_uncommitted_changes(client_with_git_project, tmp_path):
    """Resume with uncommitted changes in the worktree returns 409."""
    import subprocess
    from pathlib import Path

    # 1. Create interrupt
    interrupt_resp = await client_with_git_project.post(
        "/api/projects/git-project/interrupt",
        json={"purpose": "dirty test"},
    )
    assert interrupt_resp.status_code == 200
    interrupt_data = interrupt_resp.json()
    wt_path = interrupt_data["path"]

    # 2. Make an uncommitted change (write file but DON'T commit)
    wt_dir = Path(wt_path)
    assert wt_dir.exists()
    (wt_dir / "dirty-file.txt").write_text("uncommitted\n", encoding="utf-8")

    # 3. Resume — should fail with 409 due to uncommitted changes
    resume_resp = await client_with_git_project.post(
        "/api/projects/git-project/resume",
        json={},
    )
    assert resume_resp.status_code == 409
    error_data = resume_resp.json()
    assert "error" in error_data
    assert "uncommitted" in error_data["error"].lower()

    # 4. Worktree should still exist (not cleaned up)
    assert wt_dir.exists()


# ── Messages API: delete endpoint ─────────────────────────────────────────────


@pytest.mark.asyncio
async def test_delete_message_api(client_with_project):
    """POST /messages/<id>/delete marks a message as deleted."""
    # Post a message first
    resp = await client_with_project.post(
        "/projects/1/messages",
        data={
            "sender_type": "agent",
            "agent_name": "test-agent",
            "content": "To be deleted",
        },
    )
    assert resp.status_code == 303

    # Find the message via the messages API
    resp = await client_with_project.get("/api/projects/test-project/messages")
    data = resp.json()
    assert len(data["messages"]) >= 1
    msg_id = data["messages"][0]["id"]

    # Delete it
    resp = await client_with_project.post(
        f"/messages/{msg_id}/delete",
        data={},
        follow_redirects=False,
    )
    assert resp.status_code in (200, 303)

    # Verify it's gone
    resp = await client_with_project.get("/api/projects/test-project/messages")
    data = resp.json()
    assert all(m["id"] != msg_id for m in data["messages"])


# ── CRUD operations during interrupt/resume cycle ─────────────────────────────


@pytest.mark.asyncio
async def test_crud_operations_during_interrupt(client_with_git_project, tmp_path):
    """CRUD operations (post, read, reply) work during an interrupt cycle."""
    import subprocess
    from pathlib import Path

    # 1. Create interrupt
    interrupt_resp = await client_with_git_project.post(
        "/api/projects/git-project/interrupt",
        json={"purpose": "crud test"},
    )
    assert interrupt_resp.status_code == 200
    interrupt_data = interrupt_resp.json()
    wt_path = interrupt_data["path"]

    # 2. Post a message while in "interrupt mode" (simulated — HTTP works anywhere)
    post_resp = await client_with_git_project.post(
        "/projects/1/messages",
        data={
            "sender_type": "agent",
            "agent_name": "hermes",
            "content": "CRUD operation during interrupt",
        },
    )
    assert post_resp.status_code == 303

    # 3. Verify message is visible via API
    msgs_resp = await client_with_git_project.get("/api/projects/git-project/messages")
    assert msgs_resp.status_code == 200
    msgs = msgs_resp.json()["messages"]
    assert any("CRUD operation" in m["content"] for m in msgs)

    # 4. Make code changes in the interrupt worktree
    wt_dir = Path(wt_path)
    (wt_dir / "crud-feature.txt").write_text("work from interrupt\n", encoding="utf-8")
    subprocess.run(
        ["git", "config", "user.email", "test@example.com"],
        cwd=wt_dir, check=True,
    )
    subprocess.run(
        ["git", "config", "user.name", "Test User"],
        cwd=wt_dir, check=True,
    )
    subprocess.run(["git", "add", "crud-feature.txt"], cwd=wt_dir, check=True)
    subprocess.run(
        ["git", "commit", "-m", "crud feature from interrupt"],
        cwd=wt_dir, check=True,
    )

    # 5. Resume
    resume_resp = await client_with_git_project.post(
        "/api/projects/git-project/resume",
        json={},
    )
    assert resume_resp.status_code == 200
    resume_data = resume_resp.json()
    assert resume_data["merged"] is True

    # 6. Message should still exist after resume
    msgs_resp2 = await client_with_git_project.get("/api/projects/git-project/messages")
    assert msgs_resp2.status_code == 200
    msgs2 = msgs_resp2.json()["messages"]
    assert any("CRUD operation" in m["content"] for m in msgs2)

    # 7. Code changes should be on master
    repo_dir = tmp_path / "repo"
    log = subprocess.run(
        ["git", "log", "master", "--format=%s"],
        capture_output=True, text=True, cwd=repo_dir, timeout=5,
    )
    assert "crud feature from interrupt" in log.stdout


# ── GET /api/projects ────────────────────────────────────────────────────────

def _make_kanban_db(db_path, tasks):
    """Helper: create a kanban SQLite DB with the given task rows."""
    import sqlite3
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


@pytest.mark.asyncio
async def test_api_projects_returns_list(client):
    """GET /api/projects returns a JSON list of projects."""
    resp = await client.get("/api/projects")
    assert resp.status_code == 200
    data = resp.json()
    assert "projects" in data
    assert isinstance(data["projects"], list)
    # Self-registered command-center project should be present
    assert len(data["projects"]) >= 1


@pytest.mark.asyncio
async def test_api_projects_has_running_tasks_false_without_board(client):
    """Projects without kanban_board_slug have has_running_tasks=False."""
    resp = await client.get("/api/projects")
    assert resp.status_code == 200
    for p in resp.json()["projects"]:
        assert "has_running_tasks" in p
        # command-center self-registers with board_slug, others won't have one
        if not p.get("kanban_board_slug"):
            assert p["has_running_tasks"] is False


@pytest.mark.asyncio
async def test_api_projects_has_running_tasks_field_present(client_with_project):
    """Every project in the response has the has_running_tasks field."""
    resp = await client_with_project.get("/api/projects")
    assert resp.status_code == 200
    for p in resp.json()["projects"]:
        assert "has_running_tasks" in p
        assert isinstance(p["has_running_tasks"], bool)


@pytest.mark.asyncio
async def test_api_projects_backward_compatible(client_with_project):
    """Existing fields (id, name, status, etc.) are still present."""
    resp = await client_with_project.get("/api/projects")
    assert resp.status_code == 200
    for p in resp.json()["projects"]:
        assert "id" in p
        assert "name" in p
        assert "status" in p
        assert "local_path" in p


@pytest.mark.asyncio
async def test_api_projects_with_running_kanban_task(tmp_path):
    """Project with a running kanban task has has_running_tasks=True."""
    import command_center.projects as projects_mod
    from command_center.app import create_app
    from command_center.db import Database
    from command_center.models import Project
    from command_center.projects import ProjectStore

    # Create kanban DB with a running task
    board_dir = tmp_path / "boards" / "running-board"
    board_dir.mkdir(parents=True)
    _make_kanban_db(board_dir / "kanban.db", [
        {"id": "t_1", "title": "active work", "status": "running"},
        {"id": "t_2", "title": "queued", "status": "todo"},
    ])

    # Set up app with project that has the board slug
    db = Database(tmp_path / "test.db")
    await db.initialize()
    pstore = ProjectStore(db)
    await pstore.create(
        Project(
            name="busy-project",
            repo_url="",
            local_path="/tmp/busy",
            kanban_board_slug="running-board",
        )
    )

    app = create_app(db)
    async with app.router.lifespan_context(app):
        pass
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        # Override kanban home path
        orig = projects_mod._KANBAN_HOME
        projects_mod._KANBAN_HOME = tmp_path
        try:
            resp = await c.get("/api/projects")
            assert resp.status_code == 200
            projects = resp.json()["projects"]
            busy = [p for p in projects if p["name"] == "busy-project"]
            assert len(busy) == 1
            assert busy[0]["has_running_tasks"] is True
        finally:
            projects_mod._KANBAN_HOME = orig


@pytest.mark.asyncio
async def test_api_projects_without_running_kanban_task(tmp_path):
    """Project with kanban board but no running tasks has has_running_tasks=False."""
    import command_center.projects as projects_mod
    from command_center.app import create_app
    from command_center.db import Database
    from command_center.models import Project
    from command_center.projects import ProjectStore

    # Create kanban DB with no running tasks
    board_dir = tmp_path / "boards" / "idle-board"
    board_dir.mkdir(parents=True)
    _make_kanban_db(board_dir / "kanban.db", [
        {"id": "t_1", "title": "done work", "status": "done"},
        {"id": "t_2", "title": "queued", "status": "ready"},
    ])

    db = Database(tmp_path / "test.db")
    await db.initialize()
    pstore = ProjectStore(db)
    await pstore.create(
        Project(
            name="idle-project",
            repo_url="",
            local_path="/tmp/idle",
            kanban_board_slug="idle-board",
        )
    )

    app = create_app(db)
    async with app.router.lifespan_context(app):
        pass
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        orig = projects_mod._KANBAN_HOME
        projects_mod._KANBAN_HOME = tmp_path
        try:
            resp = await c.get("/api/projects")
            assert resp.status_code == 200
            projects = resp.json()["projects"]
            idle = [p for p in projects if p["name"] == "idle-project"]
            assert len(idle) == 1
            assert idle[0]["has_running_tasks"] is False
        finally:
            projects_mod._KANBAN_HOME = orig


# ── Running Task Indicator ─────────────────────────────────────────────────

import sqlite3 as _sqlite3


def _create_kanban_db(db_path, tasks):
    """Helper: create a kanban SQLite DB with the given task rows."""
    conn = _sqlite3.connect(str(db_path))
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


@pytest_asyncio.fixture
async def client_with_running_project(tmp_path: Path):
    """Client with a project that has a kanban board containing running tasks."""
    import command_center.projects as _mod

    board_dir = tmp_path / "boards" / "my-board"
    board_dir.mkdir(parents=True)
    db_path = board_dir / "kanban.db"
    _create_kanban_db(db_path, [
        {"id": "t_1", "title": "running task", "status": "running", "assignee": "builder"},
        {"id": "t_2", "title": "todo task", "status": "todo", "assignee": "builder"},
    ])

    db = Database(tmp_path / "test.db")
    await db.initialize()
    pstore = ProjectStore(db)
    await pstore.create(
        Project(
            name="active-project",
            repo_url="https://github.com/user/active",
            local_path="/tmp/active",
            description="A project with running tasks",
            kanban_board_slug="my-board",
        )
    )

    orig = _mod._KANBAN_HOME
    _mod._KANBAN_HOME = tmp_path
    try:
        app = create_app(db)
        async with app.router.lifespan_context(app):
            pass
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            yield c
    finally:
        _mod._KANBAN_HOME = orig


@pytest_asyncio.fixture
async def client_with_idle_project(tmp_path: Path):
    """Client with a project whose kanban board has no running tasks."""
    import command_center.projects as _mod

    board_dir = tmp_path / "boards" / "idle-board"
    board_dir.mkdir(parents=True)
    db_path = board_dir / "kanban.db"
    _create_kanban_db(db_path, [
        {"id": "t_1", "title": "done task", "status": "done", "assignee": "builder"},
        {"id": "t_2", "title": "todo task", "status": "todo", "assignee": "builder"},
    ])

    db = Database(tmp_path / "test.db")
    await db.initialize()
    pstore = ProjectStore(db)
    await pstore.create(
        Project(
            name="idle-project",
            repo_url="https://github.com/user/idle",
            local_path="/tmp/idle",
            description="A project without running tasks",
            kanban_board_slug="idle-board",
        )
    )

    orig = _mod._KANBAN_HOME
    _mod._KANBAN_HOME = tmp_path
    try:
        app = create_app(db)
        async with app.router.lifespan_context(app):
            pass
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            yield c
    finally:
        _mod._KANBAN_HOME = orig


@pytest.mark.asyncio
async def test_dashboard_shows_running_indicator_when_tasks_running(
    client_with_running_project,
):
    """Dashboard shows the running indicator dot on a project with running tasks."""
    resp = await client_with_running_project.get("/")
    assert resp.status_code == 200
    assert 'class="running-indicator"' in resp.text
    assert 'title="Running tasks active"' in resp.text
    assert 'role="status"' in resp.text


@pytest.mark.asyncio
async def test_dashboard_hides_running_indicator_when_no_running_tasks(
    client_with_idle_project,
):
    """Dashboard does NOT show the running indicator for projects without running tasks."""
    resp = await client_with_idle_project.get("/")
    assert resp.status_code == 200
    assert "idle-project" in resp.text
    assert 'class="running-indicator"' not in resp.text


@pytest.mark.asyncio
async def test_partial_list_includes_running_indicator(
    client_with_running_project,
):
    """The HTMX partial project list includes the running indicator."""
    resp = await client_with_running_project.get("/projects/partial/list")
    assert resp.status_code == 200
    assert "project-grid" in resp.text
    assert "active-project" in resp.text
    assert 'class="running-indicator"' in resp.text


@pytest.mark.asyncio
async def test_partial_list_excludes_indicator_without_running_tasks(
    client_with_idle_project,
):
    """The HTMX partial project list does not include the indicator when idle."""
    resp = await client_with_idle_project.get("/projects/partial/list")
    assert resp.status_code == 200
    assert "idle-project" in resp.text
    assert 'class="running-indicator"' not in resp.text


@pytest.mark.asyncio
async def test_running_indicator_accessible_label(
    client_with_running_project,
):
    """The running indicator includes an accessible aria-label with the project name."""
    resp = await client_with_running_project.get("/")
    assert resp.status_code == 200
    assert 'aria-label="Running tasks active for active-project"' in resp.text


@pytest.mark.asyncio
async def test_project_without_board_slug_no_indicator(client_with_project):
    """Projects without a kanban_board_slug show no running indicator."""
    resp = await client_with_project.get("/")
    assert resp.status_code == 200
    assert "test-project" in resp.text
    assert 'class="running-indicator"' not in resp.text
