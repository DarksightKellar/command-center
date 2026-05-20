import pytest
import pytest_asyncio

from command_center.db import Database
from command_center.messages import MessageStore
from command_center.models import Message, Project
from command_center.projects import ProjectStore
from command_center.sync_notifications import (
    SyncDetectionResult,
    mock_sync_detection_result,
    send_sync_needed_message,
)


@pytest_asyncio.fixture
async def stores(tmp_path):
    db = Database(tmp_path / "test.db")
    await db.initialize()
    pstore = ProjectStore(db)
    mstore = MessageStore(db)
    project = await pstore.create(
        Project(name="repo-alpha", repo_url="git@example.com/repo-alpha.git", local_path="/tmp/repo-alpha")
    )
    return project, mstore


@pytest.mark.asyncio
async def test_send_sync_needed_message_contains_required_fields(stores):
    project, mstore = stores
    result = SyncDetectionResult(
        repository_name="repo-alpha",
        branch="main",
        behind_commits=3,
        sync_event_id="evt-1",
        has_conflicts=True,
    )

    created = await send_sync_needed_message(
        project_id=project.id,
        detection_result=result,
        message_store=mstore,
    )

    assert created is not None
    assert created.sender_type == "agent"
    assert "repo-alpha" in created.content
    assert "main" in created.content
    assert "3" in created.content
    assert "git pull" in created.content
    assert "[sync-event:evt-1]" in created.content
    assert "https://git-scm.com/docs/git-merge" in created.content


@pytest.mark.asyncio
async def test_send_sync_needed_message_deduplicates_per_event(stores):
    project, mstore = stores
    result = SyncDetectionResult(
        repository_name="repo-alpha",
        branch="main",
        behind_commits=2,
        sync_event_id="evt-2",
        has_conflicts=False,
    )

    first = await send_sync_needed_message(
        project_id=project.id,
        detection_result=result,
        message_store=mstore,
    )
    second = await send_sync_needed_message(
        project_id=project.id,
        detection_result=result,
        message_store=mstore,
    )

    assert first is not None
    assert second is None
    all_messages = await mstore.list_by_project(project.id)
    sync_messages = [m for m in all_messages if "[sync-event:evt-2]" in m.content]
    assert len(sync_messages) == 1


@pytest.mark.asyncio
async def test_send_sync_needed_message_skips_when_not_behind(stores):
    project, mstore = stores
    result = SyncDetectionResult(
        repository_name="repo-alpha",
        branch="main",
        behind_commits=0,
        sync_event_id="evt-3",
        has_conflicts=False,
    )

    created = await send_sync_needed_message(
        project_id=project.id,
        detection_result=result,
        message_store=mstore,
    )

    assert created is None
    all_messages = await mstore.list_by_project(project.id)
    assert all_messages == []


def test_mock_sync_detection_result_is_dev_placeholder():
    mock = mock_sync_detection_result("repo-dev")

    assert mock.repository_name == "repo-dev"
    assert mock.branch == "main"
    assert mock.behind_commits > 0
    assert mock.sync_event_id.startswith("mock-")
