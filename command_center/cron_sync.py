"""Cron-time repository sync checks and notification message creation."""

from __future__ import annotations

import subprocess
from pathlib import Path

import logging

from command_center.db import Database
from command_center.messages import MessageStore
from command_center.projects import ProjectStore
from command_center.repo_sync import check_repository_sync
from command_center.sync_notifications import SyncDetectionResult, send_sync_needed_message

logger = logging.getLogger(__name__)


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


def _git_pull_auto(repo_path: str) -> tuple[str, bool]:
    """Attempt to auto-pull a repository. Returns (outcome_tag, success).

    outcome_tag is one of: "AUTO_PULL", "AUTO_PULL_CONFLICT", "AUTO_PULL_ERR"
    """
    # Try fast-forward pull first (safest, no merge commit)
    ff = subprocess.run(
        ["git", "pull", "--ff-only"],
        cwd=repo_path,
        capture_output=True,
        text=True,
        timeout=30,
    )
    if ff.returncode == 0:
        logger.info("Auto-pull (fast-forward) succeeded for %s", repo_path)
        return "AUTO_PULL", True

    # --ff-only failed; try a regular pull respecting the user's git config
    pull = subprocess.run(
        ["git", "pull", "--no-edit"],
        cwd=repo_path,
        capture_output=True,
        text=True,
        timeout=30,
    )
    if pull.returncode == 0:
        logger.info("Auto-pull (merge/rebase per config) succeeded for %s", repo_path)
        return "AUTO_PULL", True

    # If git refuses because pull.rebase is not configured, fall back to merge
    combined = pull.stdout + pull.stderr
    if "specify how to reconcile" in combined:
        pull = subprocess.run(
            ["git", "-c", "pull.rebase=false", "pull", "--no-edit"],
            cwd=repo_path,
            capture_output=True,
            text=True,
            timeout=30,
        )
        if pull.returncode == 0:
            logger.info("Auto-pull (merge fallback) succeeded for %s", repo_path)
            return "AUTO_PULL", True

    # Check if it's a merge conflict
    combined = pull.stdout + pull.stderr
    if "CONFLICT" in combined or "Automatic merge failed" in combined:
        logger.warning("Auto-pull conflict in %s, aborting merge", repo_path)
        subprocess.run(
            ["git", "merge", "--abort"],
            cwd=repo_path,
            capture_output=True,
            text=True,
            timeout=10,
        )
        return "AUTO_PULL_CONFLICT", False

    logger.error("Auto-pull failed for %s: %s", repo_path, pull.stderr.strip() or pull.stdout.strip())
    return "AUTO_PULL_ERR", False


def _sync_event_id(project_id: int, local_path: str, branch_name: str, behind_commits: int) -> str:
    upstream_sha = _git_stdout(local_path, "rev-parse", f"{branch_name}@{{upstream}}")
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

        result = check_repository_sync(project.local_path, check_conflicts=check_conflicts)
        if result.error:
            lines.append(f"  SYNC_ERR project #{project.id} ({project.name}): {result.error}")
            continue

        if not result.needs_sync:
            continue

        if auto_pull:
            outcome_tag, pull_ok = _git_pull_auto(project.local_path)
            lines.append(
                f"  {outcome_tag} project #{project.id} ({project.name})"
            )
            if pull_ok:
                # Pull succeeded — repo is now synced, no message needed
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
