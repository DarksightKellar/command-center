"""Tests for auto-pull behavior in run_sync_detection_pass."""
import subprocess
from pathlib import Path

import pytest

from command_center.cron_sync import run_sync_detection_pass
from command_center.db import Database
from command_center.messages import MessageStore
from command_center.models import Project
from command_center.projects import ProjectStore


def _git(path: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args], cwd=path, check=True, text=True, capture_output=True
    )


def _init_repo(path: Path) -> None:
    _git(path, "init", "-b", "master")
    _git(path, "config", "user.name", "Test User")
    _git(path, "config", "user.email", "test@example.com")


def _setup_synced_repo(tmp_path: Path, name: str) -> Path:
    remote_path = tmp_path / f"{name}-remote.git"
    subprocess.run(
        ["git", "init", "--bare", remote_path.as_posix()],
        check=True, text=True, capture_output=True,
    )
    local_path = tmp_path / name
    subprocess.run(
        ["git", "clone", remote_path.as_posix(), local_path.as_posix()],
        check=True, text=True, capture_output=True,
    )
    _init_repo(local_path)
    (local_path / "README.md").write_text("base\n", encoding="utf-8")
    _git(local_path, "add", "README.md")
    _git(local_path, "commit", "-m", "initial")
    _git(local_path, "push", "-u", "origin", "master")
    return local_path


def _make_repo_behind(local_path: Path, remote_path: Path) -> None:
    updater_path = local_path.parent / f"{local_path.name}-updater"
    subprocess.run(
        ["git", "clone", remote_path.as_posix(), updater_path.as_posix()],
        check=True, text=True, capture_output=True,
    )
    _init_repo(updater_path)
    (updater_path / "remote.txt").write_text("remote\n", encoding="utf-8")
    _git(updater_path, "add", "remote.txt")
    _git(updater_path, "commit", "-m", "remote change")
    _git(updater_path, "push", "origin", "master")


def _behind_count(local_path: Path) -> int:
    _git(local_path, "fetch", "--quiet")
    branch = _git(local_path, "symbolic-ref", "--short", "HEAD").stdout.strip()
    upstream = _git(
        local_path, "rev-parse", "--abbrev-ref", f"{branch}@{{upstream}}"
    ).stdout.strip()
    counts = _git(
        local_path, "rev-list", "--left-right", "--count", f"{branch}...{upstream}"
    ).stdout.strip()
    return int(counts.split()[1])


@pytest.mark.asyncio
async def test_auto_pull_syncs_behind_repo_and_skips_message(tmp_path: Path):
    """When auto_pull=True, a behind repo should be auto-pulled and skip the sync message."""
    db_path = tmp_path / "cc.db"
    db = Database(db_path)
    await db.initialize()
    pstore = ProjectStore(db)
    mstore = MessageStore(db)

    behind_repo = _setup_synced_repo(tmp_path, "autopull-behind")
    behind_remote = tmp_path / "autopull-behind-remote.git"
    _make_repo_behind(behind_repo, behind_remote)

    # Verify it's actually behind before the pass
    assert _behind_count(behind_repo) == 1

    project = await pstore.create(
        Project(
            name="autopull-behind",
            repo_url="git@example.com/autopull-behind.git",
            local_path=str(behind_repo),
            kanban_board_slug="board-a",
        )
    )

    lines = await run_sync_detection_pass(db_path, auto_pull=True)

    # Should log auto-pull success
    assert any("AUTO_PULL" in line and "autopull-behind" in line for line in lines)

    # Should NOT create a sync message (pull succeeded)
    assert project.id is not None
    messages = await mstore.list_by_project(project.id)
    assert messages == []

    # The repo should now be synced (0 behind commits after pull)
    assert _behind_count(behind_repo) == 0


@pytest.mark.asyncio
async def test_auto_pull_conflict_creates_message_and_logs(tmp_path: Path):
    """When auto-pull hits a merge conflict, log the conflict and still create the sync message."""
    db_path = tmp_path / "cc.db"
    db = Database(db_path)
    await db.initialize()
    pstore = ProjectStore(db)
    mstore = MessageStore(db)

    conflict_repo = _setup_synced_repo(tmp_path, "autopull-conflict")
    conflict_remote = tmp_path / "autopull-conflict-remote.git"

    # Push a remote change that conflicts with a local change
    updater_path = tmp_path / "autopull-conflict-updater"
    subprocess.run(
        ["git", "clone", conflict_remote.as_posix(), updater_path.as_posix()],
        check=True, text=True, capture_output=True,
    )
    _init_repo(updater_path)
    (updater_path / "README.md").write_text("remote-change\n", encoding="utf-8")
    _git(updater_path, "commit", "-am", "remote change")
    _git(updater_path, "push", "origin", "master")

    # Create a conflicting local change
    (conflict_repo / "README.md").write_text("local-change\n", encoding="utf-8")
    _git(conflict_repo, "commit", "-am", "local change")

    project = await pstore.create(
        Project(
            name="autopull-conflict",
            repo_url="git@example.com/autopull-conflict.git",
            local_path=str(conflict_repo),
            kanban_board_slug="board-c",
        )
    )

    lines = await run_sync_detection_pass(db_path, auto_pull=True)

    # Should log auto-pull conflict
    assert any("AUTO_PULL_CONFLICT" in line and "autopull-conflict" in line for line in lines)

    # Should still create a sync message
    assert project.id is not None
    messages = await mstore.list_by_project(project.id)
    assert len(messages) == 1
    assert "Conflicts may occur" in messages[0].content


@pytest.mark.asyncio
async def test_auto_pull_disabled_behaves_as_before(tmp_path: Path):
    """When auto_pull=False, behavior should match the old sync-message-only flow."""
    db_path = tmp_path / "cc.db"
    db = Database(db_path)
    await db.initialize()
    pstore = ProjectStore(db)
    mstore = MessageStore(db)

    behind_repo = _setup_synced_repo(tmp_path, "no-autopull")
    behind_remote = tmp_path / "no-autopull-remote.git"
    _make_repo_behind(behind_repo, behind_remote)

    project = await pstore.create(
        Project(
            name="no-autopull",
            repo_url="git@example.com/no-autopull.git",
            local_path=str(behind_repo),
            kanban_board_slug="board-b",
        )
    )

    lines = await run_sync_detection_pass(db_path, auto_pull=False)

    # Should NOT log auto-pull lines
    assert not any("AUTO_PULL" in line for line in lines)

    # Should create a sync message (old behavior)
    assert project.id is not None
    messages = await mstore.list_by_project(project.id)
    assert len(messages) == 1
    assert "git pull" in messages[0].content
