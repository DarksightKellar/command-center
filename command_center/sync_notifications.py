"""Generate and send project synchronization-needed messages."""

from __future__ import annotations

from dataclasses import dataclass
import time

from command_center.messages import MessageStore
from command_center.models import Message


_CONFLICT_HELP_URL = "https://git-scm.com/docs/git-merge"


@dataclass(frozen=True)
class SyncDetectionResult:
    repository_name: str
    branch: str
    behind_commits: int
    sync_event_id: str
    has_conflicts: bool = False


def mock_sync_detection_result(project_name: str) -> SyncDetectionResult:
    """Placeholder sync result for development/testing until detector wiring exists."""
    return SyncDetectionResult(
        repository_name=project_name,
        branch="main",
        behind_commits=2,
        sync_event_id=f"mock-{int(time.time())}",
        has_conflicts=False,
    )


async def send_sync_needed_message(
    project_id: int,
    detection_result: SyncDetectionResult,
    message_store: MessageStore,
) -> Message | None:
    """Create one sync-needed message per sync event.

    Returns created message, or None when deduped/no message needed.
    """
    if detection_result.behind_commits <= 0:
        return None

    event_marker = f"[sync-event:{detection_result.sync_event_id}]"
    existing = await message_store.list_by_project(project_id)
    for msg in existing:
        if event_marker in msg.content:
            return None

    content = _build_sync_needed_message(detection_result, event_marker)
    return await message_store.create(
        Message(
            project_id=project_id,
            sender_type="agent",
            agent_name="sync-bot",
            content=content,
        )
    )


def _build_sync_needed_message(result: SyncDetectionResult, event_marker: str) -> str:
    lines = [
        f"Repository '{result.repository_name}' is behind remote.",
        f"Branch: {result.branch}",
        f"Commits behind: {result.behind_commits}",
        "Next step: run `git pull` in your project directory.",
        event_marker,
    ]

    if result.has_conflicts:
        lines.append(
            "Conflicts may occur; see conflict resolution help: "
            f"{_CONFLICT_HELP_URL}"
        )

    return "\n".join(lines)
