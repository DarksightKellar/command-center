"""Application configuration.

This module re-exports paths from settings for backward compatibility.
New code should import from command_center.settings directly.
"""

from command_center.settings import settings

# Re-export for backward compatibility
ROOT_DIR = settings.data_dir.parent
DATA_DIR = settings.data_dir
DB_PATH = settings.db_path
TEMPLATES_DIR = settings.templates_dir
STATIC_DIR = settings.static_dir
