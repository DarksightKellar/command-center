"""Unit tests for GitService."""

import asyncio
from pathlib import Path
import subprocess

import pytest

from command_center.git_service import GitService
from command_center.exceptions import GitCommandError, GitNotFoundError, GitDirtyError


@pytest.fixture
def git():
    return GitService()


def _git(path: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], cwd=path, check=True, capture_output=True, text=True)


def _init_repo(path: Path) -> None:
    """Create a git repo with one initial commit."""
    path.mkdir(parents=True, exist_ok=True)
    _git(path, "init", "-b", "master")
    _git(path, "config", "user.email", "test@example.com")
    _git(path, "config", "user.name", "Test User")
    (path / "README.md").write_text("# Test\n", encoding="utf-8")
    _git(path, "add", "README.md")
    _git(path, "commit", "-m", "initial")


@pytest.mark.asyncio
async def test_is_repo(git, tmp_path):
    repo = tmp_path / "repo"
    _init_repo(repo)
    assert await git.is_repo(repo) is True
    assert await git.is_repo(tmp_path / "not-a-repo") is False


@pytest.mark.asyncio
async def test_check_repo(git, tmp_path):
    repo = tmp_path / "repo"
    _init_repo(repo)
    await git.check_repo(repo)  # should not raise

    with pytest.raises(GitNotFoundError):
        await git.check_repo(tmp_path / "not-a-repo")


@pytest.mark.asyncio
async def test_is_dirty(git, tmp_path):
    repo = tmp_path / "repo"
    _init_repo(repo)
    assert await git.is_dirty(repo) is False

    (repo / "README.md").write_text("dirty\n", encoding="utf-8")
    assert await git.is_dirty(repo) is True


@pytest.mark.asyncio
async def test_status(git, tmp_path):
    repo = tmp_path / "repo"
    _init_repo(repo)
    status = await git.status(repo)
    assert status.dirty is False
    assert status.modified_files == []

    (repo / "README.md").write_text("dirty\n", encoding="utf-8")
    status = await git.status(repo)
    assert status.dirty is True
    assert "README.md" in status.modified_files


@pytest.mark.asyncio
async def test_branch_exists(git, tmp_path):
    repo = tmp_path / "repo"
    _init_repo(repo)
    assert await git.branch_exists(repo, "master") is True
    assert await git.branch_exists(repo, "nonexistent") is False


@pytest.mark.asyncio
async def test_branch_list(git, tmp_path):
    repo = tmp_path / "repo"
    _init_repo(repo)
    _git(repo, "checkout", "-b", "feature")
    (repo / "feat.txt").write_text("feat\n", encoding="utf-8")
    _git(repo, "add", "feat.txt")
    _git(repo, "commit", "-m", "feature")

    branches = await git.branch_list(repo, no_merged="master")
    names = [b.name for b in branches]
    assert "feature" in names


@pytest.mark.asyncio
async def test_log_one(git, tmp_path):
    repo = tmp_path / "repo"
    _init_repo(repo)
    assert await git.log_one(repo, "master") == "initial"


@pytest.mark.asyncio
async def test_symbolic_ref(git, tmp_path):
    repo = tmp_path / "repo"
    _init_repo(repo)
    assert await git.symbolic_ref(repo) == "master"


@pytest.mark.asyncio
async def test_rev_parse(git, tmp_path):
    repo = tmp_path / "repo"
    _init_repo(repo)
    sha = await git.rev_parse(repo, "master")
    assert sha is not None
    assert len(sha) == 40


@pytest.mark.asyncio
async def test_log_commits(git, tmp_path):
    repo = tmp_path / "repo"
    _init_repo(repo)
    _git(repo, "checkout", "-b", "feature")
    (repo / "feat.txt").write_text("feat\n", encoding="utf-8")
    _git(repo, "add", "feat.txt")
    _git(repo, "commit", "-m", "feature commit")

    commits = await git.log_commits(repo, "master..feature")
    assert len(commits) == 1
    assert "feature commit" in commits[0]


@pytest.mark.asyncio
async def test_worktree_list(git, tmp_path):
    repo = tmp_path / "repo"
    _init_repo(repo)
    worktrees = await git.worktree_list(repo)
    assert len(worktrees) == 1
    assert worktrees[0].branch == "master"


@pytest.mark.asyncio
async def test_worktree_add_and_remove(git, tmp_path):
    repo = tmp_path / "repo"
    _init_repo(repo)
    wt_path = str(tmp_path / "wt")
    await git.worktree_add(repo, "wt-branch", wt_path, base="master")

    worktrees = await git.worktree_list(repo)
    assert len(worktrees) == 2
    assert any(wt.branch == "wt-branch" for wt in worktrees)

    await git.worktree_remove(repo, wt_path)
    worktrees = await git.worktree_list(repo)
    assert len(worktrees) == 1


@pytest.mark.asyncio
async def test_merge(git, tmp_path):
    repo = tmp_path / "repo"
    _init_repo(repo)
    _git(repo, "checkout", "-b", "feature")
    (repo / "feat.txt").write_text("feat\n", encoding="utf-8")
    _git(repo, "add", "feat.txt")
    _git(repo, "commit", "-m", "feature")
    _git(repo, "checkout", "master")

    result = await git.merge(repo, "feature", no_ff=True)
    assert result.success is True
    assert result.error is None


@pytest.mark.asyncio
async def test_merge_conflict(git, tmp_path):
    repo = tmp_path / "repo"
    _init_repo(repo)
    (repo / "file.txt").write_text("master\n", encoding="utf-8")
    _git(repo, "add", "file.txt")
    _git(repo, "commit", "-m", "master file")

    _git(repo, "checkout", "-b", "feature")
    (repo / "file.txt").write_text("feature\n", encoding="utf-8")
    _git(repo, "add", "file.txt")
    _git(repo, "commit", "-m", "feature file")
    _git(repo, "checkout", "master")

    # Change master to create conflict
    (repo / "file.txt").write_text("master2\n", encoding="utf-8")
    _git(repo, "add", "file.txt")
    _git(repo, "commit", "-m", "master2 file")

    result = await git.merge(repo, "feature", no_ff=True)
    assert result.success is False
    assert "CONFLICT" in (result.error or "")
    assert "file.txt" in result.conflict_files


@pytest.mark.asyncio
async def test_merge_abort(git, tmp_path):
    repo = tmp_path / "repo"
    _init_repo(repo)
    _git(repo, "checkout", "-b", "feature")
    (repo / "feat.txt").write_text("feat\n", encoding="utf-8")
    _git(repo, "add", "feat.txt")
    _git(repo, "commit", "-m", "feature")
    _git(repo, "checkout", "master")

    (repo / "feat.txt").write_text("master\n", encoding="utf-8")
    _git(repo, "add", "feat.txt")
    _git(repo, "commit", "-m", "master conflicting")

    result = await git.merge(repo, "feature", no_ff=True)
    assert result.success is False

    await git.merge_abort(repo)
    status = await git.status(repo)
    assert status.dirty is False


@pytest.mark.asyncio
async def test_merge_tree_conflicts(git, tmp_path):
    repo = tmp_path / "repo"
    _init_repo(repo)
    _git(repo, "checkout", "-b", "feature")
    (repo / "feat.txt").write_text("feat\n", encoding="utf-8")
    _git(repo, "add", "feat.txt")
    _git(repo, "commit", "-m", "feature")
    _git(repo, "checkout", "master")

    (repo / "feat.txt").write_text("master\n", encoding="utf-8")
    _git(repo, "add", "feat.txt")
    _git(repo, "commit", "-m", "master conflicting")

    conflicts, notes = await git.merge_tree_conflicts(repo, "master", "feature")
    assert "feat.txt" in conflicts


@pytest.mark.asyncio
async def test_remote_exists(git, tmp_path):
    repo = tmp_path / "repo"
    _init_repo(repo)
    assert await git.remote_exists(repo, "origin") is False

    # Add a fake remote
    _git(repo, "remote", "add", "origin", "https://example.com/repo.git")
    assert await git.remote_exists(repo, "origin") is True


@pytest.mark.asyncio
async def test_rev_list_count(git, tmp_path):
    repo = tmp_path / "repo"
    _init_repo(repo)
    _git(repo, "checkout", "-b", "feature")
    (repo / "feat.txt").write_text("feat\n", encoding="utf-8")
    _git(repo, "add", "feat.txt")
    _git(repo, "commit", "-m", "feature")
    _git(repo, "checkout", "master")
    # Make master diverge
    (repo / "master.txt").write_text("master\n", encoding="utf-8")
    _git(repo, "add", "master.txt")
    _git(repo, "commit", "-m", "master change")

    ahead, behind = await git.rev_list_count(repo, "master...feature")
    assert ahead == 1  # master has 1 commit not in feature
    assert behind == 1  # feature has 1 commit not in master


@pytest.mark.asyncio
async def test_rev_list_count_single(git, tmp_path):
    repo = tmp_path / "repo"
    _init_repo(repo)
    _git(repo, "checkout", "-b", "feature")
    (repo / "feat.txt").write_text("feat\n", encoding="utf-8")
    _git(repo, "add", "feat.txt")
    _git(repo, "commit", "-m", "feature")
    _git(repo, "checkout", "master")

    count = await git.rev_list_count_single(repo, "master..feature")
    assert count == 1


@pytest.mark.asyncio
async def test_diff_name_only(git, tmp_path):
    repo = tmp_path / "repo"
    _init_repo(repo)
    _git(repo, "checkout", "-b", "feature")
    (repo / "feat.txt").write_text("feat\n", encoding="utf-8")
    _git(repo, "add", "feat.txt")
    _git(repo, "commit", "-m", "feature")

    files = await git.diff_name_only(repo, "master..feature")
    assert "feat.txt" in files


@pytest.mark.asyncio
async def test_branch_delete(git, tmp_path):
    repo = tmp_path / "repo"
    _init_repo(repo)
    _git(repo, "checkout", "-b", "feature")
    _git(repo, "checkout", "master")
    assert await git.branch_exists(repo, "feature") is True

    await git.branch_delete(repo, "feature")
    assert await git.branch_exists(repo, "feature") is False


@pytest.mark.asyncio
async def test_merge_branch_and_cleanup(git, tmp_path):
    repo = tmp_path / "repo"
    _init_repo(repo)
    _git(repo, "checkout", "-b", "feature")
    (repo / "feat.txt").write_text("feat\n", encoding="utf-8")
    _git(repo, "add", "feat.txt")
    _git(repo, "commit", "-m", "feature")
    _git(repo, "checkout", "master")

    # Create worktree with a new branch
    wt_path = str(tmp_path / "wt")
    await git.worktree_add(repo, "wt-feature", wt_path, base="master")

    success, error = await git.merge_branch_and_cleanup(repo, "wt-feature")
    assert success is True
    assert error is None
    assert await git.branch_exists(repo, "wt-feature") is False


@pytest.mark.asyncio
async def test_merge_branch_and_cleanup_dirty(git, tmp_path):
    repo = tmp_path / "repo"
    _init_repo(repo)
    _git(repo, "checkout", "-b", "feature")
    (repo / "feat.txt").write_text("feat\n", encoding="utf-8")
    _git(repo, "add", "feat.txt")
    _git(repo, "commit", "-m", "feature")
    _git(repo, "checkout", "master")

    (repo / "dirty.txt").write_text("dirty\n", encoding="utf-8")
    success, error = await git.merge_branch_and_cleanup(repo, "feature")
    assert success is False
    assert "dirty" in (error or "").lower()


@pytest.mark.asyncio
async def test_merge_branch_and_cleanup_nonexistent(git, tmp_path):
    repo = tmp_path / "repo"
    _init_repo(repo)
    success, error = await git.merge_branch_and_cleanup(repo, "nonexistent")
    assert success is False
    assert "check failed" in (error or "").lower()


@pytest.mark.asyncio
async def test_get_git_status(git, tmp_path):
    repo = tmp_path / "repo"
    _init_repo(repo)
    _git(repo, "checkout", "-b", "feature")
    (repo / "feat.txt").write_text("feat\n", encoding="utf-8")
    _git(repo, "add", "feat.txt")
    _git(repo, "commit", "-m", "feature")
    _git(repo, "checkout", "master")

    result = await git.get_git_status(repo)
    assert "worktrees" in result
    assert "branches" in result
    assert len(result["branches"]) == 1
    assert result["branches"][0]["name"] == "feature"


@pytest.mark.asyncio
async def test_get_git_status_with_branch_msgs(git, tmp_path):
    repo = tmp_path / "repo"
    _init_repo(repo)
    _git(repo, "checkout", "-b", "feature")
    (repo / "feat.txt").write_text("feat\n", encoding="utf-8")
    _git(repo, "add", "feat.txt")
    _git(repo, "commit", "-m", "feature")
    _git(repo, "checkout", "master")

    result = await git.get_git_status(repo, branch_msgs={"feature": "custom desc"})
    assert result["branches"][0]["desc"] == "custom desc"
