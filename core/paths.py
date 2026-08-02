"""
Central location for all Hermes data paths.

Code lives in ~/hermes (git repo, stays small).
Data lives in ~/HermesData (not git, grows over time, prunable).
Nothing else in this codebase should hardcode a path under ~/HermesData —
import from here instead.
"""
from pathlib import Path

HERMES_DATA = Path.home() / "HermesData"

RAW_REDDIT_DIR = HERMES_DATA / "raw" / "reddit"
STATE_DB_PATH = HERMES_DATA / "state" / "state.sqlite"
LOG_DIR = HERMES_DATA / "logs"
LOG_PATH = LOG_DIR / "reddit_harvest.log"


def ensure_dirs() -> None:
    """Create all data directories if they don't exist yet. Safe to call every run."""
    RAW_REDDIT_DIR.mkdir(parents=True, exist_ok=True)
    STATE_DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    LOG_DIR.mkdir(parents=True, exist_ok=True)