"""Pydantic data models for the Command Center."""

from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field


class Project(BaseModel):
    """A tracked project repository."""

    id: Optional[int] = None
    name: str
    repo_url: str = ""
    local_path: str
    description: str = ""
    status: str = "active"
    kanban_board_slug: Optional[str] = None
    created_at: Optional[str] = None
    updated_at: Optional[str] = None


class Worktree(BaseModel):
    """A git worktree within a project."""

    id: Optional[int] = None
    project_id: int
    name: str
    path: str
    branch: str
    purpose: str = ""
    agent_name: str = ""
    status: str = "active"
    created_at: Optional[str] = None


class Message(BaseModel):
    """A message in the user-agent communication system."""

    id: Optional[int] = None
    project_id: Optional[int] = None
    worktree_id: Optional[int] = None
    agent_name: str = ""
    sender_type: str  # 'user' or 'agent'
    content: str
    parent_id: Optional[int] = None
    is_read: bool = False
    created_at: Optional[str] = None
