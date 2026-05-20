import subprocess
from pathlib import Path

from command_center.repo_sync import check_repository_sync


def _git(path: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], cwd=path, check=True, text=True, capture_output=True)


def _init_repo(path: Path):
    _git(path, "init", "-b", "master")
    _git(path, "config", "user.name", "Test User")
    _git(path, "config", "user.email", "test@example.com")


def test_check_repository_sync_not_a_git_repo(tmp_path: Path):
    non_repo = tmp_path / "not-repo"
    non_repo.mkdir()

    result = check_repository_sync(str(non_repo))

    assert result.needs_sync is False
    assert result.behind_commits == 0
    assert result.error == "not a git repository"


def test_check_repository_sync_dirty_worktree_reports_uncommitted_changes(tmp_path: Path):
    remote_path = tmp_path / "remote.git"
    subprocess.run(["git", "init", "--bare", remote_path.as_posix()], check=True, text=True, capture_output=True)

    repo_path = tmp_path / "repo"
    subprocess.run(["git", "clone", remote_path.as_posix(), repo_path.as_posix()], check=True, text=True, capture_output=True)
    _init_repo(repo_path)
    (repo_path / "README.md").write_text("hello\n", encoding="utf-8")
    _git(repo_path, "add", "README.md")
    _git(repo_path, "commit", "-m", "initial")
    _git(repo_path, "push", "-u", "origin", "master")

    (repo_path / "README.md").write_text("changed\n", encoding="utf-8")

    result = check_repository_sync(str(repo_path))

    assert result.error is None
    assert result.needs_sync is False
    assert result.behind_commits == 0
    assert result.conflicts.has_uncommitted_changes is True
    assert result.conflicts.uncommitted_conflicting_files == []


def test_check_repository_sync_behind_remote(tmp_path: Path):
    remote_path = tmp_path / "remote.git"
    subprocess.run(["git", "init", "--bare", remote_path.as_posix()], check=True, text=True, capture_output=True)

    local_path = tmp_path / "local"
    subprocess.run(["git", "clone", remote_path.as_posix(), local_path.as_posix()], check=True, text=True, capture_output=True)
    _init_repo(local_path)

    (local_path / "README.md").write_text("base\n", encoding="utf-8")
    _git(local_path, "add", "README.md")
    _git(local_path, "commit", "-m", "initial")
    _git(local_path, "push", "-u", "origin", "master")

    updater_path = tmp_path / "updater"
    subprocess.run(["git", "clone", remote_path.as_posix(), updater_path.as_posix()], check=True, text=True, capture_output=True)
    _init_repo(updater_path)
    (updater_path / "extra.txt").write_text("extra\n", encoding="utf-8")
    _git(updater_path, "add", "extra.txt")
    _git(updater_path, "commit", "-m", "remote commit")
    _git(updater_path, "push", "origin", "master")

    result = check_repository_sync(str(local_path))

    assert result.error is None
    assert result.needs_sync is True
    assert result.behind_commits == 1
    assert result.conflicts.has_conflicts is False


def test_check_repository_sync_up_to_date(tmp_path: Path):
    remote_path = tmp_path / "remote.git"
    subprocess.run(["git", "init", "--bare", remote_path.as_posix()], check=True, text=True, capture_output=True)

    local_path = tmp_path / "local"
    subprocess.run(["git", "clone", remote_path.as_posix(), local_path.as_posix()], check=True, text=True, capture_output=True)
    _init_repo(local_path)

    (local_path / "README.md").write_text("base\n", encoding="utf-8")
    _git(local_path, "add", "README.md")
    _git(local_path, "commit", "-m", "initial")
    _git(local_path, "push", "-u", "origin", "master")

    result = check_repository_sync(str(local_path))

    assert result.error is None
    assert result.needs_sync is False
    assert result.behind_commits == 0
    assert result.conflicts.has_conflicts is False


def test_check_repository_sync_detects_merge_conflict_with_remote(tmp_path: Path):
    remote_path = tmp_path / "remote.git"
    subprocess.run(["git", "init", "--bare", remote_path.as_posix()], check=True, text=True, capture_output=True)

    local_path = tmp_path / "local"
    subprocess.run(["git", "clone", remote_path.as_posix(), local_path.as_posix()], check=True, text=True, capture_output=True)
    _init_repo(local_path)

    file_path = local_path / "README.md"
    file_path.write_text("line\n", encoding="utf-8")
    _git(local_path, "add", "README.md")
    _git(local_path, "commit", "-m", "initial")
    _git(local_path, "push", "-u", "origin", "master")

    updater_path = tmp_path / "updater"
    subprocess.run(["git", "clone", remote_path.as_posix(), updater_path.as_posix()], check=True, text=True, capture_output=True)
    _init_repo(updater_path)
    (updater_path / "README.md").write_text("remote-change\n", encoding="utf-8")
    _git(updater_path, "commit", "-am", "remote change")
    _git(updater_path, "push", "origin", "master")

    file_path.write_text("local-change\n", encoding="utf-8")
    _git(local_path, "commit", "-am", "local change")

    result = check_repository_sync(str(local_path))

    assert result.needs_sync is True
    assert result.behind_commits == 1
    assert result.error is None
    assert result.conflicts.has_conflicts is True
    assert "README.md" in result.conflicts.merge_conflicting_files


def test_check_repository_sync_detects_uncommitted_conflict_with_remote(tmp_path: Path):
    remote_path = tmp_path / "remote.git"
    subprocess.run(["git", "init", "--bare", remote_path.as_posix()], check=True, text=True, capture_output=True)

    local_path = tmp_path / "local"
    subprocess.run(["git", "clone", remote_path.as_posix(), local_path.as_posix()], check=True, text=True, capture_output=True)
    _init_repo(local_path)

    file_path = local_path / "README.md"
    file_path.write_text("base\n", encoding="utf-8")
    _git(local_path, "add", "README.md")
    _git(local_path, "commit", "-m", "initial")
    _git(local_path, "push", "-u", "origin", "master")

    updater_path = tmp_path / "updater"
    subprocess.run(["git", "clone", remote_path.as_posix(), updater_path.as_posix()], check=True, text=True, capture_output=True)
    _init_repo(updater_path)
    (updater_path / "README.md").write_text("remote-change\n", encoding="utf-8")
    _git(updater_path, "commit", "-am", "remote change")
    _git(updater_path, "push", "origin", "master")

    file_path.write_text("local-uncommitted\n", encoding="utf-8")

    result = check_repository_sync(str(local_path))

    assert result.error is None
    assert result.needs_sync is True
    assert result.behind_commits == 1
    assert result.conflicts.has_uncommitted_changes is True
    assert "README.md" in result.conflicts.uncommitted_conflicting_files


def test_check_repository_sync_can_skip_conflict_detection(tmp_path: Path):
    remote_path = tmp_path / "remote.git"
    subprocess.run(["git", "init", "--bare", remote_path.as_posix()], check=True, text=True, capture_output=True)

    local_path = tmp_path / "local"
    subprocess.run(["git", "clone", remote_path.as_posix(), local_path.as_posix()], check=True, text=True, capture_output=True)
    _init_repo(local_path)

    (local_path / "README.md").write_text("base\n", encoding="utf-8")
    _git(local_path, "add", "README.md")
    _git(local_path, "commit", "-m", "initial")
    _git(local_path, "push", "-u", "origin", "master")

    updater_path = tmp_path / "updater"
    subprocess.run(["git", "clone", remote_path.as_posix(), updater_path.as_posix()], check=True, text=True, capture_output=True)
    _init_repo(updater_path)
    (updater_path / "README.md").write_text("remote-change\n", encoding="utf-8")
    _git(updater_path, "commit", "-am", "remote change")
    _git(updater_path, "push", "origin", "master")

    (local_path / "README.md").write_text("local-uncommitted\n", encoding="utf-8")

    result = check_repository_sync(str(local_path), check_conflicts=False)

    assert result.error is None
    assert result.needs_sync is True
    assert result.behind_commits == 1
    assert result.conflicts.enabled is False
    assert result.conflicts.has_conflicts is False
