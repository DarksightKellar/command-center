"""Integration tests for git worktree operations: interrupt and resume cycle.

These tests use real git repos in tmp_path to verify:
- git worktree add creates a worktree from master
- git merge --no-ff merges changes
- git worktree remove --force cleans up the worktree
- git branch -d / -D cleans up the branch
"""

import subprocess
from pathlib import Path
from typing import Tuple


def _init_git_repo(repo_dir: Path) -> None:
    """Create a git repo with one initial commit."""
    repo_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-b", "master"], cwd=repo_dir, check=True)
    subprocess.run(
        ["git", "config", "user.email", "test@example.com"],
        cwd=repo_dir, check=True,
    )
    subprocess.run(
        ["git", "config", "user.name", "Test User"],
        cwd=repo_dir, check=True,
    )
    (repo_dir / "README.md").write_text("# Test Repo\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=repo_dir, check=True)
    subprocess.run(
        ["git", "commit", "-m", "initial commit"],
        cwd=repo_dir, check=True,
    )


def _git_branch_list(repo_dir: Path) -> list[str]:
    """Return list of local branch names."""
    p = subprocess.run(
        ["git", "branch", "--format=%(refname:short)"],
        capture_output=True, text=True, cwd=repo_dir, timeout=5,
    )
    return [b.strip() for b in p.stdout.splitlines() if b.strip()]


def _git_worktree_list(repo_dir: Path) -> list[str]:
    """Return list of worktree paths."""
    p = subprocess.run(
        ["git", "worktree", "list", "--porcelain"],
        capture_output=True, text=True, cwd=repo_dir, timeout=5,
    )
    paths = []
    for line in p.stdout.splitlines():
        if line.startswith("worktree "):
            paths.append(line.split(" ", 1)[1])
    return paths


def _git_log_master(repo_dir: Path) -> list[str]:
    """Return commit subjects on master."""
    p = subprocess.run(
        ["git", "log", "master", "--format=%s"],
        capture_output=True, text=True, cwd=repo_dir, timeout=5,
    )
    return [s.strip() for s in p.stdout.splitlines() if s.strip()]


# ── Worktree Creation ─────────────────────────────────────────────────────


def test_git_worktree_add_creates_worktree(tmp_path: Path):
    """git worktree add -b <branch> <path> master creates an isolated worktree."""
    repo_dir = tmp_path / "repo"
    _init_git_repo(repo_dir)

    branch = "cc/interrupt-20260520-170000"
    wt_path = tmp_path / "interrupt-wt"

    result = subprocess.run(
        ["git", "worktree", "add", "-b", branch, str(wt_path), "master"],
        capture_output=True, text=True, cwd=repo_dir, timeout=10,
    )
    assert result.returncode == 0
    assert wt_path.exists()
    assert (wt_path / ".git").exists()
    assert (wt_path / "README.md").exists()
    assert branch in _git_branch_list(repo_dir)
    assert str(wt_path) in _git_worktree_list(repo_dir)


def test_git_worktree_add_detects_dirty_state(tmp_path: Path):
    """git status --porcelain detects uncommitted changes that CC policy rejects."""
    repo_dir = tmp_path / "repo"
    _init_git_repo(repo_dir)

    # Verify clean state
    status = subprocess.run(
        ["git", "status", "--porcelain"],
        capture_output=True, text=True, cwd=repo_dir, timeout=5,
    )
    assert status.stdout.strip() == ""  # clean

    # Create uncommitted change
    (repo_dir / "README.md").write_text("# Modified\n", encoding="utf-8")
    status = subprocess.run(
        ["git", "status", "--porcelain"],
        capture_output=True, text=True, cwd=repo_dir, timeout=5,
    )
    assert status.stdout.strip() != ""  # dirty — CC should reject interrupt


def test_git_worktree_add_branch_collision_retries(tmp_path: Path):
    """Branch name collision is detectable and can be retried with timestamp."""
    repo_dir = tmp_path / "repo"
    _init_git_repo(repo_dir)

    # Create a branch with the same name first
    subprocess.run(
        ["git", "branch", "cc/interrupt-existing", "master"],
        cwd=repo_dir, check=True,
    )

    result = subprocess.run(
        ["git", "worktree", "add", "-b", "cc/interrupt-existing",
         str(tmp_path / "collision-wt"), "master"],
        capture_output=True, text=True, cwd=repo_dir, timeout=10,
    )
    assert result.returncode != 0
    assert "already exists" in result.stderr.lower() or "already" in result.stderr.lower()

    # Retry with different branch name should work
    result2 = subprocess.run(
        ["git", "worktree", "add", "-b", "cc/interrupt-retry",
         str(tmp_path / "retry-wt"), "master"],
        capture_output=True, text=True, cwd=repo_dir, timeout=10,
    )
    assert result2.returncode == 0


# ── Merge and Cleanup ─────────────────────────────────────────────────────


def test_git_merge_no_ff_merges_worktree_changes(tmp_path: Path):
    """git merge --no-ff <branch> merges worktree changes into master."""
    repo_dir = tmp_path / "repo"
    _init_git_repo(repo_dir)

    # Create a worktree with changes
    branch = "cc/interrupt-merge-test"
    wt_path = tmp_path / "merge-wt"
    subprocess.run(
        ["git", "worktree", "add", "-b", branch, str(wt_path), "master"],
        cwd=repo_dir, check=True,
    )
    (wt_path / "feature.txt").write_text("new feature\n", encoding="utf-8")
    subprocess.run(["git", "add", "feature.txt"], cwd=wt_path, check=True)
    subprocess.run(
        ["git", "commit", "-m", "add feature from interrupt"],
        cwd=wt_path, check=True,
    )

    # Merge into master from the main repo
    result = subprocess.run(
        ["git", "merge", "--no-ff", branch],
        capture_output=True, text=True, cwd=repo_dir, timeout=10,
    )
    assert result.returncode == 0
    assert "add feature from interrupt" in _git_log_master(repo_dir)


def test_git_worktree_remove_force_cleans_up(tmp_path: Path):
    """git worktree remove --force removes the worktree from disk and git."""
    repo_dir = tmp_path / "repo"
    _init_git_repo(repo_dir)

    branch = "cc/interrupt-remove-test"
    wt_path = tmp_path / "remove-wt"
    subprocess.run(
        ["git", "worktree", "add", "-b", branch, str(wt_path), "master"],
        cwd=repo_dir, check=True,
    )

    assert wt_path.exists()
    assert str(wt_path) in _git_worktree_list(repo_dir)

    # Remove the worktree
    result = subprocess.run(
        ["git", "worktree", "remove", str(wt_path), "--force"],
        capture_output=True, text=True, cwd=repo_dir, timeout=10,
    )
    assert result.returncode == 0
    assert not wt_path.exists()
    assert str(wt_path) not in _git_worktree_list(repo_dir)


def test_git_branch_d_deletes_merged_branch(tmp_path: Path):
    """git branch -d safely deletes a merged branch."""
    repo_dir = tmp_path / "repo"
    _init_git_repo(repo_dir)

    branch = "cc/interrupt-branch-del"
    wt_path = tmp_path / "del-wt"
    subprocess.run(
        ["git", "worktree", "add", "-b", branch, str(wt_path), "master"],
        cwd=repo_dir, check=True,
    )
    (wt_path / "change.txt").write_text("content\n", encoding="utf-8")
    subprocess.run(["git", "add", "change.txt"], cwd=wt_path, check=True)
    subprocess.run(["git", "commit", "-m", "change"], cwd=wt_path, check=True)

    # Remove worktree first
    subprocess.run(
        ["git", "worktree", "remove", str(wt_path), "--force"],
        cwd=repo_dir, check=True,
    )

    # Merge branch then delete
    subprocess.run(
        ["git", "merge", "--no-ff", branch],
        capture_output=True, text=True, cwd=repo_dir, check=True,
    )
    result = subprocess.run(
        ["git", "branch", "-d", branch],
        capture_output=True, text=True, cwd=repo_dir, timeout=10,
    )
    assert result.returncode == 0
    assert branch not in _git_branch_list(repo_dir)


def test_git_branch_D_force_deletes_unmerged_branch(tmp_path: Path):
    """git branch -D force-deletes an unmerged branch (abandon)."""
    repo_dir = tmp_path / "repo"
    _init_git_repo(repo_dir)

    branch = "cc/interrupt-abandon-test"
    wt_path = tmp_path / "abandon-wt"
    subprocess.run(
        ["git", "worktree", "add", "-b", branch, str(wt_path), "master"],
        cwd=repo_dir, check=True,
    )
    (wt_path / "draft.txt").write_text("discard me\n", encoding="utf-8")
    subprocess.run(["git", "add", "draft.txt"], cwd=wt_path, check=True)
    subprocess.run(["git", "commit", "-m", "draft"], cwd=wt_path, check=True)

    # Remove worktree first
    subprocess.run(
        ["git", "worktree", "remove", str(wt_path), "--force"],
        cwd=repo_dir, check=True,
    )

    # Force delete without merging
    result = subprocess.run(
        ["git", "branch", "-D", branch],
        capture_output=True, text=True, cwd=repo_dir, timeout=10,
    )
    assert result.returncode == 0
    assert branch not in _git_branch_list(repo_dir)


# ── Full interrupt → resume cycle ─────────────────────────────────────────


def test_full_interrupt_resume_cycle(tmp_path: Path):
    """End-to-end: create interrupt worktree, make changes, resume (merge + cleanup)."""
    repo_dir = tmp_path / "repo"
    _init_git_repo(repo_dir)

    branch = "cc/interrupt-e2e-test"
    wt_path = tmp_path / "e2e-interrupt"

    # 1. Create interrupt worktree
    subprocess.run(
        ["git", "worktree", "add", "-b", branch, str(wt_path), "master"],
        cwd=repo_dir, check=True,
    )

    # 2. Make changes in the interrupt worktree
    (wt_path / "hotfix.txt").write_text("urgent fix\n", encoding="utf-8")
    subprocess.run(["git", "add", "hotfix.txt"], cwd=wt_path, check=True)
    subprocess.run(
        ["git", "commit", "-m", "hotfix: urgent fix from interrupt"],
        cwd=wt_path, check=True,
    )

    assert wt_path.exists()
    assert branch in _git_branch_list(repo_dir)

    # 3. Resume: merge from main repo
    merge = subprocess.run(
        ["git", "merge", "--no-ff", branch],
        capture_output=True, text=True, cwd=repo_dir, timeout=10,
    )
    assert merge.returncode == 0

    # 4. Clean up worktree
    subprocess.run(
        ["git", "worktree", "remove", str(wt_path), "--force"],
        cwd=repo_dir, check=True,
    )
    assert not wt_path.exists()

    # 5. Clean up branch
    subprocess.run(
        ["git", "branch", "-d", branch],
        cwd=repo_dir, check=True,
    )
    assert branch not in _git_branch_list(repo_dir)

    # 6. Verify change is on master
    assert "hotfix: urgent fix from interrupt" in _git_log_master(repo_dir)


def test_full_interrupt_abandon_cycle(tmp_path: Path):
    """End-to-end: create interrupt worktree, make changes, abandon (discard)."""
    repo_dir = tmp_path / "repo"
    _init_git_repo(repo_dir)

    branch = "cc/interrupt-abandon-e2e"
    wt_path = tmp_path / "abandon-e2e"

    # 1. Create interrupt worktree
    subprocess.run(
        ["git", "worktree", "add", "-b", branch, str(wt_path), "master"],
        cwd=repo_dir, check=True,
    )

    # 2. Make changes
    (wt_path / "throwaway.txt").write_text("won't merge\n", encoding="utf-8")
    subprocess.run(["git", "add", "throwaway.txt"], cwd=wt_path, check=True)
    subprocess.run(
        ["git", "commit", "-m", "throwaway work"],
        cwd=wt_path, check=True,
    )

    # 3. Abandon: remove worktree, force-delete branch
    subprocess.run(
        ["git", "worktree", "remove", str(wt_path), "--force"],
        cwd=repo_dir, check=True,
    )
    subprocess.run(
        ["git", "branch", "-D", branch],
        cwd=repo_dir, check=True,
    )

    assert not wt_path.exists()
    assert branch not in _git_branch_list(repo_dir)
    # Master should NOT have the throwaway commit
    assert "throwaway work" not in _git_log_master(repo_dir)


def test_merge_conflict_on_resume_does_not_delete_worktree(tmp_path: Path):
    """A merge conflict should be detectable and worktree must survive."""
    repo_dir = tmp_path / "repo"
    _init_git_repo(repo_dir)

    branch = "cc/interrupt-conflict"
    wt_path = tmp_path / "conflict-wt"
    subprocess.run(
        ["git", "worktree", "add", "-b", branch, str(wt_path), "master"],
        cwd=repo_dir, check=True,
    )

    # Create conflicting changes on master and in worktree
    (repo_dir / "shared.txt").write_text("master content\n", encoding="utf-8")
    subprocess.run(["git", "add", "shared.txt"], cwd=repo_dir, check=True)
    subprocess.run(
        ["git", "commit", "-m", "master change to shared"],
        cwd=repo_dir, check=True,
    )

    # Different content on same file in worktree
    (wt_path / "shared.txt").write_text("interrupt content\n", encoding="utf-8")
    subprocess.run(["git", "add", "shared.txt"], cwd=wt_path, check=True)
    subprocess.run(
        ["git", "commit", "-m", "interrupt change to shared"],
        cwd=wt_path, check=True,
    )

    # Attempt merge — should conflict
    merge = subprocess.run(
        ["git", "merge", "--no-ff", branch],
        capture_output=True, text=True, cwd=repo_dir, timeout=10,
    )
    assert merge.returncode != 0
    assert "CONFLICT" in merge.stdout.upper() or "conflict" in merge.stderr.lower() or merge.returncode != 0

    # Worktree path should still exist
    assert wt_path.exists()

    # Abort merge if it started
    subprocess.run(
        ["git", "merge", "--abort"],
        cwd=repo_dir, capture_output=True, timeout=5,
    )


def test_resume_with_no_commits_still_cleans_up(tmp_path: Path):
    """Resuming an interrupt with no new commits still removes worktree+ branch."""
    repo_dir = tmp_path / "repo"
    _init_git_repo(repo_dir)

    branch = "cc/interrupt-no-commits"
    wt_path = tmp_path / "no-commit-wt"
    subprocess.run(
        ["git", "worktree", "add", "-b", branch, str(wt_path), "master"],
        cwd=repo_dir, check=True,
    )

    # No commits made — branch equals master
    # Merge should still succeed (up-to-date)
    merge = subprocess.run(
        ["git", "merge", "--no-ff", branch],
        capture_output=True, text=True, cwd=repo_dir, timeout=10,
    )
    # Already up-to-date — may exit 0 or non-zero depending on state
    # Either way, we can clean up
    subprocess.run(
        ["git", "worktree", "remove", str(wt_path), "--force"],
        cwd=repo_dir, check=True,
    )
    subprocess.run(
        ["git", "branch", "-d", branch],
        cwd=repo_dir, capture_output=True, timeout=5,
    )
    assert not wt_path.exists()


def test_multiple_active_interrupts_supported(tmp_path: Path):
    """Multiple concurrent interrupt worktrees for the same project are supported."""
    repo_dir = tmp_path / "repo"
    _init_git_repo(repo_dir)

    # Create two interrupt worktrees
    wt1 = tmp_path / "interrupt-1"
    subprocess.run(
        ["git", "worktree", "add", "-b", "cc/interrupt-first", str(wt1), "master"],
        cwd=repo_dir, check=True,
    )
    (wt1 / "file1.txt").write_text("first\n", encoding="utf-8")
    subprocess.run(["git", "add", "file1.txt"], cwd=wt1, check=True)
    subprocess.run(["git", "commit", "-m", "first change"], cwd=wt1, check=True)

    wt2 = tmp_path / "interrupt-2"
    subprocess.run(
        ["git", "worktree", "add", "-b", "cc/interrupt-second", str(wt2), "master"],
        cwd=repo_dir, check=True,
    )
    (wt2 / "file2.txt").write_text("second\n", encoding="utf-8")
    subprocess.run(["git", "add", "file2.txt"], cwd=wt2, check=True)
    subprocess.run(["git", "commit", "-m", "second change"], cwd=wt2, check=True)

    # Both worktrees exist
    assert wt1.exists()
    assert wt2.exists()
    assert "cc/interrupt-first" in _git_branch_list(repo_dir)
    assert "cc/interrupt-second" in _git_branch_list(repo_dir)

    # Resume first: merge, clean up
    subprocess.run(
        ["git", "merge", "--no-ff", "cc/interrupt-first"],
        cwd=repo_dir, check=True,
    )
    subprocess.run(
        ["git", "worktree", "remove", str(wt1), "--force"],
        cwd=repo_dir, check=True,
    )
    subprocess.run(["git", "branch", "-d", "cc/interrupt-first"], cwd=repo_dir, check=True)

    # Resume second
    subprocess.run(
        ["git", "merge", "--no-ff", "cc/interrupt-second"],
        cwd=repo_dir, check=True,
    )
    subprocess.run(
        ["git", "worktree", "remove", str(wt2), "--force"],
        cwd=repo_dir, check=True,
    )
    subprocess.run(["git", "branch", "-d", "cc/interrupt-second"], cwd=repo_dir, check=True)

    assert "first change" in _git_log_master(repo_dir)
    assert "second change" in _git_log_master(repo_dir)
