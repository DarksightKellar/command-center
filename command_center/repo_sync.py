"""Repository remote synchronization checks.

This module is a thin compatibility layer over git_service.GitService.
New code should use GitService directly.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from command_center.git_service import GitService, RepoConflictReport, RepoSyncResult
from command_center.exceptions import GitCommandError

# Re-export dataclasses for backward compatibility
__all__ = [
    "RepoConflictReport",
    "RepoSyncResult",
    "check_repository_sync",
]

# Singleton instance for sync usage
_git_service = GitService()


def check_repository_sync(local_path: str, check_conflicts: bool = True) -> RepoSyncResult:
    """Check if a repository needs to sync with its remote.

    Synchronous wrapper over GitService.check_repository_sync().
    New async code should use GitService directly.
    """
    repo_path = Path(local_path)

    async def _check() -> RepoSyncResult:
        if not await _git_service.is_repo(repo_path):
            return RepoSyncResult(needs_sync=False, behind_commits=0, error="not a git repository")
        return await _git_service.check_repository_sync(repo_path, check_conflicts=check_conflicts)

    try:
        return asyncio.run(_check())
    except (OSError, ValueError, GitCommandError) as e:
        return RepoSyncResult(
            needs_sync=False, behind_commits=0, error=str(e)
        )
    except Exception as e:
        return RepoSyncResult(
            needs_sync=False, behind_commits=0, error=f"Unexpected: {e}"
        )
