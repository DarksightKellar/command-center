# Interrupt Worktrees

Interrupt worktrees let you pause your current work in the Command Center
to handle something urgent, then seamlessly merge your changes back.

## Quick start

```bash
# Create an interrupt worktree from master
cc interrupt command-center --purpose="fix login bug" --agent=hermes

# Work inside it
cd /path/to/command-center-interrupt-20260520-174500
# ... make changes, git commit ...

# Merge changes back + clean up
cc resume command-center
```

## Commands

### CRUD commands (work anywhere, including inside interrupt worktrees)

| Command | Description |
|---|---|
| `cc inbox` | List unread agent messages across all projects |
| `cc messages <project>` | List messages for a specific project |
| `cc reply <msg_id> <text>` | Reply to a message |
| `cc read <msg_id>` | Mark a message as read |
| `cc delete <msg_id>` | Delete a message (prompts for confirmation) |
| `cc post <project> <text>` | Post a new message to a project |

These are HTTP calls to the Command Center server — they work from any directory, including inside an interrupt worktree.

### Interrupt / resume commands

### `cc interrupt <project> [--purpose=<text>] [--agent=<name>]`

Creates a new git worktree from `master` for isolated work.

- Branch name: `cc/interrupt-<timestamp>` (e.g. `cc/interrupt-20260520-174500`)
- Path: `{project.local_path}-interrupt-<timestamp>`
- Registers the worktree in the Command Center database with status `active`
- Prints the worktree path so you can `cd` into it

**Requirements:**
- The project must exist in Command Center
- The project's `local_path` must be a git repo
- The main branch (master) must be clean — no uncommitted changes

### `cc resume <project>`

Merges the most recent active interrupt worktree into master and cleans up.

- Checks for uncommitted changes in the worktree FIRST — refuses to resume if dirty
- Merges with `git merge --no-ff`
- Removes the worktree directory with `git worktree remove --force`
- Deletes the branch with `git branch -d`
- Updates the database record to status `merged`

If there are no active interrupts, prints a message and exits code 0.

### `cc worktree abandon <project> [--force]`

Discards an interrupt worktree without merging any changes.

- Deletes the worktree directory
- Force-deletes the branch with `git branch -D`
- Updates the database record to status `abandoned`

Prompts for confirmation unless `--force` is passed.

### `cc worktree list [<project>]`

Lists all active interrupt worktrees. Optionally filter by project name.

### `cc worktree status`

Checks if your current working directory is inside a registered interrupt
worktree. Prints the worktree details and a reminder to `cc resume` when done.

## API Endpoints

| Method | Path | Description |
|--------|------|-------------|
| POST | `/api/projects/<name>/interrupt` | Create interrupt worktree |
| POST | `/api/projects/<name>/resume` | Merge + cleanup most recent interrupt |
| POST | `/api/worktrees/<id>/abandon` | Discard worktree without merging |
| GET | `/api/worktrees?status=&project=` | List worktrees with filters |
| GET | `/api/worktrees/current?path=<cwd>` | Check if path is inside a worktree |
| GET | `/api/projects/<name>/messages` | List messages for a project (by name) |
| POST | `/messages/<id>/delete` | Delete a message |

## Edge Cases

| Scenario | Behavior |
|----------|----------|
| Project not found | Error, exit 1 |
| Not a git repo | Error, exit 1 |
| Dirty main branch | Error: commit or stash first |
| Uncommitted changes in worktree on resume | Error: commit first or abandon |
| Branch name collision | Retries with incremented suffix |
| Resume with no active interrupt | Message, exit 0 |
| Merge conflict on resume | Error, exit 1; worktree preserved |
| Multiple active interrupts | `cc resume` picks most recent |
| Nested interrupts | Supported — creates from master each time |

## How It Works

The CLI (`bin/cc`) is a thin client — it sends JSON POST/GET to the Command
Center server over HTTP. The server (`command_center/app.py`) handles all
git operations via `subprocess.run` and persists worktree state in SQLite.
