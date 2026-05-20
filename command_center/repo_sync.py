"""Repository remote synchronization checks."""

from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path


_CONFLICT_STEPS = [
    "Stash or commit local changes before pulling.",
    "Pull latest changes from remote.",
    "Resolve conflicting files manually.",
    "Run tests and validate behavior.",
    "Commit the merge resolution.",
    "See git merge docs for details: https://git-scm.com/docs/git-merge",
]


@dataclass(frozen=True)
class RepoConflictReport:
    enabled: bool = True
    has_uncommitted_changes: bool = False
    uncommitted_conflicting_files: list[str] = field(default_factory=list)
    merge_conflicting_files: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    resolution_steps: list[str] = field(default_factory=lambda: list(_CONFLICT_STEPS))

    @property
    def has_conflicts(self) -> bool:
        return bool(self.uncommitted_conflicting_files or self.merge_conflicting_files)


@dataclass(frozen=True)
class RepoSyncResult:
    needs_sync: bool
    behind_commits: int
    error: str | None = None
    conflicts: RepoConflictReport = field(default_factory=RepoConflictReport)


def _run_git(repo_path: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=str(repo_path),
        text=True,
        capture_output=True,
        timeout=10,
        env={
            **os.environ,
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_ASKPASS": "echo",
        },
    )


def _list_changed_files(repo_path: Path, revision_range: str | None = None) -> list[str]:
    args = ["diff", "--name-only"]
    if revision_range:
        args.append(revision_range)
    proc = _run_git(repo_path, *args)
    if proc.returncode != 0:
        return []
    return [line.strip() for line in proc.stdout.splitlines() if line.strip()]


def _detect_merge_conflicts(repo_path: Path, branch_name: str, upstream_name: str) -> tuple[list[str], list[str]]:
    notes: list[str] = []
    merge_tree = _run_git(repo_path, "merge-tree", "--write-tree", branch_name, upstream_name)

    if merge_tree.returncode not in (0, 1):
        notes.append(merge_tree.stderr.strip() or "git merge-tree failed")
        return [], notes

    conflicts: list[str] = []
    merged_output = "\n".join([merge_tree.stdout, merge_tree.stderr])
    for line in merged_output.splitlines():
        match = re.search(r"Merge conflict in (.+)$", line)
        if match:
            conflicts.append(match.group(1).strip())

    if merge_tree.returncode == 1 and not conflicts:
        notes.append("merge-tree reported conflicts but no file names were parsed")

    return sorted(set(conflicts)), notes


def check_repository_sync(local_path: str, check_conflicts: bool = True) -> RepoSyncResult:
    repo_path = Path(local_path)

    if not (repo_path / ".git").exists():
        return RepoSyncResult(needs_sync=False, behind_commits=0, error="not a git repository")

    dirty = _run_git(repo_path, "status", "--porcelain")
    if dirty.returncode != 0:
        return RepoSyncResult(needs_sync=False, behind_commits=0, error=dirty.stderr.strip() or "git status failed")
    has_uncommitted_changes = bool(dirty.stdout.strip())

    fetch = _run_git(repo_path, "fetch", "--quiet")
    if fetch.returncode != 0:
        return RepoSyncResult(needs_sync=False, behind_commits=0, error=fetch.stderr.strip() or "git fetch failed")

    current_branch = _run_git(repo_path, "symbolic-ref", "--short", "HEAD")
    if current_branch.returncode != 0:
        return RepoSyncResult(needs_sync=False, behind_commits=0, error=current_branch.stderr.strip() or "unable to detect current branch")
    branch_name = current_branch.stdout.strip()

    upstream = _run_git(repo_path, "rev-parse", "--abbrev-ref", f"{branch_name}@{{upstream}}")
    if upstream.returncode != 0:
        return RepoSyncResult(needs_sync=False, behind_commits=0, error="upstream tracking branch is not configured")
    upstream_name = upstream.stdout.strip()

    counts = _run_git(repo_path, "rev-list", "--left-right", "--count", f"{branch_name}...{upstream_name}")
    if counts.returncode != 0:
        return RepoSyncResult(needs_sync=False, behind_commits=0, error=counts.stderr.strip() or "unable to compare branch with upstream")

    parts = counts.stdout.strip().split()
    if len(parts) != 2:
        return RepoSyncResult(needs_sync=False, behind_commits=0, error="unexpected rev-list output")

    behind_commits = int(parts[1])
    if not check_conflicts:
        return RepoSyncResult(
            needs_sync=behind_commits > 0,
            behind_commits=behind_commits,
            error=None,
            conflicts=RepoConflictReport(enabled=False, has_uncommitted_changes=has_uncommitted_changes, resolution_steps=[]),
        )

    notes: list[str] = []
    uncommitted_conflicting_files: list[str] = []
    merge_conflicting_files: list[str] = []

    if has_uncommitted_changes and behind_commits > 0:
        local_changes = set(_list_changed_files(repo_path))
        upstream_changes = set(_list_changed_files(repo_path, f"{branch_name}..{upstream_name}"))
        uncommitted_conflicting_files = sorted(local_changes.intersection(upstream_changes))

    if behind_commits > 0:
        merge_conflicting_files, merge_notes = _detect_merge_conflicts(repo_path, branch_name, upstream_name)
        notes.extend(merge_notes)

    return RepoSyncResult(
        needs_sync=behind_commits > 0,
        behind_commits=behind_commits,
        error=None,
        conflicts=RepoConflictReport(
            enabled=True,
            has_uncommitted_changes=has_uncommitted_changes,
            uncommitted_conflicting_files=uncommitted_conflicting_files,
            merge_conflicting_files=merge_conflicting_files,
            notes=notes,
        ),
    )
