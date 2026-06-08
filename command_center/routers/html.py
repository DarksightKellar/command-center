"""HTML/dashboard routes for the Command Center."""

from pathlib import Path

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse

from command_center.exceptions import GitCommandError, GitNotFoundError
from command_center.git_service import GitService
from command_center.models import Message, Project, Worktree
from command_center.services import ProjectService, WorktreeService, MessageService
from command_center.utils import (
    render_template,
    error_page,
    redirect,
    get_git_status,
    get_kanban_tasks,
    merge_branch_and_cleanup_worktree,
)


router = APIRouter()


def _get_env(request: Request):
    return request.app.state.env


# ── Dashboard ───────────────────────────────────────────────────────────

@router.get("/")
async def dashboard(request: Request):
    env = _get_env(request)
    ps = ProjectService(request.app.state.db)
    ms = MessageService(request.app.state.db)

    projects = await ps.list_visible()
    from command_center.services import InboxService
    inbox = InboxService(request.app.state.db)
    unread_count = await inbox.get_unread_count()
    running_projects = await ps.enrich_with_running_tasks(projects)
    return render_template(
        "dashboard.html", env, request,
        projects=projects, unread_count=unread_count,
        running_projects=running_projects,
    )


@router.get("/projects/partial/list")
async def project_list_partial(request: Request):
    env = _get_env(request)
    ps = ProjectService(request.app.state.db)

    projects = await ps.list_visible()
    running_projects = await ps.enrich_with_running_tasks(projects)
    return render_template(
        "partials/project_list.html", env, request,
        projects=projects, running_projects=running_projects,
    )


# ── Projects ────────────────────────────────────────────────────────────

@router.post("/projects")
async def create_project(
    request: Request,
    name: str = Form(...),
    repo_url: str = Form(""),
    local_path: str = Form(...),
    description: str = Form(""),
    kanban_board_slug: str = Form(""),
):
    ps = ProjectService(request.app.state.db)
    project = await ps.create(
        Project(
            name=name,
            repo_url=repo_url,
            local_path=local_path,
            description=description,
            kanban_board_slug=kanban_board_slug if kanban_board_slug else None,
        )
    )
    return redirect(f"/projects/{project.id}")


@router.get("/projects/{project_id}")
async def project_detail(request: Request, project_id: int):
    env = _get_env(request)
    ps = ProjectService(request.app.state.db)
    ws = WorktreeService(request.app.state.db)
    ms = MessageService(request.app.state.db)

    project = await ps.get_by_id(project_id)
    if project is None:
        return error_page(env, request, 404, "Project Not Found",
                           f"No project exists with ID {project_id}.")

    # Decode merge_error query param if present
    merge_error: str | None = None
    raw = request.query_params.get("merge_error", "")
    if raw:
        from urllib.parse import parse_qs
        parsed = parse_qs(raw)
        branch = parsed.get("b", [""])[0]
        msg = parsed.get("e", ["Merge failed"])[0]
        merge_error = f"Merge of <code>{branch}</code> failed: {msg}"

    db_worktrees = await ws.list_by_project(project_id)
    threaded = await ms.get_threads(project_id)
    branch_msgs = await ms.build_branch_messages(project_id)

    git_status = await get_git_status(project.local_path, branch_msgs)

    # Kanban tasks for this project
    kanban_tasks: list[dict] = []
    kanban_status: dict[str, str] = {}
    if project.kanban_board_slug:
        kanban_tasks = get_kanban_tasks(project.kanban_board_slug)
        for t in kanban_tasks:
            status = t.get("status", "todo")
            if t.get("branch"):
                kanban_status[t["branch"]] = status
            if t.get("workspace_path"):
                kanban_status[t["workspace_path"]] = status

    return render_template(
        "project_detail.html", env, request,
        project=project,
        worktrees=db_worktrees,
        git_status=git_status,
        kanban_tasks=kanban_tasks,
        kanban_status=kanban_status,
        messages=threaded,
        error=merge_error,
    )


@router.post("/projects/{project_id}/edit")
async def edit_project(
    request: Request,
    project_id: int,
    name: str = Form(...),
    repo_url: str = Form(""),
    local_path: str = Form(...),
    description: str = Form(""),
    status: str = Form("active"),
    kanban_board_slug: str = Form(""),
):
    ps = ProjectService(request.app.state.db)
    await ps.update(project_id, Project(
        name=name,
        repo_url=repo_url,
        local_path=local_path,
        description=description,
        status=status,
        kanban_board_slug=kanban_board_slug if kanban_board_slug else None,
    ))
    return redirect(f"/projects/{project_id}")


@router.post("/projects/{project_id}/board")
async def update_board(
    request: Request,
    project_id: int,
    kanban_board_slug: str = Form(""),
):
    ps = ProjectService(request.app.state.db)
    await ps.update_board_slug(
        project_id, kanban_board_slug if kanban_board_slug else None
    )
    return redirect(f"/projects/{project_id}")


# ── Worktrees ───────────────────────────────────────────────────────────

@router.post("/projects/{project_id}/worktrees")
async def create_worktree(
    request: Request,
    project_id: int,
    name: str = Form(...),
    branch: str = Form(...),
    purpose: str = Form(""),
    agent_name: str = Form(""),
):
    env = _get_env(request)
    ps = ProjectService(request.app.state.db)
    ws = WorktreeService(request.app.state.db)

    project = await ps.get_by_id(project_id)
    if project is None:
        return error_page(env, request, 404, "Project Not Found",
                           f"No project exists with ID {project_id}.")

    wt_path = f"{project.local_path}/{name}"
    await ws.create(
        Worktree(
            project_id=project_id,
            name=name,
            path=wt_path,
            branch=branch,
            purpose=purpose,
            agent_name=agent_name,
        )
    )
    return redirect(f"/projects/{project_id}")


@router.post("/projects/{project_id}/worktrees/{wt_id}/delete")
async def delete_worktree(request: Request, project_id: int, wt_id: int):
    ws = WorktreeService(request.app.state.db)
    await ws.delete(wt_id)
    return redirect(f"/projects/{project_id}")


@router.post("/projects/{project_id}/branches/{branch:path}/merge")
async def merge_branch(request: Request, project_id: int, branch: str):
    env = _get_env(request)
    ps = ProjectService(request.app.state.db)

    project = await ps.get_by_id(project_id)
    if project is None:
        return error_page(env, request, 404, "Project Not Found",
                           f"No project exists with ID {project_id}.")

    success, error = await merge_branch_and_cleanup_worktree(project.local_path, branch)
    if not success:
        from urllib.parse import urlencode, quote
        params = urlencode({'b': branch, 'e': error})
        return redirect(
            f"/projects/{project_id}?merge_error={quote(params, safe='')}"
        )

    return redirect(f"/projects/{project_id}")


# ── Messages ────────────────────────────────────────────────────────────

@router.post("/projects/{project_id}/messages")
async def post_message(
    request: Request,
    project_id: int,
    sender_type: str = Form(...),
    agent_name: str = Form(""),
    content: str = Form(...),
):
    ms = MessageService(request.app.state.db)
    await ms.create(
        Message(
            project_id=project_id,
            sender_type=sender_type,
            agent_name=agent_name,
            content=content,
        )
    )
    return redirect(f"/projects/{project_id}")


@router.post("/messages/{msg_id}/reply")
async def reply_to_message(
    request: Request,
    msg_id: int,
    sender_type: str = Form("user"),
    content: str = Form(...),
):
    env = _get_env(request)
    ms = MessageService(request.app.state.db)

    try:
        await ms.reply(msg_id, content, sender_type)
    except ValueError:
        return error_page(env, request, 404, "Message Not Found",
                           f"No message exists with ID {msg_id}.")
    # Redirect back to the project of the parent
    parent = await ms.get_by_id(msg_id)
    if parent and parent.project_id:
        return redirect(f"/projects/{parent.project_id}")
    return redirect("/inbox")


@router.post("/messages/{msg_id}/read")
async def mark_read(request: Request, msg_id: int):
    ms = MessageService(request.app.state.db)
    await ms.mark_read(msg_id)
    return HTMLResponse("OK")


@router.post("/messages/{msg_id}/delete")
async def delete_message(request: Request, msg_id: int):
    env = _get_env(request)
    ms = MessageService(request.app.state.db)

    msg = await ms.get_by_id(msg_id)
    if msg is None:
        return error_page(env, request, 404, "Message Not Found",
                           f"No message exists with ID {msg_id}.")
    await ms.delete(msg_id)
    # Redirect back to project if it had one, otherwise to inbox
    if msg.project_id:
        return redirect(f"/projects/{msg.project_id}")
    return redirect("/inbox")


# ── Inbox ───────────────────────────────────────────────────────────────

@router.get("/inbox")
async def inbox(request: Request):
    env = _get_env(request)
    from command_center.services import InboxService
    inbox_svc = InboxService(request.app.state.db)

    enriched = await inbox_svc.get_unread()
    unread_count = await inbox_svc.get_unread_count()
    return render_template(
        "inbox.html", env, request,
        messages=[(e["message"], e["project_name"]) for e in enriched],
        unread_count=unread_count,
    )
