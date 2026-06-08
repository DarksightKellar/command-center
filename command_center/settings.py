"""Application configuration using pydantic-settings."""

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Command Center configuration.

    All values can be overridden via environment variables with the CC_ prefix.
    e.g., CC_HOST=0.0.0.0, CC_PORT=8080
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_prefix="CC_",
        extra="ignore",
    )

    # Server
    host: str = "127.0.0.1"
    port: int = 8765

    # Database
    data_dir: Path = Path(__file__).parent.parent / "data"
    db_name: str = "command_center.db"

    # Git
    sync_interval_seconds: int = 300
    default_base_branch: str = "master"

    # Kanban (external tool)
    kanban_home: Path = Path.home() / ".hermes" / "kanban"

    # Rate limiting
    rate_limit_window_seconds: int = 60
    rate_limit_requests_per_window: int = 100

    # Logging
    log_level: str = "INFO"

    # Self
    self_repo_url: str = "https://github.com/DarksightKellar/command-center"

    @property
    def db_path(self) -> Path:
        return self.data_dir / self.db_name

    @property
    def templates_dir(self) -> Path:
        return Path(__file__).parent / "templates"

    @property
    def static_dir(self) -> Path:
        return Path(__file__).parent / "static"


# Global settings instance
settings = Settings()
