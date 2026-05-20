import subprocess
from pathlib import Path

import pytest

from command_center.cron_sync import run_sync_detection_pass
from command_center.db import Database
from command_center.messages import MessageStore
from command_center.models import Project
from command_center.projects import ProjectStore


def _git(path: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], cwd=path, check=True, text=True, capture_output=True)


def _init_repo(path: Path):
    _git(path, "init", "-b", "master")
    _git(path, "config", "user.name", "Test User")
    _git(path, "config", "user.email", "test@example.com")


def _setup_synced_repo(tmp_path: Path, name: str) -> Path:
    remote_path = tmp_path / f"{name}-remote.git"
    subprocess.run(["git", "init", "--bare", remote_path.as_posix()], check=True, text=True, capture_output=True)

    local_path = tmp_path / name
    subprocess.run(["git", "clone", remote_path.as_posix(), local_path.as_posix()], check=True, text=True, capture_output=True)
    _init_repo(local_path)
    (local_path / "README.md").write_text("base\n", encoding="utf-8")
    _git(local_path, "add", "README.md")
    _git(local_path, "commit", "-m", "initial")
    _git(local_path, "push", "-u", "origin", "master")
    return local_path


def _make_repo_behind(local_path: Path, remote_path: Path, filename: str = "remote.txt", content: str = "remote\n") -> None:
    updater_path = local_path.parent / f"{local_path.name}-updater"
    subprocess.run(["git", "clone", remote_path.as_posix(), updater_path.as_posix()], check=True, text=True, capture_output=True)
    _init_repo(updater_path)
    (updater_path / filename).write_text(content, encoding="utf-8")
    _git(updater_path, "add", filename)
    _git(updater_path, "commit", "-m", "remote change")
    _git(updater_path, "push", "origin", "master")


@pytest.mark.asyncio
async def test_sync_detection_pass_creates_message_for_repo_behind_and_skips_clean_repo(tmp_path: Path):
    db_path = tmp_path / "cc.db"
    db = Database(db_path)
    await db.initialize()
    pstore = ProjectStore(db)
    mstore = MessageStore(db)

    behind_repo = _setup_synced_repo(tmp_path, "behind")
    behind_remote = tmp_path / "behind-remote.git"
    _make_repo_behind(behind_repo, behind_remote)

    clean_repo = _setup_synced_repo(tmp_path, "clean")

    behind_project = await pstore.create(
        Project(name="behind", repo_url="git@example.com/behind.git", local_path=str(behind_repo), kanban_board_slug="board-a")
    )
    clean_project = await pstore.create(
        Project(name="clean", repo_url="git@example.com/clean.git", local_path=str(clean_repo), kanban_board_slug="board-b")
    )

    lines = await run_sync_detection_pass(db_path, auto_pull=False)

    assert any("SYNC_MSG" in line and "behind" in line for line in lines)
    assert not any("clean" in line and "SYNC_MSG" in line for line in lines)

    assert behind_project.id is not None
    assert clean_project.id is not None
    behind_messages = await mstore.list_by_project(behind_project.id)
    clean_messages = await mstore.list_by_project(clean_project.id)

    assert len(behind_messages) == 1
    assert "Commits behind: 1" in behind_messages[0].content
    assert "git pull" in behind_messages[0].content
    assert "[sync-event:" in behind_messages[0].content
    assert clean_messages == []


@pytest.mark.asyncio
async def test_sync_detection_pass_wires_conflict_flag_and_continues_on_detection_errors(tmp_path: Path):
    db_path = tmp_path / "cc.db"
    db = Database(db_path)
    await db.initialize()
    pstore = ProjectStore(db)
    mstore = MessageStore(db)

    conflict_repo = _setup_synced_repo(tmp_path, "conflict")
    conflict_remote = tmp_path / "conflict-remote.git"

    updater_path = tmp_path / "conflict-updater"
    subprocess.run(["git", "clone", conflict_remote.as_posix(), updater_path.as_posix()], check=True, text=True, capture_output=True)
    _init_repo(updater_path)
    (updater_path / "README.md").write_text("remote-change\n", encoding="utf-8")
    _git(updater_path, "commit", "-am", "remote change")
    _git(updater_path, "push", "origin", "master")

    (conflict_repo / "README.md").write_text("local-change\n", encoding="utf-8")
    _git(conflict_repo, "commit", "-am", "local change")

    broken_path = tmp_path / "not-a-repo"
    broken_path.mkdir()

    conflict_project = await pstore.create(
        Project(name="conflict", repo_url="git@example.com/conflict.git", local_path=str(conflict_repo), kanban_board_slug="board-c")
    )
    await pstore.create(
        Project(name="broken", repo_url="git@example.com/broken.git", local_path=str(broken_path), kanban_board_slug="board-d")
    )

    lines = await run_sync_detection_pass(db_path)

    assert any("SYNC_ERR" in line and "broken" in line for line in lines)
    assert any("SYNC_MSG" in line and "conflict" in line for line in lines)

    assert conflict_project.id is not None
    conflict_messages = await mstore.list_by_project(conflict_project.id)
    assert len(conflict_messages) == 1
    assert "Conflicts may occur" in conflict_messages[0].content
    assert "https://git-scm.com/docs/git-merge" in conflict_messages[0].content
