"""FastAPI application factory."""

from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from jinja2 import Environment, FileSystemLoader

from command_center.config import TEMPLATES_DIR, STATIC_DIR
from command_center.db import Database
from command_center.messages import MessageStore
from command_center.projects import ProjectStore
from command_center.worktrees import WorktreeStore


def _render(template_name: str, env: Environment, request: Request, **kwargs) -> HTMLResponse:
    """Render a Jinja2 template with the given context."""
    template = env.get_template(template_name)
    return HTMLResponse(template.render(request=request, **kwargs))


def create_app(db: Database) -> FastAPI:
    """Build and return the FastAPI application."""
    app = FastAPI(title="Command Center")

    env = Environment(loader=FileSystemLoader(str(TEMPLATES_DIR)))
    pstore = ProjectStore(db)
    wstore = WorktreeStore(db)
    mstore = MessageStore(db)

    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.get("/")
    async def dashboard(request: Request):
        projects = await pstore.list_all()
        unread_count = len(await mstore.list_unread())
        return _render(
            "dashboard.html", env, request,
            projects=projects, unread_count=unread_count,
        )

    return app
