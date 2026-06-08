"""Async Git operations service for the Command Center.

All git commands are run asynchronously via asyncio.create_subprocess_exec()
to avoid blocking the event loop.
"""

from __future__ import annotations

import asyncio
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from command_center.exceptions import (
    GitCommandError,
    GitDirtyError,
    GitMergeConflictError,
    GitNotFoundError,
    GitTimeoutError,
)


_GIT_ENV = {
    **os.environ,
    "GIT_TERMINAL_PROMPT": "0",
    "GIT_ASKPASS": "echo",
}

_DEFAULT_TIMEOUT = 10
_LONG_TIMEOUT = 30


@dataclass(frozen=True)
class GitStatusResult:
    """Result of a git status check."""

    dirty: bool
    modified_files: list[str]


@dataclass(frozen=True)
class WorktreeInfo:
    """Information about a git worktree."""

    path: str
    branch: str | None = None
    head: str | None = None
    dirty: bool = False


@dataclass(frozen=True)
class BranchInfo:
    """Information about a git branch."""

    name: str
    pushed: bool
    remote: str | None = None
    desc: str = ""


@dataclass(frozen=True)
class MergeResult:
    """Result of a git merge operation."""

    success: bool
    error: str | None = None
    conflict_files: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class PullResult:
    """Result of a git pull operation."""

    success: bool
    error: str | None = None
    behind_commits: int = 0


@dataclass(frozen=True)
class RepoConflictReport:
    """Conflict analysis for a repository sync check."""

    enabled: bool = True
    has_uncommitted_changes: bool = False
    uncommitted_conflicting_files: list[str] = field(default_factory=list)
    merge_conflicting_files: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    resolution_steps: list[str] = field(default_factory=list)

    @property
    def has_conflicts(self) -> bool:
        return bool(self.uncommitted_conflicting_files or self.merge_conflicting_files)


@dataclass(frozen=True)
class RepoSyncResult:
    """Result of checking if a repository needs to sync with remote."""

    needs_sync: bool
    behind_commits: int
    error: str | None = None
    conflicts: RepoConflictReport = field(default_factory=RepoConflictReport)


class GitService:
    """Async service for executing git commands.

    All methods use asyncio.create_subprocess_exec() to avoid blocking the event loop.
    """

    async def _run(
        self,
        repo_path: Path,
        *args: str,
        timeout: int = _DEFAULT_TIMEOUT,
        check: bool = False,
    ) -> tuple[int, str, str]:
        """Run a git command asynchronously.

        Returns (returncode, stdout, stderr).
        """
        proc = await asyncio.create_subprocess_exec(
            "git",
            *args,
            cwd=str(repo_path),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=_GIT_ENV,
        )
        try:
            stdout_data, stderr_data = await asyncio.wait_for(
                proc.communicate(), timeout=timeout
            )
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            raise GitTimeoutError(
                f"git command timed out after {timeout}s",
                command=" ".join(args),
            )

        stdout = stdout_data.decode("utf-8", errors="replace")
        stderr = stderr_data.decode("utf-8", errors="replace")

        if check and proc.returncode != 0:
            raise GitCommandError(
                f"git {' '.join(args)} failed: {stderr or stdout}",
                command=" ".join(args),
                stdout=stdout,
                stderr=stderr,
                returncode=proc.returncode,
            )

        return proc.returncode, stdout, stderr

    # ── Repository Checks ─────────────────────────────────────────────────

    async def is_repo(self, repo_path: Path) -> bool:
        """Check if a directory is a git repository."""
        return (repo_path / ".git").exists()

    async def check_repo(self, repo_path: Path) -> None:
        """Raise if the path is not a git repository."""
        if not await self.is_repo(repo_path):
            raise GitNotFoundError(f"Not a git repository: {repo_path}")

    async def is_dirty(self, repo_path: Path) -> bool:
        """Return True if the working tree has uncommitted changes."""
        returncode, stdout, _ = await self._run(
            repo_path, "status", "--porcelain", timeout=_DEFAULT_TIMEOUT
        )
        if returncode != 0:
            raise GitCommandError("git status failed", command="status --porcelain")
        return bool(stdout.strip())

    async def status(self, repo_path: Path) -> GitStatusResult:
        """Get detailed status of the working tree."""
        returncode, stdout, _ = await self._run(
            repo_path, "status", "--porcelain", timeout=_DEFAULT_TIMEOUT
        )
        if returncode != 0:
            raise GitCommandError("git status failed", command="status --porcelain")
        lines = [line for line in stdout.splitlines() if line.strip()]
        # Parse porcelain format: "XY filename" or "X filename" for renames
        # The first two characters are status codes, then a space, then the filename
        files = []
        for line in lines:
            if len(line) > 3 and line[2] == " ":
                files.append(line[3:])
            else:
                files.append(line.strip())
        return GitStatusResult(
            dirty=bool(lines),
            modified_files=files,
        )

    # ── Branch Operations ─────────────────────────────────────────────────

    async def branch_exists(self, repo_path: Path, branch: str) -> bool:
        """Check if a branch exists locally."""
        returncode, _, _ = await self._run(
            repo_path,
            "show-ref",
            "--verify",
            "--quiet",
            f"refs/heads/{branch}",
            timeout=_DEFAULT_TIMEOUT,
        )
        return returncode == 0

    async def branch_delete(self, repo_path: Path, branch: str, force: bool = False) -> None:
        """Delete a branch."""
        flag = "-D" if force else "-d"
        await self._run(
            repo_path, "branch", flag, branch, timeout=_DEFAULT_TIMEOUT, check=False
        )

    async def branch_list(
        self,
        repo_path: Path,
        no_merged: str = "master",
        format_str: str = "%(refname:short)|%(upstream:short)",
    ) -> list[BranchInfo]:
        """List branches not merged into the base branch."""
        returncode, stdout, _ = await self._run(
            repo_path,
            "branch",
            "--no-merged",
            no_merged,
            f"--format={format_str}",
            timeout=_DEFAULT_TIMEOUT,
        )
        if returncode != 0:
            return []

        branches: list[BranchInfo] = []
        for line in stdout.splitlines():
            line = line.strip()
            if not line or line.startswith("*"):
                continue
            parts = line.split("|")
            name = parts[0].lstrip("*").strip()
            remote = parts[1].strip() if len(parts) > 1 and parts[1] else None
            branches.append(
                BranchInfo(name=name, pushed=remote is not None, remote=remote)
            )
        return branches

    async def log_one(self, repo_path: Path, branch: str) -> str:
        """Get the commit subject for the latest commit on a branch."""
        returncode, stdout, _ = await self._run(
            repo_path, "log", "-1", "--format=%s", branch, timeout=_DEFAULT_TIMEOUT
        )
        if returncode != 0:
            return ""
        return stdout.strip()

    async def symbolic_ref(self, repo_path: Path) -> str:
        """Get the current branch name."""
        returncode, stdout, _ = await self._run(
            repo_path, "symbolic-ref", "--short", "HEAD", timeout=_DEFAULT_TIMEOUT
        )
        if returncode != 0:
            raise GitCommandError(
                "Unable to detect current branch", command="symbolic-ref --short HEAD"
            )
        return stdout.strip()

    async def rev_parse_upstream(self, repo_path: Path, branch: str) -> str | None:
        """Get the upstream tracking branch name."""
        returncode, stdout, _ = await self._run(
            repo_path,
            "rev-parse",
            "--abbrev-ref",
            f"{branch}@{{upstream}}",
            timeout=_DEFAULT_TIMEOUT,
        )
        if returncode != 0:
            return None
        return stdout.strip()

    async def rev_parse(self, repo_path: Path, ref: str) -> str | None:
        """Resolve a reference to its SHA."""
        returncode, stdout, _ = await self._run(
            repo_path, "rev-parse", "--verify", ref, timeout=_DEFAULT_TIMEOUT
        )
        if returncode != 0:
            return None
        return stdout.strip()

    async def log_commits(self, repo_path: Path, range_spec: str) -> list[str]:
        """List commits in a range, one per line."""
        returncode, stdout, _ = await self._run(
            repo_path, "log", range_spec, "--oneline", timeout=_DEFAULT_TIMEOUT
        )
        if returncode != 0:
            return []
        return [line for line in stdout.splitlines() if line.strip()]

    # ── Worktree Operations ───────────────────────────────────────────────

    async def worktree_list(self, repo_path: Path) -> list[WorktreeInfo]:
        """List all git worktrees for a repository."""
        returncode, stdout, _ = await self._run(
            repo_path, "worktree", "list", "--porcelain", timeout=_DEFAULT_TIMEOUT
        )
        if returncode != 0:
            return []

        worktrees: list[WorktreeInfo] = []
        current: dict[str, str] = {}
        for line in stdout.splitlines():
            if line.startswith("worktree "):
                if current:
                    worktrees.append(
                        WorktreeInfo(
                            path=current.get("path", ""),
                            branch=current.get("branch"),
                            head=current.get("head"),
                        )
                    )
                current = {"path": line.split(" ", 1)[1]}
            elif line.startswith("branch "):
                current["branch"] = line.split("refs/heads/", 1)[-1]
            elif line.startswith("HEAD "):
                current["head"] = line.split(" ", 1)[1]
        if current:
            worktrees.append(
                WorktreeInfo(
                    path=current.get("path", ""),
                    branch=current.get("branch"),
                    head=current.get("head"),
                )
            )

        # Check dirty status for each non-master worktree
        for wt in worktrees:
            if wt.branch == "master":
                continue
            try:
                dirty = await self.is_dirty(Path(wt.path))
                # Recreate with dirty flag (dataclass is frozen)
                idx = worktrees.index(wt)
                worktrees[idx] = WorktreeInfo(
                    path=wt.path,
                    branch=wt.branch,
                    head=wt.head,
                    dirty=dirty,
                )
            except GitCommandError:
                pass

        return worktrees

    async def worktree_add(
        self, repo_path: Path, branch: str, path: str, base: str = "master"
    ) -> None:
        """Create a new worktree with a new branch."""
        await self._run(
            repo_path,
            "worktree",
            "add",
            "-b",
            branch,
            path,
            base,
            timeout=_LONG_TIMEOUT,
            check=True,
        )

    async def worktree_remove(
        self, repo_path: Path, path: str, force: bool = True
    ) -> None:
        """Remove a worktree."""
        args = ["worktree", "remove"]
        if force:
            args.append("--force")
        args.append(path)
        await self._run(repo_path, *args, timeout=_LONG_TIMEOUT, check=False)

    # ── Merge Operations ──────────────────────────────────────────────────

    async def merge(self, repo_path: Path, branch: str, no_ff: bool = True) -> MergeResult:
        """Merge a branch into the current branch.

        Returns a MergeResult. On conflict, the merge is NOT aborted automatically
        so the caller can inspect the state.
        """
        args = ["merge"]
        if no_ff:
            args.append("--no-ff")
        args.append(branch)

        returncode, stdout, stderr = await self._run(
            repo_path, *args, timeout=_LONG_TIMEOUT
        )
        if returncode == 0:
            return MergeResult(success=True)

        combined = stdout + stderr
        if "CONFLICT" in combined or "Automatic merge failed" in combined:
            # Try to extract conflicted files
            conflict_files = await self._extract_conflict_files(repo_path)
            return MergeResult(
                success=False,
                error=stderr.strip() or stdout.strip() or "Merge conflict",
                conflict_files=conflict_files,
            )

        return MergeResult(
            success=False,
            error=stderr.strip() or stdout.strip() or "Merge failed",
        )

    async def merge_abort(self, repo_path: Path) -> None:
        """Abort an in-progress merge."""
        await self._run(
            repo_path, "merge", "--abort", timeout=_DEFAULT_TIMEOUT, check=False
        )

    async def _extract_conflict_files(self, repo_path: Path) -> list[str]:
        """Extract list of conflicted files from current merge state."""
        returncode, stdout, _ = await self._run(
            repo_path, "diff", "--name-only", "--diff-filter=U", timeout=_DEFAULT_TIMEOUT
        )
        if returncode != 0:
            return []
        return [line.strip() for line in stdout.splitlines() if line.strip()]

    async def merge_tree_conflicts(
        self, repo_path: Path, branch_name: str, upstream_name: str
    ) -> tuple[list[str], list[str]]:
        """Check for merge conflicts between two branches without merging.

        Returns (conflict_files, notes).
        """
        returncode, stdout, stderr = await self._run(
            repo_path,
            "merge-tree",
            "--write-tree",
            branch_name,
            upstream_name,
            timeout=_DEFAULT_TIMEOUT,
        )

        notes: list[str] = []
        if returncode not in (0, 1):
            notes.append(stderr.strip() or "git merge-tree failed")
            return [], notes

        conflicts: list[str] = []
        merged_output = "\n".join([stdout, stderr])
        for line in merged_output.splitlines():
            match = re.search(r"Merge conflict in (.+)$", line)
            if match:
                conflicts.append(match.group(1).strip())

        if returncode == 1 and not conflicts:
            notes.append("merge-tree reported conflicts but no file names were parsed")

        return sorted(set(conflicts)), notes

    # ── Remote Operations ─────────────────────────────────────────────────

    async def remote_exists(self, repo_path: Path, name: str = "origin") -> bool:
        """Check if a remote is configured."""
        returncode, _, _ = await self._run(
            repo_path, "remote", "get-url", name, timeout=_DEFAULT_TIMEOUT
        )
        return returncode == 0

    async def fetch(self, repo_path: Path, remote: str, ref: str) -> None:
        """Fetch from a remote."""
        await self._run(
            repo_path, "fetch", remote, ref, timeout=_LONG_TIMEOUT, check=True
        )

    async def fetch_quiet(self, repo_path: Path) -> None:
        """Fetch from all remotes quietly."""
        await self._run(
            repo_path, "fetch", "--quiet", timeout=_LONG_TIMEOUT, check=True
        )

    # ── Pull Operations ───────────────────────────────────────────────────

    async def pull_fast_forward(self, repo_path: Path, upstream: str) -> None:
        """Pull using fast-forward only."""
        await self._run(
            repo_path, "merge", "--ff-only", upstream, timeout=_LONG_TIMEOUT, check=True
        )

    async def pull_merge(self, repo_path: Path, upstream: str) -> None:
        """Pull using merge."""
        await self._run(
            repo_path,
            "-c",
            "pull.rebase=false",
            "merge",
            "--no-edit",
            upstream,
            timeout=_LONG_TIMEOUT,
            check=True,
        )

    async def pull_auto(self, repo_path: Path) -> tuple[str, bool]:
        """Attempt to auto-pull a repository.

        Returns (outcome_tag, success).
        outcome_tag is one of: "AUTO_PULL", "AUTO_PULL_CONFLICT", "AUTO_PULL_ERR".
        """
        # Try fast-forward first
        try:
            await self._run(
                repo_path, "pull", "--ff-only", timeout=_LONG_TIMEOUT, check=True
            )
            return "AUTO_PULL", True
        except GitCommandError:
            pass

        # Try regular pull
        try:
            await self._run(
                repo_path, "pull", "--no-edit", timeout=_LONG_TIMEOUT, check=True
            )
            return "AUTO_PULL", True
        except GitCommandError as e:
            combined = (e.stderr or "") + (e.stdout or "")
            if "specify how to reconcile" in combined:
                # Fallback to merge
                try:
                    await self._run(
                        repo_path,
                        "-c",
                        "pull.rebase=false",
                        "pull",
                        "--no-edit",
                        timeout=_LONG_TIMEOUT,
                        check=True,
                    )
                    return "AUTO_PULL", True
                except GitCommandError as e2:
                    combined = (e2.stderr or "") + (e2.stdout or "")

            if "CONFLICT" in combined or "Automatic merge failed" in combined:
                await self.merge_abort(repo_path)
                return "AUTO_PULL_CONFLICT", False

            return "AUTO_PULL_ERR", False

    # ── Diff / Rev Operations ─────────────────────────────────────────────

    async def diff_name_only(
        self, repo_path: Path, revision_range: str | None = None
    ) -> list[str]:
        """List files changed in a revision range."""
        args = ["diff", "--name-only"]
        if revision_range:
            args.append(revision_range)
        returncode, stdout, _ = await self._run(
            repo_path, *args, timeout=_DEFAULT_TIMEOUT
        )
        if returncode != 0:
            return []
        return [line.strip() for line in stdout.splitlines() if line.strip()]

    async def rev_list_count(self, repo_path: Path, range_spec: str) -> tuple[int, int]:
        """Count commits ahead/behind in a range.

        Returns (ahead, behind).
        """
        returncode, stdout, _ = await self._run(
            repo_path,
            "rev-list",
            "--left-right",
            "--count",
            range_spec,
            timeout=_DEFAULT_TIMEOUT,
        )
        if returncode != 0:
            raise GitCommandError(
                f"Unable to compare revisions: {range_spec}",
                command=f"rev-list --left-right --count {range_spec}",
            )
        parts = stdout.strip().split()
        if len(parts) != 2:
            raise GitCommandError(
                f"Unexpected rev-list output: {stdout!r}",
                command=f"rev-list --left-right --count {range_spec}",
            )
        return int(parts[0]), int(parts[1])

    async def rev_list_count_single(self, repo_path: Path, range_spec: str) -> int:
        """Count commits in a single range."""
        returncode, stdout, _ = await self._run(
            repo_path, "rev-list", "--count", range_spec, timeout=_DEFAULT_TIMEOUT
        )
        if returncode != 0:
            return 0
        return int(stdout.strip() or "0")

    # ── Sync Check ────────────────────────────────────────────────────────

    async def check_repository_sync(
        self, repo_path: Path, check_conflicts: bool = True
    ) -> RepoSyncResult:
        """Check if a repository needs to sync with its remote.

        This is a high-level operation that combines multiple git commands.
        """
        if not await self.is_repo(repo_path):
            return RepoSyncResult(
                needs_sync=False, behind_commits=0, error="not a git repository"
            )

        try:
            status = await self.status(repo_path)
            has_uncommitted_changes = status.dirty
        except GitCommandError as e:
            return RepoSyncResult(
                needs_sync=False, behind_commits=0, error=e.args[0]
            )

        try:
            await self.fetch_quiet(repo_path)
        except GitCommandError as e:
            return RepoSyncResult(
                needs_sync=False, behind_commits=0, error=e.stderr or "git fetch failed"
            )

        try:
            branch_name = await self.symbolic_ref(repo_path)
        except GitCommandError as e:
            return RepoSyncResult(
                needs_sync=False, behind_commits=0, error=e.args[0]
            )

        upstream_name = await self.rev_parse_upstream(repo_path, branch_name)
        if upstream_name is None:
            return RepoSyncResult(
                needs_sync=False,
                behind_commits=0,
                error="upstream tracking branch is not configured",
            )

        try:
            ahead, behind = await self.rev_list_count(
                repo_path, f"{branch_name}...{upstream_name}"
            )
        except GitCommandError as e:
            return RepoSyncResult(
                needs_sync=False, behind_commits=0, error=e.args[0]
            )

        if not check_conflicts:
            return RepoSyncResult(
                needs_sync=behind > 0,
                behind_commits=behind,
                error=None,
                conflicts=RepoConflictReport(
                    enabled=False,
                    has_uncommitted_changes=has_uncommitted_changes,
                    resolution_steps=[],
                ),
            )

        notes: list[str] = []
        uncommitted_conflicting_files: list[str] = []
        merge_conflicting_files: list[str] = []

        if has_uncommitted_changes and behind > 0:
            local_changes = set(await self.diff_name_only(repo_path))
            upstream_changes = set(
                await self.diff_name_only(repo_path, f"{branch_name}..{upstream_name}")
            )
            uncommitted_conflicting_files = sorted(local_changes.intersection(upstream_changes))

        if behind > 0:
            merge_conflicting_files, merge_notes = await self.merge_tree_conflicts(
                repo_path, branch_name, upstream_name
            )
            notes.extend(merge_notes)

        return RepoSyncResult(
            needs_sync=behind > 0,
            behind_commits=behind,
            error=None,
            conflicts=RepoConflictReport(
                enabled=True,
                has_uncommitted_changes=has_uncommitted_changes,
                uncommitted_conflicting_files=uncommitted_conflicting_files,
                merge_conflicting_files=merge_conflicting_files,
                notes=notes,
            ),
        )

    # ── High-level Operations ─────────────────────────────────────────────

    async def merge_branch_and_cleanup(
        self, repo_path: Path, branch: str
    ) -> tuple[bool, str | None]:
        """Merge a branch into master and remove its linked worktree/branch.

        Returns (success, error_message). error_message is None on success.
        """
        await self.check_repo(repo_path)

        if not await self.branch_exists(repo_path, branch):
            return False, f"Branch '{branch}' check failed: does not exist"

        try:
            if await self.is_dirty(repo_path):
                return False, (
                    "Working tree is dirty — uncommitted changes exist on master. "
                    "Commit or stash them before merging."
                )
        except GitCommandError:
            return False, "Failed to check working tree status"

        try:
            result = await self.merge(repo_path, branch, no_ff=True)
            if not result.success:
                return False, f"Merge failed: {result.error}"
        except GitCommandError as e:
            return False, f"Merge failed: {e.args[0]}"

        # Pull from origin/master
        try:
            await self.pull_from_origin_master(repo_path)
        except GitCommandError as e:
            return False, e.args[0]

        # Find and remove worktree
        try:
            worktrees = await self.worktree_list(repo_path)
            for wt in worktrees:
                if wt.branch == branch:
                    await self.worktree_remove(repo_path, wt.path)
                    break
        except GitCommandError:
            pass

        # Delete branch
        try:
            await self.branch_delete(repo_path, branch, force=False)
        except GitCommandError:
            pass

        return True, None

    async def pull_from_origin_master(self, repo_path: Path) -> None:
        """Fetch and pull from origin/master.

        Safe to call when there is no remote configured — returns silently.
        If pull produces merge conflicts, aborts the merge and raises.
        """
        if not await self.remote_exists(repo_path, "origin"):
            return

        try:
            await self.fetch(repo_path, "origin", "master")
        except GitCommandError:
            # Fetch failed (network, auth) — non-fatal, log and continue
            return

        behind = await self.rev_list_count_single(repo_path, "HEAD..origin/master")
        if behind == 0:
            return

        # Try fast-forward first
        try:
            await self.pull_fast_forward(repo_path, "origin/master")
            return
        except GitCommandError:
            pass

        # Try explicit merge
        try:
            await self.pull_merge(repo_path, "origin/master")
            return
        except GitCommandError as e:
            # Conflict — abort and raise
            await self.merge_abort(repo_path)
            raise GitMergeConflictError(
                f"Merge conflict while pulling from origin/master ({behind} commits behind). "
                "Resolve manually with: git pull origin master",
                command="merge origin/master",
                stderr=e.stderr,
                returncode=e.returncode,
            )

    async def get_git_status(
        self, repo_path: Path, branch_msgs: dict[str, str] | None = None
    ) -> dict:
        """Return git worktrees and unmerged branches for a project path.

        branch_msgs: optional mapping of branch_name → description from dashboard messages.
        """
        result: dict = {"worktrees": [], "branches": []}

        if not await self.is_repo(repo_path):
            return result

        try:
            worktrees = await self.worktree_list(repo_path)
            result["worktrees"] = [
                {
                    "path": wt.path,
                    "branch": wt.branch,
                    "head": wt.head,
                    "dirty": wt.dirty,
                    "desc": branch_msgs.get(wt.branch, "") if branch_msgs else "",
                }
                for wt in worktrees
            ]
        except GitCommandError:
            pass

        try:
            branches = await self.branch_list(repo_path, no_merged="master")
            for branch in branches:
                desc = ""
                if branch_msgs and branch.name in branch_msgs:
                    desc = branch_msgs[branch.name]
                else:
                    try:
                        desc = await self.log_one(repo_path, branch.name)
                    except GitCommandError:
                        pass

                result["branches"].append(
                    {
                        "name": branch.name,
                        "pushed": branch.pushed,
                        "remote": branch.remote,
                        "desc": desc,
                    }
                )
        except GitCommandError:
            pass

        return result
