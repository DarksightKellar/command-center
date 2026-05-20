"""Command Center runner — starts the web dashboard."""

import asyncio
import os
import sys

import uvicorn

from command_center.app import create_app
from command_center.config import DB_PATH
from command_center.db import Database


async def main() -> None:
    """Initialize database and start the server."""
    db = Database(DB_PATH)
    await db.initialize()
    app = create_app(db)

    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "8765"))

    config = uvicorn.Config(app, host=host, port=port, log_level="info")
    server = uvicorn.Server(config)
    print(f"\n  ⚡ Command Center running at http://{host}:{port}\n")
    await server.serve()


if __name__ == "__main__":
    asyncio.run(main())
