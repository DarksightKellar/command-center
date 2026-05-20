"""Tests for message operations."""

import pytest
import pytest_asyncio
from command_center.db import Database
from command_center.projects import ProjectStore
from command_center.messages import MessageStore
from command_center.models import Project, Message


@pytest_asyncio.fixture
async def stores(tmp_path):
    db = Database(tmp_path / "test.db")
    await db.initialize()
    pstore = ProjectStore(db)
    mstore = MessageStore(db)
    project = await pstore.create(
        Project(name="msg-test", repo_url="", local_path="/tmp/msg")
    )
    return project, mstore


@pytest.mark.asyncio
async def test_create_message(stores):
    """Creating a message returns it with an id and correct fields."""
    project, mstore = stores
    msg = await mstore.create(
        Message(
            project_id=project.id,
            agent_name="builder",
            sender_type="agent",
            content="I'm blocked on the API key setup.",
        )
    )
    assert msg.id is not None
    assert msg.sender_type == "agent"
    assert msg.agent_name == "builder"
    assert msg.is_read is False


@pytest.mark.asyncio
async def test_list_messages_by_project(stores):
    """list_by_project returns messages for the project, newest first."""
    project, mstore = stores
    await mstore.create(
        Message(
            project_id=project.id,
            sender_type="agent",
            content="First message",
        )
    )
    await mstore.create(
        Message(
            project_id=project.id,
            sender_type="user",
            content="Second message",
        )
    )
    msgs = await mstore.list_by_project(project.id)
    assert len(msgs) == 2
    assert msgs[0].content == "Second message"


@pytest.mark.asyncio
async def test_list_unread_messages(stores):
    """list_unread returns only unread messages across all projects."""
    project, mstore = stores
    await mstore.create(
        Message(
            project_id=project.id,
            sender_type="agent",
            content="Unread message",
        )
    )
    read_msg = await mstore.create(
        Message(
            project_id=project.id,
            sender_type="agent",
            content="Read message",
        )
    )
    await mstore.mark_read(read_msg.id)

    unread = await mstore.list_unread()
    assert len(unread) == 1
    assert unread[0].content == "Unread message"


@pytest.mark.asyncio
async def test_list_unread_includes_user_messages(stores):
    """list_unread includes user messages (not just agent messages)."""
    project, mstore = stores
    await mstore.create(
        Message(
            project_id=project.id,
            sender_type="user",
            content="User's task request",
        )
    )
    unread = await mstore.list_unread()
    assert len(unread) == 1
    assert unread[0].sender_type == "user"


@pytest.mark.asyncio
async def test_list_unread_excludes_replies(stores):
    """list_unread excludes replies (messages with parent_id)."""
    project, mstore = stores
    parent = await mstore.create(
        Message(
            project_id=project.id,
            sender_type="user",
            content="Main task",
        )
    )
    await mstore.create(
        Message(
            project_id=project.id,
            sender_type="agent",
            content="On it",
            parent_id=parent.id,
        )
    )
    unread = await mstore.list_unread()
    assert len(unread) == 1
    assert unread[0].content == "Main task"


@pytest.mark.asyncio
async def test_mark_read(stores):
    """mark_read sets is_read to True."""
    project, mstore = stores
    msg = await mstore.create(
        Message(
            project_id=project.id,
            sender_type="agent",
            content="Mark me read",
        )
    )
    await mstore.mark_read(msg.id)
    msgs = await mstore.list_by_project(project.id)
    assert msgs[0].is_read is True


@pytest.mark.asyncio
async def test_reply_to_message(stores):
    """Replies link to parent via parent_id."""
    project, mstore = stores
    parent = await mstore.create(
        Message(
            project_id=project.id,
            sender_type="agent",
            content="Need help with config.",
        )
    )
    reply = await mstore.create(
        Message(
            project_id=project.id,
            sender_type="user",
            content="Set API_KEY in .env.",
            parent_id=parent.id,
        )
    )
    assert reply.parent_id == parent.id


@pytest.mark.asyncio
async def test_get_thread(stores):
    """get_thread returns a parent and all replies in order."""
    project, mstore = stores
    parent = await mstore.create(
        Message(
            project_id=project.id,
            sender_type="agent",
            content="Question?",
        )
    )
    await mstore.create(
        Message(
            project_id=project.id,
            sender_type="user",
            content="Answer 1",
            parent_id=parent.id,
        )
    )
    await mstore.create(
        Message(
            project_id=project.id,
            sender_type="agent",
            content="Thanks!",
            parent_id=parent.id,
        )
    )
    thread = await mstore.get_thread(parent.id)
    assert len(thread) == 3
    assert thread[0].content == "Question?"
