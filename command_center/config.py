"""Application configuration."""

import pathlib

# Project root is parent of this package
ROOT_DIR = pathlib.Path(__file__).parent.parent.resolve()
DATA_DIR = ROOT_DIR / "data"
DB_PATH = DATA_DIR / "command_center.db"
TEMPLATES_DIR = pathlib.Path(__file__).parent / "templates"
STATIC_DIR = pathlib.Path(__file__).parent / "static"
