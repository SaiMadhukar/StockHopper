"""
Loads user-editable config: which subreddits belong to which named group,
and the ticker watchlist. Edit the YAML files in ../config/ to change
behavior — never hardcode subreddit names in Python.
"""
from pathlib import Path
import yaml

CONFIG_DIR = Path(__file__).resolve().parent.parent / "config"
GROUPS_FILE = CONFIG_DIR / "reddit_groups.yaml"
WATCHLIST_FILE = CONFIG_DIR / "watchlist.yaml"


def load_subs(group: str) -> list[str]:
    """Return the list of subreddit names for a named group, e.g. 'test' or 'core'."""
    if not GROUPS_FILE.exists():
        raise FileNotFoundError(f"Missing config file: {GROUPS_FILE}")
    data = yaml.safe_load(GROUPS_FILE.read_text()) or {}
    groups = data.get("groups", {})
    if group not in groups:
        raise ValueError(f"Unknown group '{group}'. Available groups: {list(groups)}")
    subs = groups[group].get("subs", [])
    if not subs:
        raise ValueError(f"Group '{group}' has no subs defined in {GROUPS_FILE}")
    return subs


def load_groups_yaml() -> dict:
    """Return the full groups dict from reddit_groups.yaml."""
    if not GROUPS_FILE.exists():
        raise FileNotFoundError(f"Missing config file: {GROUPS_FILE}")
    data = yaml.safe_load(GROUPS_FILE.read_text()) or {}
    return data.get("groups", {})


def load_watchlist() -> list[str]:
    """Return the flat ticker watchlist used to gate ticker extraction."""
    if not WATCHLIST_FILE.exists():
        raise FileNotFoundError(f"Missing config file: {WATCHLIST_FILE}")
    data = yaml.safe_load(WATCHLIST_FILE.read_text()) or {}
    return data.get("watchlist", [])