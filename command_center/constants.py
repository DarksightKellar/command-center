"""Constants and enums for the Command Center."""


class BranchPrefix:
    """Git branch prefixes used by the command center."""

    MESSAGE = "cc/msg-"
    INTERRUPT = "cc/interrupt-"


class WorktreeStatus:
    """Worktree status values."""

    ACTIVE = "active"
    MERGED = "merged"
    ABANDONED = "abandoned"


class SenderType:
    """Message sender types."""

    USER = "user"
    AGENT = "agent"


class KanbanStatus:
    """Kanban task status values."""

    TODO = "todo"
    READY = "ready"
    RUNNING = "running"
    DONE = "done"
    ARCHIVED = "archived"


class ProjectStatus:
    """Project status values."""

    ACTIVE = "active"
    ARCHIVED = "archived"
    BLOCKED = "blocked"


class SyncOutcome:
    """Auto-pull outcome tags."""

    AUTO_PULL = "AUTO_PULL"
    AUTO_PULL_CONFLICT = "AUTO_PULL_CONFLICT"
    AUTO_PULL_ERR = "AUTO_PULL_ERR"
    SYNC_ERR = "SYNC_ERR"
    SYNC_MSG = "SYNC_MSG"
