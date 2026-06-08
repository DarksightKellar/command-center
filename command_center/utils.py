"""Shared utilities for response creation and helpers."""

import json as _json
import logging
from pathlib import Path

from fastapi import Request
from fastapi.responses import HTMLResponse, Response
from jinja2 import Environment

from command_center.git_service import GitService
from command_center.exceptions import GitCommandError

logger = logging.getLogger(__name__)


def render_template(
    template_name: str, env: Environment, request: Request, status_code: int = 200, **kwargs
) -> HTMLResponse:
    """Render a Jinja2 template with the given context."""
    template = env.get_template(template_name)
    return HTMLResponse(template.render(request=request, **kwargs), status_code=status_code)


def redirect(url: str) -> Response:
    from fastapi.responses import RedirectResponse
    return RedirectResponse(url=url, status_code=303)


def error_page(
    env: Environment,
    request: Request,
    status_code: int,
    title: str,
    detail: str = "",
) -> HTMLResponse:
    """Render a user-friendly error page."""
    return render_template(
        "error.html", env, request,
        status_code=status_code,
        title=title,
        detail=detail,
        code=status_code,
    )


def create_json_response(data: dict, status_code: int = 200):
    """Return a plain JSON response without template rendering."""
    return Response(
        content=_json.dumps(data, default=str),
        media_type="application/json",
        status_code=status_code,
    )


def get_kanban_tasks(board_slug: str) -> list[dict]:
    """Return active kanban tasks by reading the kanban SQLite DB directly.

    Returns list of dicts with: id, title, status, assignee, workspace_path.
    workspace_path is the resolved path (strips 'worktree:' or 'dir:' prefix).
    """
    import sqlite3

    db_path = Path.home() / ".hermes" / "kanban" / "boards" / board_slug / "kanban.db"
    if not db_path.exists():
        return []

    try:
        conn = sqlite3.connect(str(db_path))
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT id, title, status, assignee, workspace_kind, workspace_path, body "
            "FROM tasks WHERE status NOT IN ('done', 'archived') "
            "ORDER BY created_at DESC"
        ).fetchall()
        conn.close()
        tasks = []
        for r in rows:
            d = dict(r)
            # Resolve workspace_path
            wsp = d.get("workspace_path") or ""
            if wsp.startswith("worktree:"):
                wsp = wsp[len("worktree:"):]
            elif wsp.startswith("dir:"):
                wsp = wsp[len("dir:"):]
            d["workspace_path"] = wsp
            # Extract branch name from body
            body = d.get("body") or ""
            for line in body.split("\n"):
                if line.startswith("BRANCH:"):
                    d["branch"] = line.split(":", 1)[1].strip()
                    break
            tasks.append(d)
        return tasks
    except (sqlite3.Error, OSError) as e:
        logger.warning("Failed to read kanban tasks for board %s: %s", board_slug, e)
        return []


async def get_git_status(local_path: str, branch_msgs: dict[str, str] | None = None) -> dict:
    """Return git worktrees and unmerged branches for a project path.

    branch_msgs: optional mapping of branch_name → description from dashboard messages.
    """
    git = GitService()
    try:
        return await git.get_git_status(Path(local_path), branch_msgs)
    except (GitCommandError, OSError, ValueError) as e:
        logger.warning("Failed to get git status for %s: %s", local_path, e)
        return {"worktrees": [], "branches": []}


async def merge_branch_and_cleanup_worktree(local_path: str, branch: str) -> tuple[bool, str | None]:
    """Merge a branch into master and remove its linked worktree/branch.

    Returns (success, error_message). error_message is None on success.
    """
    git = GitService()
    try:
        return await git.merge_branch_and_cleanup(Path(local_path), branch)
    except (GitCommandError, OSError, ValueError) as e:
        return False, str(e)


async def pull_origin_master(local_path: str) -> tuple[bool, str | None]:
    """Fetch and pull from origin/master after a merge.

    Returns (success, error_message).  error_message is None on success.
    """
    git = GitService()
    try:
        await git.pull_from_origin_master(Path(local_path))
        return True, None
    except (GitCommandError, OSError, ValueError) as e:
        return False, str(e)
