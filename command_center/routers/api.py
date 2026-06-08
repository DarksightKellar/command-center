"""API routes for the Command Center."""

import json
import logging
from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from command_center.exceptions import GitCommandError, GitNotFoundError
from command_center.git_service import GitService
from command_center.models import Worktree
from command_center.services import ProjectService, WorktreeService, MessageService
from command_center.utils import (
    create_json_response,
    pull_origin_master,
    merge_branch_and_cleanup_worktree,
)


router = APIRouter(prefix="/api")
logger = logging.getLogger(__name__)


# ── Projects API ────────────────────────────────────────────────────────

@router.get("/projects")
async def api_projects(request: Request):
    """Return all projects as JSON with has_running_tasks flag."""
    ps = ProjectService(request.app.state.db)
    projects = await ps.list_all()
    running_map = await ps.running_tasks_batch(projects)
    result = []
    for p in projects:
        result.append({
            "id": p.id,
            "name": p.name,
            "repo_url": p.repo_url,
            "local_path": p.local_path,
            "description": p.description,
            "status": p.status,
            "kanban_board_slug": p.kanban_board_slug,
            "created_at": p.created_at,
            "updated_at": p.updated_at,
            "has_running_tasks": running_map.get(p.kanban_board_slug, False),
        })
    return {"projects": result}


@router.get("/projects/{project_id}/branches")
async def api_project_branches(request: Request, project_id: int):
    """Return git branch status for a project: worktrees, unmerged branches, push state."""
    ps = ProjectService(request.app.state.db)
    git = GitService()
    project = await ps.get_by_id(project_id)
    if project is None:
        return {"error": "not found"}

    repo_path = Path(project.local_path)
    if not await git.is_repo(repo_path):
        return {"worktrees": [], "branches": []}

    try:
        worktrees = await git.worktree_list(repo_path)
        wt_data = [
            {"path": wt.path, "branch": wt.branch, "head": wt.head, "dirty": wt.dirty}
            for wt in worktrees
        ]
    except GitCommandError:
        wt_data = []

    try:
        branches = await git.branch_list(repo_path, no_merged="master")
        branch_data = [
            {"name": b.name, "pushed": b.pushed, "remote": b.remote}
            for b in branches
        ]
    except GitCommandError:
        branch_data = []

    return {"worktrees": wt_data, "branches": branch_data}


@router.patch("/projects/{project_id}/hide")
async def api_toggle_hide(request: Request, project_id: int):
    """Hide or unhide a project for the current user."""
    ps = ProjectService(request.app.state.db)
    project = await ps.get_by_id(project_id)
    if project is None:
        return create_json_response({"error": "not found"}, 404)

    try:
        body = await request.json()
    except json.JSONDecodeError:
        body = {}

    hidden = bool(body.get("hidden", False))
    await ps.set_hidden(project_id, hidden)

    return create_json_response({
        "project_id": project_id,
        "hidden": hidden,
    })


# ── Inbox API ───────────────────────────────────────────────────────────

@router.get("/inbox/count")
async def api_inbox_count(request: Request):
    from command_center.services import InboxService
    inbox = InboxService(request.app.state.db)
    count = await inbox.get_unread_count()
    html = (
        f'📬 Inbox <span class="badge">{count}</span>'
        if count else '📬 Inbox'
    )
    return HTMLResponse(html)


@router.get("/inbox/unread")
async def api_inbox_unread(request: Request):
    from command_center.services import InboxService
    inbox = InboxService(request.app.state.db)
    enriched = await inbox.get_unread()
    result = []
    for e in enriched:
        msg = e["message"]
        result.append({
            "id": msg.id,
            "project_id": msg.project_id,
            "project_name": e["project_name"],
            "kanban_board_slug": e["kanban_board_slug"],
            "local_path": e["local_path"],
            "agent_name": msg.agent_name,
            "sender_type": msg.sender_type,
            "content": msg.content,
            "parent_id": msg.parent_id,
            "is_read": msg.is_read,
            "created_at": msg.created_at,
        })
    return {"messages": result}


# ── Messages API ───────────────────────────────────────────────────────

@router.get("/projects/{project_name:path}/messages")
async def api_project_messages(request: Request, project_name: str):
    """List messages for a project (looked up by name)."""
    ps = ProjectService(request.app.state.db)
    ms = MessageService(request.app.state.db)

    project = await ps.get_by_name(project_name)
    if project is None:
        return create_json_response({"error": f"project '{project_name}' not found"}, 404)

    if project.id is None:
        return create_json_response({"error": "project has no id"}, 500)

    messages = await ms.list_by_project(project.id)
    result = []
    for msg in messages:
        result.append({
            "id": msg.id,
            "project_id": msg.project_id,
            "worktree_id": msg.worktree_id,
            "agent_name": msg.agent_name,
            "sender_type": msg.sender_type,
            "content": msg.content,
            "is_read": msg.is_read,
            "created_at": msg.created_at,
        })
    return {"messages": result, "project_name": project.name}


# ── Worktree API ────────────────────────────────────────────────────────

@router.get("/worktrees")
async def api_list_worktrees(
    request: Request,
    status: str = "",
    project: str = "",
):
    """List worktrees with optional status and project filters."""
    ps = ProjectService(request.app.state.db)
    ws = WorktreeService(request.app.state.db)

    status_filter = status if status else None
    project_id = None
    if project:
        p = await ps.get_by_name(project)
        if p:
            project_id = p.id
        if project_id is None:
            return {"worktrees": []}

    wts = await ws.list_all(status=status_filter, project_id=project_id)

    result = []
    for wt in wts:
        proj = await ps.get_by_id(wt.project_id) if wt.project_id else None
        result.append({
            "id": wt.id,
            "project_id": wt.project_id,
            "project_name": proj.name if proj else "unknown",
            "name": wt.name,
            "path": wt.path,
            "branch": wt.branch,
            "purpose": wt.purpose,
            "agent_name": wt.agent_name,
            "status": wt.status,
            "created_at": wt.created_at,
        })

    return {"worktrees": result}


@router.get("/worktrees/current")
async def api_worktree_current(request: Request, path: str = ""):
    """Check if the given path is inside a registered active worktree."""
    ps = ProjectService(request.app.state.db)
    ws = WorktreeService(request.app.state.db)

    if not path:
        return {"in_worktree": False, "worktree": None}

    wt = await ws.find_by_path(path)
    if wt is None:
        return {"in_worktree": False, "worktree": None}

    proj = await ps.get_by_id(wt.project_id) if wt.project_id else None
    return {
        "in_worktree": True,
        "worktree": {
            "id": wt.id,
            "project_id": wt.project_id,
            "project_name": proj.name if proj else "unknown",
            "name": wt.name,
            "path": wt.path,
            "branch": wt.branch,
            "purpose": wt.purpose,
            "agent_name": wt.agent_name,
            "status": wt.status,
            "created_at": wt.created_at,
        },
    }


# ── Interrupt / Resume API ──────────────────────────────────────────────

@router.post("/projects/{project_name:path}/interrupt")
async def api_interrupt(request: Request, project_name: str):
    """Create an interrupt worktree from master and register it in the DB."""
    import time

    ps = ProjectService(request.app.state.db)
    ws = WorktreeService(request.app.state.db)

    try:
        body = await request.json()
    except json.JSONDecodeError:
        body = {}
    purpose = body.get("purpose", "")
    agent_name = body.get("agent_name", "")

    project = await ps.get_by_name(project_name)
    if project is None:
        return create_json_response({"error": f"project '{project_name}' not found"}, 404)
    if project.id is None:
        return create_json_response({"error": "project has no id"}, 500)

    try:
        worktree = await ws.create_interrupt(
            project_id=project.id,
            local_path=project.local_path,
            purpose=purpose,
            agent_name=agent_name,
        )
    except GitNotFoundError as e:
        return create_json_response({"error": str(e)}, 400)
    except GitCommandError as e:
        return create_json_response({"error": str(e)}, 409)

    return create_json_response({
        "worktree_id": worktree.id,
        "name": worktree.name,
        "branch": worktree.branch,
        "path": worktree.path,
        "status": worktree.status,
        "purpose": worktree.purpose,
    })


@router.post("/projects/{project_name:path}/resume")
async def api_resume(request: Request, project_name: str):
    """Merge the most recent active interrupt and clean up its worktree."""
    ps = ProjectService(request.app.state.db)
    ws = WorktreeService(request.app.state.db)

    project = await ps.get_by_name(project_name)
    if project is None:
        return create_json_response({"error": f"project '{project_name}' not found"}, 404)

    success, error, commits = await ws.resume_interrupt(
        project_id=project.id,
        local_path=project.local_path,
    )
    if not success:
        if "No active interrupt" in error:
            return create_json_response({"error": error}, 404)
        return create_json_response({"error": error}, 409)

    return create_json_response({
        "merged": True,
        "branch": "",
        "commits_merged": commits,
        "worktree_removed": True,
    })


@router.post("/worktrees/{wt_id:int}/abandon")
async def api_abandon_worktree(request: Request, wt_id: int):
    """Discard an interrupt worktree without merging."""
    ps = ProjectService(request.app.state.db)
    ws = WorktreeService(request.app.state.db)

    wt = await ws.get_by_id(wt_id)
    if wt is None:
        return create_json_response({"error": "worktree not found"}, 404)

    project = await ps.get_by_id(wt.project_id) if wt.project_id else None
    if project is None:
        return create_json_response({"error": "project not found"}, 404)

    success, branch = await ws.abandon_interrupt(
        project_id=project.id,
        local_path=project.local_path,
    )

    return create_json_response({
        "abandoned": success,
        "branch": branch,
    })
