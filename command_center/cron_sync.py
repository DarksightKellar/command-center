"""Cron-time repository sync checks and notification message creation."""

from __future__ import annotations

import subprocess
from pathlib import Path

from command_center.db import Database
from command_center.messages import MessageStore
from command_center.projects import ProjectStore
from command_center.repo_sync import check_repository_sync
from command_center.sync_notifications import SyncDetectionResult, send_sync_needed_message


def _git_stdout(repo_path: str, *args: str) -> str | None:
    proc = subprocess.run(
        ["git", *args],
        cwd=repo_path,
        capture_output=True,
        text=True,
        timeout=10,
    )
    if proc.returncode != 0:
        return None
    return proc.stdout.strip()


def _sync_event_id(project_id: int, local_path: str, branch_name: str, behind_commits: int) -> str:
    upstream_sha = _git_stdout(local_path, "rev-parse", f"{branch_name}@{{upstream}}")
    if upstream_sha:
        return f"{project_id}:{branch_name}:{upstream_sha}"
    return f"{project_id}:{branch_name}:behind-{behind_commits}"


async def run_sync_detection_pass(db_path: Path, check_conflicts: bool = True) -> list[str]:
    """Run repository sync checks for all projects and enqueue sync-needed messages.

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

        result = check_repository_sync(project.local_path, check_conflicts=check_conflicts)
        if result.error:
            lines.append(f"  SYNC_ERR project #{project.id} ({project.name}): {result.error}")
            continue

        if not result.needs_sync:
            continue

        branch_name = _git_stdout(project.local_path, "symbolic-ref", "--short", "HEAD") or "unknown"
        sync_event_id = _sync_event_id(project.id, project.local_path, branch_name, result.behind_commits)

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
                f"  SYNC_MSG project #{project.id} ({project.name}): behind {result.behind_commits} commits"
            )

    return lines
