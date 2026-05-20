# Command Center — Project Tracking Dashboard MVP

> **For Hermes:** Use subagent-driven-development skill to implement this plan task-by-task.

**Goal:** Build a web dashboard (command center) for tracking multiple projects, their git worktrees, agent assignments, and a bidirectional message system between user and agents.

**Architecture:** FastAPI backend with SQLite persistence, Jinja2 + HTMX server-rendered frontend. No SPA — pages render on the server, HTMX provides partial updates. GitPython for git/worktree operations. The dashboard project self-registers on first launch.

**Tech Stack:** Python 3.12, FastAPI, SQLite (aiosqlite), Jinja2, HTMX (CDN), GitPython, Pydantic v2, pytest, uvicorn

---

## Task 1: Project scaffold — Python package, dependencies, config

**Objective:** Create the project skeleton with dependencies and a working `command_center` package.

**Files:**
- Create: `pyproject.toml`
- Create: `command_center/__init__.py`
- Create: `command_center/config.py`
- Create: `.gitignore`

**Step 1: Write pyproject.toml**

```toml
[project]
name = "command-center"
version = "0.1.0"
requires-python = ">=3.12"
dependencies = [
    "fastapi>=0.115.0",
    "uvicorn[standard]>=0.34.0",
    "jinja2>=3.1.0",
    "gitpython>=3.1.0",
    "aiosqlite>=0.20.0",
    "pydantic>=2.0.0",
]

[project.optional-dependencies]
dev = [
    "pytest>=8.0",
    "pytest-asyncio>=0.24.0",
    "httpx>=0.28.0",
]

[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"
```

**Step 2: Create command_center/__init__.py** (empty)

**Step 3: Create command_center/config.py**

```python
import pathlib

DB_PATH = pathlib.Path("data/command_center.db")
TEMPLATES_DIR = pathlib.Path(__file__).parent / "templates"
STATIC_DIR = pathlib.Path(__file__).parent / "static"
```

**Step 4: Create .gitignore**

```
__pycache__/
*.pyc
.venv/
data/
.env
*.egg-info/
dist/
```

**Step 5: Install deps and verify**

```bash
cd /home/kel/projects/command-center && uv pip install -e ".[dev]"
python -c "import command_center; print('OK')"
```

**Step 6: Commit**

```bash
git init && git add -A && git commit -m "chore: scaffold command-center project"
```

---

## Task 2: Database layer — models, schema, connection

**Objective:** Create SQLite schema and async database connection manager.

**Files:**
- Create: `command_center/db.py`
- Create: `tests/test_db.py`

**Step 1: Write failing test for DB initialization**

```python
# tests/test_db.py
import pytest
from command_center.db import Database

@pytest.mark.asyncio
async def test_database_creates_tables(tmp_path):
    db_path = tmp_path / "test.db"
    db = Database(db_path)
    await db.initialize()

    # Verify tables exist
    async with db.connection() as conn:
        cursor = await conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
        )
        tables = [row[0] for row in await cursor.fetchall()]
        assert "projects" in tables
        assert "worktrees" in tables
        assert "messages" in tables
```

**Step 2: Run test — expect FAIL (Database not defined)**

```bash
cd /home/kel/projects/command-center && python -m pytest tests/test_db.py -v
```

**Step 3: Write minimal Database class with schema**

```python
# command_center/db.py
import aiosqlite
import pathlib

SCHEMA = """
CREATE TABLE IF NOT EXISTS projects (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    repo_url TEXT,
    local_path TEXT NOT NULL,
    description TEXT DEFAULT '',
    status TEXT DEFAULT 'active',
    created_at TEXT DEFAULT (datetime('now')),
    updated_at TEXT DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS worktrees (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    path TEXT NOT NULL,
    branch TEXT NOT NULL,
    purpose TEXT DEFAULT '',
    agent_name TEXT DEFAULT '',
    status TEXT DEFAULT 'active',
    created_at TEXT DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER REFERENCES projects(id) ON DELETE CASCADE,
    worktree_id INTEGER REFERENCES worktrees(id) ON DELETE SET NULL,
    agent_name TEXT DEFAULT '',
    sender_type TEXT NOT NULL CHECK(sender_type IN ('user', 'agent')),
    content TEXT NOT NULL,
    parent_id INTEGER REFERENCES messages(id) ON DELETE CASCADE,
    is_read INTEGER DEFAULT 0,
    created_at TEXT DEFAULT (datetime('now'))
);
"""

class Database:
    def __init__(self, path: pathlib.Path):
        self.path = path

    async def initialize(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        async with aiosqlite.connect(str(self.path)) as db:
            await db.execute("PRAGMA foreign_keys = ON")
            await db.executescript(SCHEMA)
            await db.commit()

    def connection(self):
        return aiosqlite.connect(str(self.path))
```

**Step 4: Run test — expect PASS**

**Step 5: Commit**

---

## Task 3: Project CRUD operations

**Objective:** Create, read, update, list projects via the database layer.

**Files:**
- Create: `command_center/models.py`
- Create: `command_center/projects.py`
- Create: `tests/test_projects.py`

**Step 1: Write failing test for project creation**

```python
# tests/test_projects.py
import pytest
from command_center.db import Database
from command_center.projects import ProjectStore
from command_center.models import Project

@pytest.mark.asyncio
async def test_create_and_list_projects(tmp_path):
    db = Database(tmp_path / "test.db")
    await db.initialize()
    store = ProjectStore(db)

    p = await store.create(Project(
        name="test-repo",
        repo_url="https://github.com/user/test",
        local_path="/tmp/test",
        description="A test project"
    ))

    assert p.id is not None
    assert p.name == "test-repo"
    assert p.status == "active"

    projects = await store.list_all()
    assert len(projects) == 1
    assert projects[0].name == "test-repo"
```

**Step 2: Run test — expect FAIL**

**Step 3: Implement ProjectStore with create and list_all**

**Step 4: Run test — expect PASS**

**Step 5: Add tests for get_by_id, update_status**

**Step 6: Implement those methods**

**Step 7: Commit**

---

## Task 4: Worktree operations

**Objective:** CRUD for worktrees, linked to projects.

**Files:**
- Create: `command_center/worktrees.py`
- Create: `tests/test_worktrees.py`

**Step 1: Write failing test for worktree creation**

**Step 2: Run test — expect FAIL**

**Step 3: Implement WorktreeStore with create, list_by_project, delete**

**Step 4: Run test — expect PASS**

**Step 5: Commit**

---

## Task 5: Message operations

**Objective:** Store and retrieve messages with sender_type, read status, threading.

**Files:**
- Create: `command_center/messages.py`
- Create: `tests/test_messages.py`

**Step 1: Write failing test for message creation and retrieval**

**Step 2: Run test — expect FAIL**

**Step 3: Implement MessageStore with create, list_by_project, list_unread, mark_read, get_thread**

**Step 4: Run test — expect PASS**

**Step 5: Commit**

---

## Task 6: FastAPI application skeleton + dashboard home

**Objective:** Wire up FastAPI, serve the dashboard home page with all projects.

**Files:**
- Create: `command_center/app.py`
- Create: `command_center/templates/base.html`
- Create: `command_center/templates/dashboard.html`
- Create: `command_center/templates/partials/project_card.html`
- Create: `tests/test_app.py`

**Step 1: Write failing test for home page**

```python
# tests/test_app.py
import pytest
from httpx import AsyncClient, ASGITransport
from command_center.app import create_app
from command_center.db import Database

@pytest.fixture
async def app(tmp_path):
    db = Database(tmp_path / "test.db")
    await db.initialize()
    app = create_app(db)
    return app

@pytest.mark.asyncio
async def test_dashboard_loads(app):
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.get("/")
        assert resp.status_code == 200
        assert "Command Center" in resp.text
```

**Step 2: Run test — expect FAIL**

**Step 3: Implement create_app with / route and Jinja2 templates**

**Step 4: Run test — expect PASS**

**Step 5: Commit**

---

## Task 7: Project detail page + create project form

**Objective:** View project details (worktrees, messages) and add new projects.

**Files:**
- Create: `command_center/templates/project_detail.html`
- Create: `command_center/templates/partials/project_form.html`

**Step 1: Write failing tests for /projects/{id} and POST /projects**

**Step 2: Run tests — expect FAIL**

**Step 3: Implement routes with templates**

**Step 4: Run tests — expect PASS**

**Step 5: Commit**

---

## Task 8: Message inbox + reply system

**Objective:** View unread messages across all projects, reply to messages, mark as read.

**Files:**
- Create: `command_center/templates/inbox.html`
- Create: `command_center/templates/partials/message_thread.html`

**Step 1: Write failing tests for /inbox, POST /messages/{id}/reply, POST /messages/{id}/read**

**Step 2: Run tests — expect FAIL**

**Step 3: Implement routes**

**Step 4: Run tests — expect PASS**

**Step 5: Commit**

---

## Task 9: Worktree management UI

**Objective:** Form to create worktrees for a project, view existing worktrees, delete.

**Files:**
- Create: `command_center/templates/partials/worktree_list.html`
- Create: `command_center/templates/partials/worktree_form.html`

**Step 1: Write failing tests for worktree create/delete routes**

**Step 2: Run tests — expect FAIL**

**Step 3: Implement routes + templates**

**Step 4: Run tests — expect PASS**

**Step 5: Commit**

---

## Task 10: Self-registration — dashboard tracks itself

**Objective:** On first launch, the command-center project registers itself in the database. Add "self" indicator in UI.

**Files:**
- Modify: `command_center/app.py`
- Modify: `command_center/templates/dashboard.html`

**Step 1: Write failing test for self-registration**

**Step 2: Run test — expect FAIL**

**Step 3: Implement — check on startup if project with repo_url matching current repo exists, create if not**

**Step 4: Run test — expect PASS**

**Step 5: Commit**

---

## Task 11: Git worktree creation (real git operations)

**Objective:** When a worktree is created via the UI, actually run `git worktree add` in the project's repo.

**Files:**
- Modify: `command_center/worktrees.py`
- Create: `tests/test_git_ops.py`

**Step 1: Write failing test — creates a temp git repo, creates a worktree via the store**

**Step 2: Run test — expect FAIL**

**Step 3: Implement git worktree add using GitPython**

**Step 4: Run test — expect PASS**

**Step 5: Commit**

---

## Task 12: Polish — styling, HTMX partials, final integration

**Objective:** CSS styling, HTMX swaps for smooth interactions, final integration test.

**Files:**
- Create: `command_center/static/style.css`
- Modify: all templates for HTMX

**Step 1: Add CSS with dark theme**

**Step 2: Add HTMX attributes to forms for inline updates**

**Step 3: Full integration smoke test**

**Step 4: Commit**

---

## Task 13: GitHub private repo setup + push

**Objective:** Create private GitHub repo and push.

**Step 1: Create repo on GitHub**

```bash
gh repo create DarksightKellar/command-center --private --source=. --remote=origin --push
```

**Step 2: Verify push**

```bash
gh repo view DarksightKellar/command-center
```
