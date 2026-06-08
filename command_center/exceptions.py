"""Custom exceptions for the Command Center."""


class CommandCenterError(Exception):
    """Base exception for all command-center errors."""


class GitError(CommandCenterError):
    """Base exception for git operation errors."""

    def __init__(self, message: str, *, command: str | None = None, stdout: str | None = None, stderr: str | None = None, returncode: int | None = None) -> None:
        super().__init__(message)
        self.command = command
        self.stdout = stdout
        self.stderr = stderr
        self.returncode = returncode


class GitNotFoundError(GitError):
    """Raised when a git repository is not found."""


class GitDirtyError(GitError):
    """Raised when a clean working tree is required but uncommitted changes exist."""


class GitMergeConflictError(GitError):
    """Raised when a merge produces conflicts."""


class GitNoUpstreamError(GitError):
    """Raised when a branch has no upstream tracking branch configured."""


class GitCommandError(GitError):
    """Raised when a git command fails for an unexpected reason."""


class GitTimeoutError(GitError):
    """Raised when a git command times out."""


class NotFoundError(CommandCenterError):
    """Raised when a requested resource is not found."""


class ValidationError(CommandCenterError):
    """Raised when input validation fails."""
