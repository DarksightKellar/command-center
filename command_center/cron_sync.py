"""Cron-time repository sync checks and notification message creation."""

from __future__ import annotations

from pathlib import Path

import logging

from command_center.db import Database
from command_center.git_service import GitService
from command_center.messages import MessageStore
from command_center.projects import ProjectStore
from command_center.sync_notifications import SyncDetectionResult, send_sync_needed_message

logger = logging.getLogger(__name__)

_git_service = GitService()


async def _sync_event_id(
    project_id: int, local_path: str, branch_name: str, behind_commits: int
) -> str:
    upstream_sha = await _git_service.rev_parse(
        Path(local_path), f"{branch_name}@{{upstream}}"
    )
    if upstream_sha:
        return f"{project_id}:{branch_name}:{upstream_sha}"
    return f"{project_id}:{branch_name}:behind-{behind_commits}"


async def run_sync_detection_pass(
    db_path: Path,
    check_conflicts: bool = True,
    auto_pull: bool = True,
) -> list[str]:
    """Run repository sync checks for all projects and enqueue sync-needed messages.

    When *auto_pull* is True (default), repositories that are behind will be
    automatically pulled before any sync message is created.  Merge conflicts
    are aborted and logged; other pull failures are logged and the normal sync
    message is still created so the human can intervene.

    Returns human-readable status lines suitable for cron output.
    """
    db = Database(db_path)
    await db.initialize()

    pstore = ProjectStore(db)
    mstore = MessageStore(db)

    lines: list[str] = []
    projects = await pstore.list_all()

    for project in projects:
        if not project.id:
            continue

        repo_path = Path(project.local_path)
        result = await _git_service.check_repository_sync(
            repo_path, check_conflicts=check_conflicts
        )
        if result.error:
            lines.append(
                f"  SYNC_ERR project #{project.id} ({project.name}): {result.error}"
            )
            continue

        if not result.needs_sync:
            continue

        if auto_pull:
            outcome_tag, pull_ok = await _git_service.pull_auto(repo_path)
            lines.append(f"  {outcome_tag} project #{project.id} ({project.name})")
            if pull_ok:
                # Pull succeeded — repo is now synced, no message needed
                continue

        try:
            branch_name = await _git_service.symbolic_ref(repo_path)
        except GitCommandError:
            branch_name = "unknown"

        sync_event_id = await _sync_event_id(
            project.id, project.local_path, branch_name, result.behind_commits
        )

        detection = SyncDetectionResult(
            repository_name=project.name,
            branch=branch_name,
            behind_commits=result.behind_commits,
            sync_event_id=sync_event_id,
            has_conflicts=result.conflicts.has_conflicts,
        )
        created = await send_sync_needed_message(
            project_id=project.id,
            detection_result=detection,
            message_store=mstore,
        )
        if created is not None:
            lines.append(
                f"  SYNC_MSG project #{project.id} ({project.name}): "
                f"behind {result.behind_commits} commits"
            )

    return lines
