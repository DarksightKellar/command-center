---
name: command-center-workflow
description: End-to-end workflow for the Command Center project tracking dashboard — posting messages, syncing to kanban, agent worktrees, and replies.
version: 1.0.0
author: Hermes Agent + Kelvin
metadata:
  hermes:
    tags: [command-center, dashboard, kanban, worktree, agent-orchestration]
---

# Command Center Workflow

## Architecture

```
Dashboard (FastAPI + SQLite)
  ├── Projects (repos, kanban_board_slug)
  ├── Worktrees (git worktree per task)
  ├── Messages (user ↔ agent threads)
  └── API (/api/inbox/unread, /api/inbox/count)
         │
         ▼
Sync Cron (every 5 min, no_agent=true)
  └── ~/.hermes/scripts/command-center-sync.py
         │
         ├── Reads unread messages via API
         ├── Creates git worktree in project repo
         ├── Creates kanban task with WORKTREE path in body
         └── Marks message read
              │
              ▼
Kanban Worker (profile: backend-eng)
  └── Claims task, reads WORKTREE path, cd's in
         │
         ├── Works in isolation (no diff conflicts)
         ├── Posts progress updates via cc reply <id>
         └── Pushes branch, creates PR
              │
              ▼
Dashboard (HTMX auto-refresh every 30s)
  └── Shows reply in thread, updates inbox badge
```

## Key Commands

### Dashboard Server

```bash
cd /home/kel/projects/command-center
.venv/bin/python run.py
# → http://127.0.0.1:8765
```

### Agent CLI (bin/cc)

```bash
# From any workspace:
cc inbox                          # Check unread agent messages
cc reply <msg_id> "done. summary" # Reply to a message
cc read <msg_id>                  # Mark as read
cc post <project> "message"       # Post a new message to project
```

### Kanban Board

```bash
hermes kanban boards create <slug>           # Create board for a project
hermes kanban boards list                     # List all boards
hermes kanban boards switch <slug>            # Switch active board
```

### Sync Cron

```bash
hermes cron list                              # See sync job
hermes cron run e317a02aeb9f                  # Trigger sync manually
```

## Operational Flow

### 1. Setup a project for kanban sync

```bash
# In the dashboard → project detail → set Kanban Board Slug to the project name
# (e.g., "furoo", "postmortem"). The sync cron auto-creates the board.
# Or via DB:
sqlite3 data/command_center.db \
  "UPDATE projects SET kanban_board_slug = 'furoo' WHERE name = 'Furoo';"
```

That's it — no manual board creation needed. The sync cron calls
`hermes kanban boards create <slug>` automatically if the board doesn't exist.

### 2. Post a message from the dashboard

1. Open project detail page
2. Click "+ New Message"
3. Select "Agent" sender type, set agent name
4. Write the task/request
5. Submit

### 3. Sync cron picks it up (within 5 min)

The cron script:
1. Finds the unread message
2. Creates a git worktree: `git worktree add <project>-cc-msg<N> -b cc/msg-<N>`
3. Creates a kanban task on the project's board
4. The task body contains: WORKTREE path, PROJECT path, BRANCH, instructions
5. Marks message as read

### 4. Kanban worker claims and works

The worker profile sees the task, reads the WORKTREE line, and cd's into it.
It works in isolation, posts progress updates via `cc reply <id> "update"`,
and pushes the branch when done.

### 5. User sees progress

- Dashboard auto-refreshes the inbox badge every 30s
- Thread shows all agent replies in chronological order
- Kanban board shows task status (running → done)

## Pitfalls

- **Stale worktree branches**: If a sync fails mid-way (e.g., kanban create fails), the worktree branch already exists. Clean up manually:
  ```bash
  cd <project> && git branch -D cc/msg-<N>
  ```
- **Worker needs cc CLI in PATH**: The kanban worker environment must have `bin/cc` accessible. Add to PATH or symlink.
- **Worker needs GitHub creds**: For push, the worker environment needs `GITHUB_TOKEN` or SSH keys. Without it, commits stay local.
- **Board slug must match exactly**: The `kanban_board_slug` in the dashboard must match the kanban board slug from `hermes kanban boards list`.
- **Sync cron assumes server on 127.0.0.1:8765**: Set `COMMAND_CENTER_URL` env var if running elsewhere.

## File Locations

| File | Purpose |
|------|---------|
| `/home/kel/projects/command-center/` | Dashboard repo |
| `~/.hermes/scripts/command-center-sync.py` | Sync cron script |
| `bin/cc` | Agent CLI |
| `~/.hermes/kanban/boards/` | Kanban board DBs |
| `data/command_center.db` | Dashboard DB (gitignored) |
