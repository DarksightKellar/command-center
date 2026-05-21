"""FastAPI application factory."""

import asyncio
import logging
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from pathlib import Path
from time import monotonic

from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from jinja2 import Environment, FileSystemLoader

from command_center.config import DB_PATH, TEMPLATES_DIR, STATIC_DIR
from command_center.cron_sync import run_sync_detection_pass
from command_center.db import Database
from command_center.messages import MessageStore
from command_center.models import Message, Project, Worktree
from command_center.projects import ProjectStore, has_running_tasks, has_running_tasks_batch
from command_center.worktrees import WorktreeStore

# Overridable for tests
SELF_REPO_PATH: str | None = None
SELF_REPO_URL = "https://github.com/DarksightKellar/command-center"

logger = logging.getLogger(__name__)


def _render(
    template_name: str, env: Environment, request: Request, status_code: int = 200, **kwargs
) -> HTMLResponse:
    """Render a Jinja2 template with the given context."""
    template = env.get_template(template_name)
    return HTMLResponse(template.render(request=request, **kwargs), status_code=status_code)


def _redirect(url: str) -> RedirectResponse:
    return RedirectResponse(url=url, status_code=303)


def _error_page(
    env: Environment,
    request: Request,
    status_code: int,
    title: str,
    detail: str = "",
) -> HTMLResponse:
    """Render a user-friendly error page."""
    return _render(
        "error.html", env, request,
        status_code=status_code,
        title=title,
        detail=detail,
        code=status_code,
    )


def _get_git_status(local_path: str, branch_msgs: dict[str, str] | None = None) -> dict:
    """Return git worktrees and unmerged branches for a project path.
    
    branch_msgs: optional mapping of branch_name → description from dashboard messages.
    """
    import subprocess
    from pathlib import Path

    repo_path = Path(local_path)
    result: dict = {"worktrees": [], "branches": []}

    if not (repo_path / ".git").exists():
        return result

    # List git worktrees
    try:
        p = subprocess.run(
            ["git", "worktree", "list", "--porcelain"],
            capture_output=True, text=True, cwd=str(repo_path), timeout=5,
        )
        current_wt: dict = {}
        for line in p.stdout.splitlines():
            if line.startswith("worktree "):
                if current_wt:
                    result["worktrees"].append(current_wt)
                current_wt = {"path": line.split(" ", 1)[1]}
            elif line.startswith("branch "):
                current_wt["branch"] = line.split("refs/heads/", 1)[-1]
            elif line.startswith("HEAD "):
                current_wt["head"] = line.split(" ", 1)[1]
        if current_wt:
            result["worktrees"].append(current_wt)

        # Add descriptions to worktrees from messages
        if branch_msgs:
            for wt in result["worktrees"]:
                branch = wt.get("branch", "")
                if branch in branch_msgs:
                    wt["desc"] = branch_msgs[branch]

        # Mark worktrees as dirty if they have uncommitted changes
        for wt in result["worktrees"]:
            wt["dirty"] = False
            if wt.get("branch") == "master":
                continue
            try:
                sp = subprocess.run(
                    ["git", "status", "--porcelain"],
                    capture_output=True, text=True, cwd=wt["path"], timeout=5,
                )
                if sp.stdout.strip():
                    wt["dirty"] = True
            except Exception:
                logger.warning("Failed to check dirty status for worktree %s:",
                               wt.get("path", "?"), exc_info=True)
    except Exception:
        logger.warning("Failed to list git worktrees for %s:", repo_path, exc_info=True)
    try:
        p = subprocess.run(
            ["git", "branch", "--no-merged", "master",
             "--format=%(refname:short)|%(upstream:short)"],
            capture_output=True, text=True, cwd=str(repo_path), timeout=5,
        )
        for line in p.stdout.splitlines():
            line = line.strip()
            if not line or line.startswith("*"):
                continue
            parts = line.split("|")
            branch_name = parts[0].lstrip("*").strip()
            remote = parts[1].strip() if len(parts) > 1 and parts[1] else None

            # Get commit subject for the branch
            desc = ""
            # Prefer dashboard message content (has the original task description)
            if branch_msgs and branch_name in branch_msgs:
                desc = branch_msgs[branch_name]
            else:
                try:
                    sp = subprocess.run(
                        ["git", "log", "-1", "--format=%s", branch_name],
                        capture_output=True, text=True, cwd=str(repo_path), timeout=5,
                    )
                    desc = sp.stdout.strip()
                except Exception:
                    logger.warning("Failed to get commit description for branch %s:",
                                   branch_name, exc_info=True)

            result["branches"].append({
                "name": branch_name,
                "pushed": remote is not None,
                "remote": remote,
                "desc": desc,
            })
    except Exception:
        logger.warning("Failed to list unmerged branches for %s:", repo_path, exc_info=True)

    return result


def _get_kanban_tasks(board_slug: str) -> list[dict]:
    """Return active kanban tasks by reading the kanban SQLite DB directly.
    
    Returns list of dicts with: id, title, status, assignee, workspace_path.
    workspace_path is the resolved path (strips 'worktree:' or 'dir:' prefix).
    """
    import pathlib
    import sqlite3

    db_path = pathlib.Path.home() / ".hermes" / "kanban" / "boards" / board_slug / "kanban.db"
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
    except Exception:
        logger.warning("Failed to read kanban tasks for board %s:", board_slug, exc_info=True)
        return []


def _merge_branch_and_cleanup_worktree(local_path: str, branch: str) -> tuple[bool, str | None]:
    """Merge a branch into master and remove its linked worktree/branch.

    Returns (success, error_message). error_message is None on success.
    """
    import subprocess
    from pathlib import Path

    repo_path = Path(local_path)
    if not (repo_path / ".git").exists():
        return False, f"No git repository found at {local_path}"

    # Check the branch exists before attempting merge
    branch_check = subprocess.run(
        ["git", "rev-parse", "--verify", f"refs/heads/{branch}"],
        capture_output=True,
        text=True,
        cwd=str(repo_path),
        timeout=10,
    )
    if branch_check.returncode != 0:
        detail = branch_check.stderr.strip() or "Unknown error"
        return False, f"Branch '{branch}' check failed: {detail}"

    # Check for uncommitted changes on master (dirty working tree)
    status = subprocess.run(
        ["git", "status", "--porcelain"],
        capture_output=True,
        text=True,
        cwd=str(repo_path),
        timeout=10,
    )
    if status.stdout.strip():
        return False, (
            "Working tree is dirty — uncommitted changes exist on master. "
            "Commit or stash them before merging."
        )

    merge = subprocess.run(
        ["git", "merge", "--no-ff", branch],
        capture_output=True,
        text=True,
        cwd=str(repo_path),
        timeout=20,
    )
    if merge.returncode != 0:
        # Capture stderr (and stdout) for the user — git puts the useful message there
        detail = merge.stderr.strip() or merge.stdout.strip() or "Unknown error"
        return False, f"Merge failed: {detail}"

    # Pull from origin/master to incorporate remote changes
    pull_ok, pull_err = _pull_origin_master(local_path)
    if not pull_ok:
        # Pull failed — don't clean up, user needs to resolve
        return False, pull_err

    worktree_path: str | None = None
    wt_list = subprocess.run(
        ["git", "worktree", "list", "--porcelain"],
        capture_output=True,
        text=True,
        cwd=str(repo_path),
        timeout=5,
    )
    current_path: str | None = None
    for line in wt_list.stdout.splitlines():
        if line.startswith("worktree "):
            current_path = line.split(" ", 1)[1]
        elif line.startswith("branch refs/heads/"):
            current_branch = line.split("refs/heads/", 1)[1]
            if current_branch == branch and current_path:
                worktree_path = current_path
                break

    if worktree_path:
        subprocess.run(
            ["git", "worktree", "remove", worktree_path, "--force"],
            capture_output=True,
            text=True,
            cwd=str(repo_path),
            timeout=20,
            check=False,
        )

    subprocess.run(
        ["git", "branch", "-d", branch],
        capture_output=True,
        text=True,
        cwd=str(repo_path),
        timeout=10,
        check=False,
    )
    return True, None


def _pull_origin_master(local_path: str) -> tuple[bool, str | None]:
    """Fetch and pull from origin/master after a merge.

    Returns (success, error_message).  error_message is None on success.
    If pull produces merge conflicts, aborts the merge and returns the conflict
    message.

    Safe to call when there is no remote configured — returns success silently.
    """
    import subprocess
    from pathlib import Path

    repo_path = Path(local_path)

    # Check if origin remote exists
    remote_check = subprocess.run(
        ["git", "remote", "get-url", "origin"],
        capture_output=True, text=True, cwd=str(repo_path), timeout=10,
    )
    if remote_check.returncode != 0:
        # No remote — nothing to pull
        return True, None

    # Fetch to get the latest remote state
    fetch = subprocess.run(
        ["git", "fetch", "origin", "master"],
        capture_output=True, text=True, cwd=str(repo_path), timeout=30,
    )
    if fetch.returncode != 0:
        # Fetch failed (network, auth) — non-fatal, log and continue
        detail = fetch.stderr.strip() or "Unknown error"
        return True, f"Pull skipped — fetch from origin failed: {detail}"

    # Check if we're behind origin/master
    behind = subprocess.run(
        ["git", "rev-list", "--count", "HEAD..origin/master"],
        capture_output=True, text=True, cwd=str(repo_path), timeout=10,
    )
    behind_count = int(behind.stdout.strip() or "0")
    if behind_count == 0:
        # Already up to date or ahead
        return True, None

    # Try fast-forward first (safest)
    pull = subprocess.run(
        ["git", "merge", "--ff-only", "origin/master"],
        capture_output=True, text=True, cwd=str(repo_path), timeout=30,
    )
    if pull.returncode == 0:
        return True, None

    # --ff-only failed; try a merge
    combined = pull.stdout + pull.stderr
    if "CONFLICT" in combined or "Automatic merge failed" in combined:
        # Merge conflict — abort and report
        subprocess.run(
            ["git", "merge", "--abort"],
            capture_output=True, text=True, cwd=str(repo_path), timeout=10,
        )
        return False, (
            f"Merge conflict while pulling from origin/master ({behind_count} commits behind). "
            "Resolve manually with: git pull origin master"
        )

    # Other failure — try explicit merge
    pull2 = subprocess.run(
        ["git", "-c", "pull.rebase=false", "merge", "--no-edit", "origin/master"],
        capture_output=True, text=True, cwd=str(repo_path), timeout=30,
    )
    if pull2.returncode == 0:
        return True, None

    combined2 = pull2.stdout + pull2.stderr
    if "CONFLICT" in combined2:
        subprocess.run(
            ["git", "merge", "--abort"],
            capture_output=True, text=True, cwd=str(repo_path), timeout=10,
        )
        return False, (
            f"Merge conflict while pulling from origin/master ({behind_count} commits behind). "
            "Resolve manually with: git pull origin master"
        )

    detail = pull2.stderr.strip() or pull2.stdout.strip() or "Unknown error"
    return False, f"Pull from origin/master failed ({behind_count} behind): {detail}"


async def _run_periodic_sync(db_path: Path, interval: int) -> None:
    """Run repository sync detection on a periodic interval.

    Catches all exceptions so a single failed pass does not stop the loop.
    """
    import logging
    logger = logging.getLogger(__name__)

    while True:
        try:
            await asyncio.sleep(interval)
            lines = await run_sync_detection_pass(db_path, auto_pull=True)
            if lines:
                logger.info("Periodic sync pass completed: %s", "; ".join(lines))
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Periodic sync pass failed")


def create_app(db: Database) -> FastAPI:
    """Build and return the FastAPI application."""

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        # Self-register on startup
        repo_path = SELF_REPO_PATH or str(
            Path(__file__).parent.parent.resolve()
        )
        pstore = ProjectStore(db)
        existing = await pstore.list_all()
        if not any(p.name == "command-center" for p in existing):
            await pstore.create(
                Project(
                    name="command-center",
                    repo_url=SELF_REPO_URL,
                    local_path=repo_path,
                    description="The Command Center itself — project tracking dashboard.",
                    kanban_board_slug="command-center",
                )
            )

        # Periodic repository sync: auto-pull behind repos
        import os
        sync_interval = int(os.environ.get("SYNC_INTERVAL_SECONDS", "300"))
        sync_task = asyncio.create_task(
            _run_periodic_sync(DB_PATH, sync_interval)
        )

        yield

        # Shutdown: cancel periodic sync
        sync_task.cancel()
        try:
            await sync_task
        except asyncio.CancelledError:
            pass

    app = FastAPI(title="Command Center", lifespan=lifespan)

    request_timestamps_by_ip: dict[str, deque[float]] = defaultdict(deque)
    rate_limit_window_seconds = 60.0
    rate_limit_requests_per_window = 100

    @app.middleware("http")
    async def ip_rate_limit_middleware(request: Request, call_next):
        client_ip = request.client.host if request.client else "unknown"
        now = monotonic()
        request_timestamps = request_timestamps_by_ip[client_ip]

        while request_timestamps and request_timestamps[0] <= now - rate_limit_window_seconds:
            request_timestamps.popleft()

        if len(request_timestamps) >= rate_limit_requests_per_window:
            return HTMLResponse("Too Many Requests", status_code=429)

        request_timestamps.append(now)
        return await call_next(request)

    env = Environment(loader=FileSystemLoader(str(TEMPLATES_DIR)))
    pstore = ProjectStore(db)
    wstore = WorktreeStore(db)
    mstore = MessageStore(db)

    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.exception_handler(Exception)
    async def global_exception_handler(request: Request, exc: Exception):
        """Catch-all for unhandled exceptions — renders error page instead of raw traceback."""
        logger.exception("Unhandled exception on %s %s:", request.method, request.url.path)
        return _error_page(env, request, 500, "Internal Server Error",
                           "Something went wrong. The error has been logged. "
                           "Check the server logs for details.")

    # ── Dashboard ────────────────────────────────────────────────────────

    @app.get("/")
    async def dashboard(request: Request):
        projects = await pstore.list_visible()
        unread_count = len(await mstore.list_unread())
        running_map = has_running_tasks_batch(projects)
        running_projects = {p.id: running_map.get(p.kanban_board_slug, False) for p in projects}
        return _render(
            "dashboard.html", env, request,
            projects=projects, unread_count=unread_count,
            running_projects=running_projects,
        )

    # ── Projects ─────────────────────────────────────────────────────────

    @app.get("/projects/partial/list")
    async def project_list_partial(request: Request):
        projects = await pstore.list_visible()
        running_map = has_running_tasks_batch(projects)
        running_projects = {p.id: running_map.get(p.kanban_board_slug, False) for p in projects}
        return _render(
            "partials/project_list.html", env, request,
            projects=projects, running_projects=running_projects,
        )

    @app.post("/projects")
    async def create_project(
        request: Request,
        name: str = Form(...),
        repo_url: str = Form(""),
        local_path: str = Form(...),
        description: str = Form(""),
        kanban_board_slug: str = Form(""),
    ):
        project = await pstore.create(
            Project(
                name=name,
                repo_url=repo_url,
                local_path=local_path,
                description=description,
                kanban_board_slug=kanban_board_slug if kanban_board_slug else None,
            )
        )
        return _redirect(f"/projects/{project.id}")

    @app.get("/projects/{project_id}")
    async def project_detail(request: Request, project_id: int):
        project = await pstore.get_by_id(project_id)
        if project is None:
            return _error_page(env, request, 404, "Project Not Found",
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

        db_worktrees = await wstore.list_by_project(project_id)
        messages = await mstore.list_by_project(project_id)

        # Expand threads for each message
        threaded = []
        for msg in messages:
            if msg.parent_id is None:
                thread = await mstore.get_thread(msg.id)
                threaded.append(thread)

        # Git status — worktrees and unmerged branches
        # Build branch → message-content mapping for cc/msg-N branches
        branch_msgs: dict[str, str] = {}
        for msg in messages:
            branch_name = f"cc/msg-{msg.id}"
            branch_msgs[branch_name] = msg.content

        git_status = _get_git_status(project.local_path, branch_msgs)

        # Kanban tasks for this project
        kanban_tasks: list[dict] = []
        kanban_status: dict[str, str] = {}  # branch → status, workspace_path → status
        if project.kanban_board_slug:
            kanban_tasks = _get_kanban_tasks(project.kanban_board_slug)
            for t in kanban_tasks:
                status = t.get("status", "todo")
                if t.get("branch"):
                    kanban_status[t["branch"]] = status
                if t.get("workspace_path"):
                    kanban_status[t["workspace_path"]] = status

        return _render(
            "project_detail.html", env, request,
            project=project,
            worktrees=db_worktrees,
            git_status=git_status,
            kanban_tasks=kanban_tasks,
            kanban_status=kanban_status,
            messages=threaded,
            error=merge_error,
        )

    @app.post("/projects/{project_id}/edit")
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
        await pstore.update(project_id, Project(
            name=name,
            repo_url=repo_url,
            local_path=local_path,
            description=description,
            status=status,
            kanban_board_slug=kanban_board_slug if kanban_board_slug else None,
        ))
        return _redirect(f"/projects/{project_id}")

    @app.post("/projects/{project_id}/board")
    async def update_board(
        request: Request,
        project_id: int,
        kanban_board_slug: str = Form(""),
    ):
        await pstore.update_board_slug(
            project_id, kanban_board_slug if kanban_board_slug else None
        )
        return _redirect(f"/projects/{project_id}")

    # ── Worktrees ────────────────────────────────────────────────────────

    @app.post("/projects/{project_id}/worktrees")
    async def create_worktree(
        request: Request,
        project_id: int,
        name: str = Form(...),
        branch: str = Form(...),
        purpose: str = Form(""),
        agent_name: str = Form(""),
    ):
        project = await pstore.get_by_id(project_id)
        if project is None:
            return _error_page(env, request, 404, "Project Not Found",
                               f"No project exists with ID {project_id}.")

        wt_path = f"{project.local_path}/{name}"
        await wstore.create(
            Worktree(
                project_id=project_id,
                name=name,
                path=wt_path,
                branch=branch,
                purpose=purpose,
                agent_name=agent_name,
            )
        )
        return _redirect(f"/projects/{project_id}")

    @app.post("/projects/{project_id}/worktrees/{wt_id}/delete")
    async def delete_worktree(request: Request, project_id: int, wt_id: int):
        await wstore.delete(wt_id)
        return _redirect(f"/projects/{project_id}")

    @app.post("/projects/{project_id}/branches/{branch:path}/merge")
    async def merge_branch(request: Request, project_id: int, branch: str):
        project = await pstore.get_by_id(project_id)
        if project is None:
            return _error_page(env, request, 404, "Project Not Found",
                               f"No project exists with ID {project_id}.")

        success, error = _merge_branch_and_cleanup_worktree(project.local_path, branch)
        if not success:
            from urllib.parse import urlencode, quote
            params = urlencode({'b': branch, 'e': error})
            return _redirect(
                f"/projects/{project_id}?merge_error={quote(params, safe='')}"
            )

        return _redirect(f"/projects/{project_id}")

    # ── Messages ─────────────────────────────────────────────────────────

    @app.post("/projects/{project_id}/messages")
    async def post_message(
        request: Request,
        project_id: int,
        sender_type: str = Form(...),
        agent_name: str = Form(""),
        content: str = Form(...),
    ):
        await mstore.create(
            Message(
                project_id=project_id,
                sender_type=sender_type,
                agent_name=agent_name,
                content=content,
            )
        )
        return _redirect(f"/projects/{project_id}")

    @app.post("/messages/{msg_id}/reply")
    async def reply_to_message(
        request: Request,
        msg_id: int,
        sender_type: str = Form("user"),
        content: str = Form(...),
    ):
        parent = await mstore.get_by_id(msg_id)
        if parent is None:
            return _error_page(env, request, 404, "Message Not Found",
                               f"No message exists with ID {msg_id}.")

        await mstore.create(
            Message(
                project_id=parent.project_id,
                sender_type=sender_type,
                agent_name="" if sender_type == "user" else parent.agent_name,
                content=content,
                parent_id=msg_id,
            )
        )
        # Redirect back to the project of the parent
        return _redirect(f"/projects/{parent.project_id}")

    @app.post("/messages/{msg_id}/read")
    async def mark_read(msg_id: int):
        await mstore.mark_read(msg_id)
        return HTMLResponse("OK")

    @app.post("/messages/{msg_id}/delete")
    async def delete_message(msg_id: int):
        msg = await mstore.get_by_id(msg_id)
        if msg is None:
            return _error_page(env, request, 404, "Message Not Found",
                               f"No message exists with ID {msg_id}.")
        await mstore.delete(msg_id)
        # Redirect back to project if it had one, otherwise to inbox
        if msg.project_id:
            return _redirect(f"/projects/{msg.project_id}")
        return _redirect("/inbox")

    # ── Inbox ────────────────────────────────────────────────────────────

    @app.get("/api/inbox/count")
    async def api_inbox_count():
        unread = await mstore.list_unread()
        count = len(unread)
        html = (
            f'📬 Inbox <span class="badge">{count}</span>'
            if count else '📬 Inbox'
        )
        return HTMLResponse(html)

    @app.get("/inbox")
    async def inbox(request: Request):
        unread = await mstore.list_unread()
        # Resolve project names
        enriched = []
        for msg in unread:
            project_name = "Unknown"
            if msg.project_id:
                p = await pstore.get_by_id(msg.project_id)
                if p:
                    project_name = p.name
            enriched.append((msg, project_name))

        return _render(
            "inbox.html", env, request,
            messages=enriched,
            unread_count=len(unread),
        )

    # ── API ──────────────────────────────────────────────────────────────

    @app.get("/api/projects")
    async def api_projects():
        """Return all projects as JSON with has_running_tasks flag."""
        projects = await pstore.list_all()
        running_map = has_running_tasks_batch(projects)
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

    @app.get("/api/projects/{project_id}/branches")
    async def api_project_branches(project_id: int):
        """Return git branch status for a project: worktrees, unmerged branches, push state."""
        project = await pstore.get_by_id(project_id)
        if project is None:
            return {"error": "not found"}

        import subprocess
        import pathlib

        repo_path = pathlib.Path(project.local_path)
        result = {"worktrees": [], "branches": []}

        if not (repo_path / ".git").exists():
            return result

        # List git worktrees
        try:
            p = subprocess.run(
                ["git", "worktree", "list", "--porcelain"],
                capture_output=True, text=True, cwd=str(repo_path), timeout=5,
            )
            current_wt = {}
            for line in p.stdout.splitlines():
                if line.startswith("worktree "):
                    if current_wt:
                        result["worktrees"].append(current_wt)
                    current_wt = {"path": line.split(" ", 1)[1]}
                elif line.startswith("branch "):
                    current_wt["branch"] = line.split("refs/heads/", 1)[-1]
                elif line.startswith("HEAD "):
                    current_wt["head"] = line.split(" ", 1)[1]
            if current_wt:
                result["worktrees"].append(current_wt)
        except Exception:
            pass

        # List unmerged branches
        try:
            p = subprocess.run(
                ["git", "branch", "--no-merged", "master", "--format=%(refname:short)|%(upstream:short)"],
                capture_output=True, text=True, cwd=str(repo_path), timeout=5,
            )
            for line in p.stdout.splitlines():
                if not line.strip():
                    continue
                parts = line.split("|")
                branch_name = parts[0].strip()
                remote = parts[1].strip() if len(parts) > 1 and parts[1] else None
                result["branches"].append({
                    "name": branch_name,
                    "pushed": remote is not None,
                    "remote": remote,
                })
        except Exception:
            pass

        return result

    # ── Project Hide/Unhide ───────────────────────────────────────────────

    @app.patch("/api/projects/{project_id}/hide")
    async def api_toggle_hide(request: Request, project_id: int):
        """Hide or unhide a project for the current user."""
        import json as _json

        project = await pstore.get_by_id(project_id)
        if project is None:
            return create_json_response({"error": "not found"}, 404)

        try:
            body = await request.json()
        except _json.JSONDecodeError:
            body = {}

        hidden = bool(body.get("hidden", False))
        await pstore.set_hidden(project_id, hidden)

        return create_json_response({
            "project_id": project_id,
            "hidden": hidden,
        })

    @app.get("/api/projects")
    async def api_list_projects():
        """Return all visible (non-hidden) projects as JSON."""
        projects = await pstore.list_visible()
        return {
            "projects": [
                {
                    "id": p.id,
                    "name": p.name,
                    "repo_url": p.repo_url,
                    "local_path": p.local_path,
                    "description": p.description,
                    "status": p.status,
                    "kanban_board_slug": p.kanban_board_slug,
                    "created_at": p.created_at,
                    "updated_at": p.updated_at,
                }
                for p in projects
            ]
        }

    @app.get("/api/inbox/unread")
    async def api_inbox_unread():
        unread = await mstore.list_unread()
        result = []
        for msg in unread:
            project_name = "Unknown"
            board_slug = None
            local_path = None
            if msg.project_id:
                p = await pstore.get_by_id(msg.project_id)
                if p:
                    project_name = p.name
                    board_slug = p.kanban_board_slug
                    local_path = p.local_path
            result.append({
                "id": msg.id,
                "project_id": msg.project_id,
                "project_name": project_name,
                "kanban_board_slug": board_slug,
                "local_path": local_path,
                "agent_name": msg.agent_name,
                "sender_type": msg.sender_type,
                "content": msg.content,
                "parent_id": msg.parent_id,
                "is_read": msg.is_read,
                "created_at": msg.created_at,
            })
        return {"messages": result}

    # ── Messages API ─────────────────────────────────────────────────────

    @app.get("/api/projects/{project_name:path}/messages")
    async def api_project_messages(request: Request, project_name: str):
        """List messages for a project (looked up by name)."""
        project = None
        for p in await pstore.list_all():
            if p.name == project_name:
                project = p
                break
        if project is None:
            return create_json_response({"error": f"project '{project_name}' not found"}, 404)

        if project.id is None:
            return create_json_response({"error": "project has no id"}, 500)

        messages = await mstore.list_by_project(project.id)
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

    # ── Interrupt Worktree API ────────────────────────────────────────────

    @app.post("/api/projects/{project_name:path}/interrupt")
    async def api_interrupt(request: Request, project_name: str):
        """Create an interrupt worktree from master and register it in the DB."""
        import time
        import subprocess
        import json

        # Parse JSON body
        try:
            body = await request.json()
        except json.JSONDecodeError:
            body = {}
        purpose = body.get("purpose", "")
        agent_name = body.get("agent_name", "")

        # 1. Look up project by name
        project = None
        for p in await pstore.list_all():
            if p.name == project_name:
                project = p
                break
        if project is None:
            return create_json_response({"error": f"project '{project_name}' not found"}, 404)

        repo_path = Path(project.local_path)
        if not (repo_path / ".git").exists():
            return create_json_response({"error": "not a git repository"}, 400)

        # 2. Check main branch is clean
        try:
            status = subprocess.run(
                ["git", "status", "--porcelain"],
                capture_output=True, text=True, cwd=str(repo_path), timeout=10,
            )
            if status.stdout.strip():
                return create_json_response(
                    {"error": "main branch has uncommitted changes. Commit or stash first."}, 409
                )
        except Exception as e:
            return create_json_response({"error": f"git status failed: {e}"}, 500)

        # 3. Generate unique branch name with collision retry
        timestamp = time.strftime("%Y%m%d-%H%M%S")
        suffix = 0
        branch = f"cc/interrupt-{timestamp}"
        wt_path = f"{project.local_path}-interrupt-{timestamp}"

        max_retries = 100
        while suffix < max_retries:
            # Check if branch exists
            check = subprocess.run(
                ["git", "show-ref", "--verify", "--quiet", f"refs/heads/{branch}"],
                cwd=str(repo_path), timeout=5,
            )
            if check.returncode != 0:
                break
            suffix += 1
            branch = f"cc/interrupt-{timestamp}-{suffix:03d}"
            wt_path = f"{project.local_path}-interrupt-{timestamp}-{suffix:03d}"

        if suffix >= max_retries:
            return create_json_response(
                {"error": "too many branch name collisions"}, 500
            )

        # 4. Create git worktree
        try:
            result = subprocess.run(
                ["git", "worktree", "add", "-b", branch, wt_path, "master"],
                capture_output=True, text=True, cwd=str(repo_path), timeout=30,
            )
            if result.returncode != 0:
                error_msg = result.stderr.strip() or result.stdout.strip()
                return create_json_response(
                    {"error": f"git worktree add failed: {error_msg}"}, 500
                )
        except Exception as e:
            return create_json_response({"error": f"git operation failed: {e}"}, 500)

        # 5. Register in DB
        name = f"interrupt-{timestamp}"
        if suffix > 0:
            name = f"interrupt-{timestamp}-{suffix:03d}"

        worktree = await wstore.create(
            Worktree(
                project_id=project.id,
                name=name,
                path=wt_path,
                branch=branch,
                purpose=purpose or "quick interrupt",
                agent_name=agent_name,
                status="active",
            )
        )

        return create_json_response({
            "worktree_id": worktree.id,
            "name": worktree.name,
            "branch": worktree.branch,
            "path": worktree.path,
            "status": worktree.status,
            "purpose": worktree.purpose,
        })

    @app.post("/api/projects/{project_name:path}/resume")
    async def api_resume(request: Request, project_name: str):
        """Merge the most recent active interrupt and clean up its worktree."""
        import subprocess

        # 1. Look up project by name
        project = None
        for p in await pstore.list_all():
            if p.name == project_name:
                project = p
                break
        if project is None:
            return create_json_response({"error": f"project '{project_name}' not found"}, 404)

        # 2. Get most recent active interrupt
        wt = await wstore.get_active_for_project(project.id)
        if wt is None:
            return create_json_response(
                {"error": f"no active interrupt worktree for '{project_name}'"}, 404
            )

        repo_path = Path(project.local_path)
        branch = wt.branch
        wt_path = wt.path

        # 3. Check for uncommitted changes in the interrupt worktree
        uncommitted = False
        wt_path_obj = Path(wt_path)
        if wt_path_obj.exists():
            try:
                dirty_check = subprocess.run(
                    ["git", "status", "--porcelain"],
                    capture_output=True, text=True, cwd=str(wt_path_obj), timeout=10,
                )
                if dirty_check.stdout.strip():
                    uncommitted = True
            except Exception:
                logger.warning("Failed to check dirty status for worktree at %s:",
                               wt_path, exc_info=True)

        if uncommitted:
            return create_json_response(
                {
                    "error": (
                        f"interrupt worktree has uncommitted changes.\n"
                        f"Worktree path: {wt_path}\n"
                        f"Either commit your changes (git add -A && git commit) "
                        f"or discard them with 'cc worktree abandon {project_name}'."
                    ),
                },
                409,
            )

        # 4. Check if branch has commits on top of master
        commits = 0
        try:
            log = subprocess.run(
                ["git", "log", f"master..{branch}", "--oneline"],
                capture_output=True, text=True, cwd=str(repo_path), timeout=10,
            )
            commits = len([l for l in log.stdout.splitlines() if l.strip()])
        except Exception:
            pass

        # 5. Merge
        merge_success = False
        try:
            merge = subprocess.run(
                ["git", "merge", "--no-ff", branch],
                capture_output=True, text=True, cwd=str(repo_path), timeout=30,
            )
            if merge.returncode != 0:
                # Merge conflict — don't delete worktree
                error_msg = merge.stderr.strip() or merge.stdout.strip()
                # Try to abort the merge to leave repo clean
                subprocess.run(
                    ["git", "merge", "--abort"],
                    cwd=str(repo_path), capture_output=True, timeout=5,
                )
                return create_json_response(
                    {"error": f"merge conflict: {error_msg}. Resolve manually or 'cc worktree abandon' to discard."},
                    409,
                )
            merge_success = True
        except subprocess.TimeoutExpired:
            return create_json_response({"error": "merge timed out"}, 500)

        # Pull from origin/master to incorporate remote changes
        pull_ok, pull_err = _pull_origin_master(str(repo_path))
        if not pull_ok:
            return create_json_response({"error": pull_err}, 409)

        # 6. Remove worktree from disk
        wt_removed = False
        try:
            wt_remove = subprocess.run(
                ["git", "worktree", "remove", wt_path, "--force"],
                capture_output=True, text=True, cwd=str(repo_path), timeout=30,
            )
            wt_removed = wt_remove.returncode == 0
        except Exception:
            logger.warning("Failed to remove worktree at %s:", wt_path, exc_info=True)

        # 7. Remove branch
        try:
            subprocess.run(
                ["git", "branch", "-d", branch],
                capture_output=True, text=True, cwd=str(repo_path), timeout=10,
                check=False,
            )
        except Exception:
            logger.warning("Failed to remove branch %s:", branch, exc_info=True)

        # 8. Update DB
        await wstore.update_status(wt.id, "merged")

        return create_json_response({
            "merged": merge_success,
            "branch": branch,
            "commits_merged": commits,
            "worktree_removed": wt_removed,
        })

    @app.post("/api/worktrees/{wt_id:int}/abandon")
    async def api_abandon_worktree(request: Request, wt_id: int):
        """Discard an interrupt worktree without merging."""
        import subprocess

        wt = await wstore.get_by_id(wt_id)
        if wt is None:
            return create_json_response({"error": "worktree not found"}, 404)

        # Get project for repo path
        project = await pstore.get_by_id(wt.project_id)
        if project is None:
            return create_json_response({"error": "project not found"}, 404)

        repo_path = Path(project.local_path)
        branch = wt.branch
        wt_path = wt.path

        # Remove worktree from disk
        try:
            subprocess.run(
                ["git", "worktree", "remove", wt_path, "--force"],
                capture_output=True, text=True, cwd=str(repo_path), timeout=30,
                check=False,
            )
        except Exception:
            pass

        # Force-delete branch
        try:
            subprocess.run(
                ["git", "branch", "-D", branch],
                capture_output=True, text=True, cwd=str(repo_path), timeout=10,
                check=False,
            )
        except Exception:
            pass

        # Update DB
        await wstore.update_status(wt.id, "abandoned")

        return create_json_response({
            "abandoned": True,
            "branch": branch,
        })

    @app.get("/api/worktrees")
    async def api_list_worktrees(
        request: Request,
        status: str = "",
        project: str = "",
    ):
        """List worktrees with optional status and project filters."""
        status_filter = status if status else None
        project_id = None
        if project:
            for p in await pstore.list_all():
                if p.name == project:
                    project_id = p.id
                    break
            if project_id is None:
                return {"worktrees": []}

        wts = await wstore.list_all(status=status_filter, project_id=project_id)

        # Enrich with project name
        result = []
        for wt in wts:
            proj = await pstore.get_by_id(wt.project_id)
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

    @app.get("/api/worktrees/current")
    async def api_worktree_current(request: Request, path: str = ""):
        """Check if the given path is inside a registered active worktree."""
        if not path:
            return {"in_worktree": False, "worktree": None}

        wt = await wstore.find_by_path(path)
        if wt is None:
            return {"in_worktree": False, "worktree": None}

        proj = await pstore.get_by_id(wt.project_id)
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

    return app


def create_json_response(data: dict, status_code: int = 200):
    """Return a plain JSON response without template rendering."""
    import json as _json
    from fastapi.responses import Response
    return Response(
        content=_json.dumps(data, default=str),
        media_type="application/json",
        status_code=status_code,
    )
