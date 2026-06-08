"""Worktree business logic layer."""

import logging
from pathlib import Path
from typing import Optional, Sequence

from command_center.db import Database
from command_center.exceptions import GitCommandError, GitNotFoundError
from command_center.git_service import GitService
from command_center.models import Worktree
from command_center.worktrees import WorktreeStore

logger = logging.getLogger(__name__)


class WorktreeService:
    """High-level worktree operations combining DB + git."""

    def __init__(self, db: Database) -> None:
        self._store = WorktreeStore(db)
        self._git = GitService()

    async def list_by_project(self, project_id: int) -> Sequence[Worktree]:
        return await self._store.list_by_project(project_id)

    async def list_all(
        self, status: Optional[str] = None, project_id: Optional[int] = None
    ) -> Sequence[Worktree]:
        return await self._store.list_all(status=status, project_id=project_id)

    async def get_by_id(self, wt_id: int) -> Optional[Worktree]:
        return await self._store.get_by_id(wt_id)

    async def get_active_for_project(self, project_id: int) -> Optional[Worktree]:
        return await self._store.get_active_for_project(project_id)

    async def find_by_path(self, path: str) -> Optional[Worktree]:
        return await self._store.find_by_path(path)

    async def create(self, worktree: Worktree) -> Worktree:
        return await self._store.create(worktree)

    async def delete(self, wt_id: int) -> None:
        await self._store.delete(wt_id)

    async def update_status(self, wt_id: int, status: str) -> None:
        await self._store.update_status(wt_id, status)

    async def create_interrupt(
        self,
        project_id: int,
        local_path: str,
        purpose: str,
        agent_name: str,
    ) -> Worktree:
        """Create an interrupt worktree from master.

        Raises:
            GitNotFoundError: If the path is not a git repo.
            GitCommandError: If the working tree is dirty or git commands fail.
        """
        repo_path = Path(local_path)
        if not await self._git.is_repo(repo_path):
            raise GitNotFoundError(f"Not a git repository: {local_path}")

        if await self._git.is_dirty(repo_path):
            raise GitCommandError(
                "Working tree has uncommitted changes. Commit or stash first.",
                command="git status",
            )

        import time
        timestamp = time.strftime("%Y%m%d-%H%M%S")
        suffix = 0
        branch = f"cc/interrupt-{timestamp}"
        wt_path = f"{local_path}-interrupt-{timestamp}"

        max_retries = 100
        while suffix < max_retries:
            if not await self._git.branch_exists(repo_path, branch):
                break
            suffix += 1
            branch = f"cc/interrupt-{timestamp}-{suffix:03d}"
            wt_path = f"{local_path}-interrupt-{timestamp}-{suffix:03d}"

        if suffix >= max_retries:
            raise GitCommandError("Too many branch name collisions", command="git branch")

        await self._git.worktree_add(repo_path, branch, wt_path, base="master")

        name = f"interrupt-{timestamp}"
        if suffix > 0:
            name = f"interrupt-{timestamp}-{suffix:03d}"

        return await self._store.create(
            Worktree(
                project_id=project_id,
                name=name,
                path=wt_path,
                branch=branch,
                purpose=purpose or "quick interrupt",
                agent_name=agent_name,
                status="active",
            )
        )

    async def resume_interrupt(
        self, project_id: int, local_path: str
    ) -> tuple[bool, str, int]:
        """Merge the most recent active interrupt and clean up.

        Returns (success, error_message, commits_merged).
        """
        wt = await self._store.get_active_for_project(project_id)
        if wt is None:
            return False, "No active interrupt worktree", 0

        repo_path = Path(local_path)
        branch = wt.branch
        wt_path = wt.path

        # Check for uncommitted changes
        uncommitted = False
        wt_path_obj = Path(wt_path)
        if wt_path_obj.exists():
            try:
                if await self._git.is_dirty(wt_path_obj):
                    uncommitted = True
            except GitCommandError:
                logger.warning("Failed to check dirty status for worktree at %s", wt_path)

        if uncommitted:
            return False, (
                f"Interrupt worktree has uncommitted changes.\n"
                f"Worktree path: {wt_path}\n"
                f"Either commit your changes or discard them."
            ), 0

        # Check commits on top of master
        commits = 0
        try:
            log_lines = await self._git.log_commits(repo_path, f"master..{branch}")
            commits = len(log_lines)
        except GitCommandError:
            pass

        # Merge
        try:
            result = await self._git.merge(repo_path, branch, no_ff=True)
            if not result.success:
                await self._git.merge_abort(repo_path)
                return False, f"Merge conflict: {result.error}", 0
        except GitCommandError:
            return False, "Merge failed", 0

        # Pull origin/master
        try:
            await self._git.pull_from_origin_master(repo_path)
        except GitCommandError as e:
            return False, str(e), 0

        # Remove worktree
        try:
            await self._git.worktree_remove(repo_path, wt_path, force=True)
        except GitCommandError:
            logger.warning("Failed to remove worktree at %s", wt_path)

        # Remove branch
        try:
            await self._git.branch_delete(repo_path, branch, force=False)
        except GitCommandError:
            logger.warning("Failed to remove branch %s", branch)

        # Update DB
        await self._store.update_status(wt.id, "merged")

        return True, "", commits

    async def abandon_interrupt(
        self, project_id: int, local_path: str
    ) -> tuple[bool, str]:
        """Discard the most recent active interrupt worktree without merging.

        Returns (success, branch_name).
        """
        wt = await self._store.get_active_for_project(project_id)
        if wt is None:
            return False, ""

        repo_path = Path(local_path)
        branch = wt.branch
        wt_path = wt.path

        try:
            await self._git.worktree_remove(repo_path, wt_path, force=True)
        except GitCommandError:
            pass

        try:
            await self._git.branch_delete(repo_path, branch, force=True)
        except GitCommandError:
            pass

        await self._store.update_status(wt.id, "abandoned")

        return True, branch
