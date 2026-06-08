"""FastAPI routers for the Command Center."""

from command_center.routers.api import router as api_router
from command_center.routers.html import router as html_router

__all__ = ["api_router", "html_router"]
