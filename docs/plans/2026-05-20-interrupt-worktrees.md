# Interrupt Worktree Feature — Requirements & Design

> Target: `bin/cc` CLI + `command_center/worktrees.py` + `command_center/app.py`
>
> Root task: [cc-msg#55] "I should be able to interrupt with worktrees, just common crud and divisibility actions."

---

## 1. Problem Statement

The Command Center tracks projects with git repos. Agents (Hermes workers, cron jobs, human operators) work in git worktrees to isolate their changes. Currently there is no CLI command to:

1. **Interrupt** — create an ephemeral worktree from master to do a quick fix/CRUD without dirtying your main worktree.
2. **Resume** — merge the interrupt branch back, remove the worktree, and return to where you were.

The user's exact words: *"I should be able to interrupt with worktrees, just common crud and divisibility actions."*

---

## 2. Glossary

| Term | Definition |
|---|---|
| **Interrupt worktree** | A temporary git worktree created from the project's default branch (master/main). Used for isolated quick work. |
| **CRUD actions** | Existing `cc` operations: `inbox` (read), `reply` (create), `read` (mark read), `post` (create message), plus project/worktree management. These are HTTP calls to the CC server — worktree-agnostic. |
| **Division actions** | Actions that split or route work across worktrees: decomposing a message into kanban tasks, assigning agents to worktrees, creating child worktrees. The interrupt worktree is itself a division action. |
| **Resume** | Merge interrupt branch → master, delete the git worktree + branch, mark DB record as merged. |
| **Abandon** | Delete the git worktree + branch WITHOUT merging. Discard all changes. |

---

## 3. CLI Commands — Exact Interface

### 3.1 `cc interrupt <project>`

```
cc interrupt <project> [--purpose=<text>] [--agent=<name>]
```

**What it does:**

1. Look up `<project>` by name in the CC database via HTTP API.
2. Verify the project's `local_path` is a git repo with a clean working tree (no uncommitted changes on the main branch).
3. Generate a unique branch name: `cc/interrupt-<timestamp>` (e.g., `cc/interrupt-20260520-174500`).
4. Run `git worktree add -b <branch> <wt-path> master` in the project's repo.
   - `<wt-path>` = `{project.local_path}-interrupt-<timestamp>`
5. Register the worktree in the CC database via `POST /api/worktrees`:
   ```json
   {
     "project_id": <id>,
     "name": "interrupt-<timestamp>",
     "path": "<wt-path>",
     "branch": "cc/interrupt-<timestamp>",
     "purpose": "<user-supplied or 'quick interrupt'>",
     "agent_name": "<user-supplied or ''>",
     "status": "active"
   }
   ```
6. Print to stdout:
   ```
   Interrupted — working in: <wt-path>
   Branch: cc/interrupt-<timestamp>
   Run 'cc resume <project>' when done.
   ```
7. Exit 0.

**Edge cases:**
- Project not found → `Error: project '<name>' not found` → exit 1.
- Project has no git repo → `Error: not a git repository` → exit 1.
- Main branch has uncommitted changes → `Error: main branch has uncommitted changes. Commit or stash first.` → exit 1.
- Branch name collision → retry with incremented timestamp suffix.

### 3.2 `cc resume <project>`

```
cc resume <project>
```

**What it does:**

1. Look up `<project>` by name via HTTP API.
2. Query the CC API for the most recent `active` interrupt worktree for this project.
3. If none found → `No active interrupt worktree for '<project>'` → exit 0.
4. Check if the interrupt worktree's branch exists and has commits on top of master:
   - `git log master..<branch> --oneline` — if empty, nothing to merge.
5. If there are commits to merge:
   - Switch to the main worktree (the project's `local_path`).
   - Run `git merge --no-ff <branch>`.
   - If merge conflict → `Error: merge conflict. Resolve manually or run 'cc worktree abandon' to discard.` → exit 1.
6. Run `git worktree remove <wt-path> --force`.
7. Run `git branch -d <branch>` (safe delete — won't delete unmerged).
8. Update the DB worktree record: status → `"merged"`.
9. Print:
   ```
   Resumed. Merged branch 'cc/interrupt-<timestamp>' into master.
   Worktree removed: <wt-path>
   ```
10. Exit 0.

**Edge cases:**
- No active interrupt → exit 0 with message, not an error.
- Merge conflict → exit 1 with clear message; do NOT delete worktree.
- Worktree path missing on disk → still update DB record to `"merged"`, warn about missing path.

### 3.3 `cc worktree abandon <project>`

```
cc worktree abandon <project>
```

**What it does:**

1. Same lookup as `resume`.
2. Run `git worktree remove <wt-path> --force`.
3. Run `git branch -D <branch>` (force delete).
4. Update DB status → `"abandoned"`.
5. Print: `Abandoned interrupt worktree for '<project>'.`
6. Exit 0.

**Safety:** This is destructive. The CLI should prompt for confirmation unless `--force` is passed.

```
cc worktree abandon <project>          # prompts "Discard all changes? [y/N]"
cc worktree abandon <project> --force  # no prompt
```

### 3.4 `cc worktree list [<project>]`

```
cc worktree list              # list all active interrupt worktrees across all projects
cc worktree list <project>    # list for one project
```

**Output format:**
```
  [1] command-center  interrupt-20260520-174500  active  2 min ago  "fix login bug"
  [2] command-center  interrupt-20260520-180000  active  30 min ago "refactor auth"
  [3] furoo            interrupt-20260519-120000  merged  1 day ago   "quick style fix"
```

Columns: `[id]`, project name, worktree name, status, age, purpose.

### 3.5 `cc worktree status`

```
cc worktree status
```

**What it does:** Checks the CC API to see if the current working directory is inside a registered interrupt worktree. Prints context.

```
Not in an interrupt worktree.
```
or
```
In interrupt worktree: command-center/interrupt-20260520-174500
Purpose: fix login bug
Age: 2 minutes
Run 'cc resume command-center' when done.
```

---

## 4. CRUD and Division Actions Within the Interrupt Worktree

### 4.1 CRUD actions (HTTP-based — worktree-agnostic)

These existing `cc` commands work from ANY directory, including inside an interrupt worktree:

| Command | What it does |
|---|---|
| `cc inbox` | List unread messages across all projects |
| `cc reply <msg_id> <text>` | Reply to a message |
| `cc read <msg_id>` | Mark message as read |
| `cc post <project> <text>` | Post a new message to a project |

They are HTTP calls to `http://127.0.0.1:8765` — they don't touch the filesystem.

### 4.2 Division actions (new in the interrupt worktree)

These are actions that split or route work across worktrees:

| Action | How it works in interrupt context |
|---|---|
| **Decompose a message into kanban tasks** | Read inbox → reply to a message → the CC cron/sync bot picks it up and creates kanban tasks. The interrupt worktree is a natural place for this review/triage work. |
| **Create project** | `cc post` can trigger project creation. Not filesystem-dependent. |
| **Merge branches** | The `cc merge <project> <branch>` route (existing) works regardless of which worktree you're in. |

**Key insight:** Division actions are *state changes in the CC database*, not filesystem operations. The interrupt worktree provides isolation for any *code changes* the agent makes while performing these administrative actions, but the CC operations themselves work over HTTP.

### 4.3 Code-level CRUD within the interrupt worktree

When the agent needs to make actual code changes (edit files, add features, fix bugs) as part of the interrupt, those changes go in the interrupt worktree. The workflow:

```
cc interrupt command-center --purpose "fix typo in README"
cd /home/kel/projects/command-center-interrupt-20260520-174500
# ... make code changes ...
git add -A && git commit -m "fix: typo in README"
cc resume command-center
# changes are now merged into master
```

---

## 5. New API Endpoints Required

The CLI needs new API endpoints on the CC server:

### 5.1 `POST /api/projects/<name>/interrupt`

Creates a git worktree + DB record atomically.

**Request body (JSON):**
```json
{
  "purpose": "fix login bug",
  "agent_name": "hermes-worker"
}
```

**Response (200):**
```json
{
  "worktree_id": 42,
  "branch": "cc/interrupt-20260520-174500",
  "path": "/home/kel/projects/command-center-interrupt-20260520-174500",
  "status": "active"
}
```

**Errors:**
- 404: project not found
- 409: main branch is dirty
- 500: git operation failed

### 5.2 `POST /api/projects/<name>/resume`

Merges the interrupt branch, removes the worktree from disk and DB.

**Response (200):**
```json
{
  "merged": true,
  "branch": "cc/interrupt-20260520-174500",
  "commits_merged": 3,
  "worktree_removed": true
}
```

**Errors:**
- 404: no active interrupt worktree
- 409: merge conflict

### 5.3 `POST /api/worktrees/<id>/abandon`

Discards an interrupt worktree without merging.

**Response (200):**
```json
{
  "abandoned": true,
  "branch": "cc/interrupt-20260520-174500"
}
```

### 5.4 `GET /api/worktrees?project=<name>&status=active`

List active worktrees, optional project filter.

**Response (200):**
```json
{
  "worktrees": [
    {
      "id": 42,
      "project_id": 1,
      "project_name": "command-center",
      "name": "interrupt-20260520-174500",
      "path": "/home/kel/...",
      "branch": "cc/interrupt-20260520-174500",
      "purpose": "fix login bug",
      "agent_name": "",
      "status": "active",
      "created_at": "2026-05-20 17:45:00"
    }
  ]
}
```

### 5.5 `GET /api/worktrees/current?path=<cwd>`

Check if the given path is inside a registered worktree.

**Response (200):**
```json
{
  "in_worktree": true,
  "worktree": { ... }  // or null
}
```

---

## 6. Workflow: End-to-End

```
                    ┌──────────────────────────────┐
                    │ Agent working in main repo    │
                    │ or another worktree           │
                    └──────────┬───────────────────┘
                               │ cc interrupt <project>
                               ▼
                    ┌──────────────────────────────┐
                    │ git worktree add -b           │
                    │ cc/interrupt-<ts> <path>      │
                    │ POST /api/.../interrupt       │
                    └──────────┬───────────────────┘
                               │ cd <wt-path>
                               ▼
╔═══════════════════════════════════════════════════╗
║             INTERRUPT WORKTREE                    ║
║                                                   ║
║  ┌─────────┐  ┌──────────┐  ┌──────────────────┐ ║
║  │ cc inbox │  │ git add  │  │ edit files       │ ║
║  │ cc reply │  │ git cmmt │  │ run tests        │ ║
║  │ cc read  │  │          │  │                  │ ║
║  └─────────┘  └──────────┘  └──────────────────┘ ║
║       ▲              ▲               ▲           ║
║       │              │               │           ║
║    HTTP to CC    code changes    code changes     ║
║    (works from   (in wt)        (in wt)           ║
║     anywhere)                                     ║
╚═══════════════════════════════════════════════════╝
                               │
                               │ cc resume <project>
                               ▼
                    ┌──────────────────────────────┐
                    │ git merge <branch> → master   │
                    │ git worktree remove <path>    │
                    │ git branch -d <branch>        │
                    │ UPDATE worktrees SET status   │
                    └──────────────────────────────┘
                               │
                               ▼
                    ┌──────────────────────────────┐
                    │ Back to main workspace.       │
                    │ Changes merged. Interrupt wt  │
                    │ cleaned up.                   │
                    └──────────────────────────────┘
```

---

## 7. Acceptance Criteria

### 7.1 Core interrupt/resume cycle

- [ ] `cc interrupt <project>` creates a git worktree from master, registers it in CC DB, prints path.
- [ ] `cc resume <project>` merges the interrupt branch into master, removes the worktree + branch, updates DB.
- [ ] Interrupt worktree uses branch naming convention: `cc/interrupt-<timestamp>`.
- [ ] Interrupt worktree path: `{project.local_path}-interrupt-<timestamp>`.

### 7.2 CRUD during interrupt

- [ ] `cc inbox`, `cc reply`, `cc read`, `cc post` all work from inside the interrupt worktree.
- [ ] Code changes (file edits, git commits) in the interrupt worktree are correctly merged on `cc resume`.
- [ ] Uncommitted changes in the interrupt worktree cause `cc resume` to warn and suggest commit.

### 7.3 Division actions

- [ ] Creating a kanban task from a message (via reply) works during an interrupt.
- [ ] The interrupt worktree itself appears in `cc worktree list` as a division artifact.

### 7.4 Edge cases

- [ ] `cc resume` with no active interrupt prints a message and exits 0 (not an error).
- [ ] `cc interrupt` when main branch has uncommitted changes → exits 1 with clear message.
- [ ] `cc interrupt` when project doesn't exist → exits 1.
- [ ] `cc interrupt` when project has no git repo → exits 1.
- [ ] `cc worktree abandon` prompts for confirmation unless `--force`.
- [ ] `cc worktree abandon` with `--force` skips confirmation.
- [ ] Merge conflict on resume → exits 1 with clear message; worktree NOT deleted.
- [ ] Branch name collision → retries with incremented timestamp.
- [ ] Multiple concurrent interrupt worktrees for the same project are supported.
- [ ] `cc resume` picks the most recent active interrupt for the project.

### 7.5 State integrity

- [ ] DB records are updated atomically (create → active, resume → merged, abandon → abandoned).
- [ ] Stale DB records (worktree path missing on disk) are handled gracefully — resume/abandon still update status.
- [ ] `cc worktree status` correctly reports whether cwd is inside a registered worktree.

---

## 8. Implementation Notes

### 8.1 CLI implementation

The `cc` CLI is a plain Python script using `urllib.request` (stdlib, no dependencies). New commands follow the same pattern:

```python
def cmd_interrupt(project: str, purpose: str = "", agent: str = "") -> None:
    data = api_post(f"/api/projects/{project}/interrupt", {
        "purpose": purpose,
        "agent_name": agent,
    })
    if "error" in data:
        print(f"Error: {data['error']}")
        sys.exit(1)
    print(f"Interrupted — working in: {data['path']}")
    print(f"Branch: {data['branch']}")
    print("Run 'cc resume {project}' when done.")
```

### 8.2 Server implementation

The heavy lifting (git operations) happens on the server side in `app.py`. A new helper function `_create_interrupt_worktree(local_path, purpose, agent_name)` encapsulates:

1. `git worktree add -b <branch> <path> master`
2. Insert into `worktrees` table
3. Return the worktree record

### 8.3 No new dependencies

All git operations use `subprocess.run` (already used in `app.py`). No GitPython needed — the MVP plan's GitPython mention was not followed in implementation.

### 8.4 Testing strategy (for t_895cdc84 and t_d0de405d)

- Unit tests: Mock `subprocess.run` to test CLI parsing and error handling.
- Integration tests: Create a temp git repo, run full interrupt/resume cycle, verify branch merged and worktree removed.
- Server tests: Use `httpx.AsyncClient` against `create_app` with a temp DB, mock `subprocess.run` for git ops.

---

## 9. Open Questions

1. **Should `cc interrupt` auto-cd into the worktree?** No — the CLI can't change the parent shell's directory. It prints the path; the caller (Hermes agent) cd's manually.

2. **What about the main branch name?** The current codebase hardcodes `master`. Should detect via `git symbolic-ref refs/heads/main` or `git remote show origin | grep 'HEAD branch'`. For MVP, default to `master` with a `--branch` override.

3. **Multiple interrupts for the same project?** Yes, supported. `cc resume` picks the most recent active one.

4. **Should `cc interrupt` fail if you're already in an interrupt worktree?** No — nested interrupts are valid use cases (interrupt the interrupt). Each creates a new independent worktree from master.

---

## 10. Files to Create / Modify

| File | Action | What |
|---|---|---|
| `bin/cc` | Modify | Add `interrupt`, `resume`, `worktree list`, `worktree abandon`, `worktree status` commands |
| `command_center/app.py` | Modify | Add `POST /api/projects/<name>/interrupt`, `POST /api/projects/<name>/resume`, `POST /api/worktrees/<id>/abandon`, `GET /api/worktrees`, `GET /api/worktrees/current` |
| `command_center/worktrees.py` | Modify | Add `get_active_for_project()`, `get_by_branch()`, `update_status()` methods |
| `tests/test_app.py` | Modify | Add tests for new endpoints |
| `tests/test_git_ops.py` | Create | Integration tests for interrupt/resume git operations |
| `docs/interrupt-worktrees.md` | Create | User-facing documentation |
