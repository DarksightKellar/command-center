"""FastAPI application factory."""

import asyncio
import logging
import os
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from pathlib import Path
from time import monotonic

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from jinja2 import Environment, FileSystemLoader

from command_center.config import DB_PATH, TEMPLATES_DIR, STATIC_DIR
from command_center.cron_sync import run_sync_detection_pass
from command_center.db import Database
from command_center.models import Project
from command_center.projects import ProjectStore
from command_center.routers import api, html
from command_center.exceptions import GitCommandError
from command_center.utils import (
    render_template,
    error_page,
)

# Overridable for tests
SELF_REPO_PATH: str | None = None
SELF_REPO_URL = "https://github.com/DarksightKellar/command-center"

logger = logging.getLogger(__name__)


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
        except (GitCommandError, ValueError, OSError) as e:
            logger.error("Periodic sync pass failed: %s", e)
        except Exception:
            logger.exception("Periodic sync pass failed — unexpected error")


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

    # Store shared state on app for routers to access
    env = Environment(loader=FileSystemLoader(str(TEMPLATES_DIR)))
    app.state.db = db
    app.state.env = env

    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.exception_handler(Exception)
    async def global_exception_handler(request: Request, exc: Exception):
        """Catch-all for unhandled exceptions — renders error page instead of raw traceback."""
        logger.exception("Unhandled exception on %s %s:", request.method, request.url.path)
        return error_page(env, request, 500, "Internal Server Error",
                          "Something went wrong. The error has been logged. "
                          "Check the server logs for details.")

    # Include routers
    app.include_router(html.router)
    app.include_router(api.router)

    return app
