"""
contracts.py — the data contracts for Stage 2.

This is the file to read if you're asking "what goes in, what comes out."
Every trigger (manual CLI, nightly scheduler, or the Hermes agent later)
speaks these shapes and nothing else. Stage 3's Chroma ingestion reads
PostRecord.to_dict() lines and nothing else. Neither side needs to know
how the other is implemented.

    Caller (Hermes / CLI / scheduler)
            |
            v
      HarvestRequest   <-- INPUT CONTRACT
            |
            v
      run_harvest()    (reddit_harvest.py)
            |
            v
      HarvestResult     <-- OUTPUT CONTRACT (returned to caller, written as manifest.json)
      PostRecord* -----> written as JSONL, one per line  <-- OUTPUT CONTRACT (read by Stage 3)
"""
from dataclasses import dataclass, field, asdict
from typing import Optional

SCHEMA_VERSION = 1

VALID_MODES = ("manual", "nightly", "agent")
VALID_STATUSES = ("running", "success", "success_with_errors", "failed")


class ContractError(ValueError):
    """Raised when a caller sends an invalid HarvestRequest. Never a network error."""


@dataclass
class HarvestRequest:
    """
    INPUT CONTRACT.

    This is the only thing a caller needs to construct to trigger a harvest —
    whether that caller is the manual CLI today, a nightly scheduler later,
    or the Hermes agent later still. Nothing about the harvest logic is
    configurable except through this object.

    group      -- name of a subreddit group defined in config/reddit_groups.yaml
    max_posts  -- how many posts to enrich this run
    window_min -- time budget in minutes; the run stops cleanly, never mid-write, if exceeded
    mode       -- "manual" | "nightly" | "agent" — carried through to every
                  output record so downstream consumers can filter by trigger source
    """
    group: str = "test"
    max_posts: int = 5
    window_min: int = 6
    mode: str = "manual"

    def validate(self) -> "HarvestRequest":
        if self.mode not in VALID_MODES:
            raise ContractError(f"mode must be one of {VALID_MODES}, got {self.mode!r}")
        if not isinstance(self.max_posts, int) or self.max_posts <= 0:
            raise ContractError(f"max_posts must be a positive int, got {self.max_posts!r}")
        if not isinstance(self.window_min, int) or self.window_min <= 0:
            raise ContractError(f"window_min must be a positive int, got {self.window_min!r}")
        if not self.group or not isinstance(self.group, str):
            raise ContractError(f"group must be a non-empty string, got {self.group!r}")
        return self

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "HarvestRequest":
        return cls(**{k: d[k] for k in ("group", "max_posts", "window_min", "mode") if k in d})


@dataclass
class TopComment:
    text: str
    rank: int

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class PostRecord:
    """
    OUTPUT CONTRACT — one line of JSONL. This is the ONLY shape Stage 3's
    Chroma ingestion should ever need to understand. If this shape changes,
    bump SCHEMA_VERSION and Stage 3 must check it before assuming field names.
    """
    schema_version: int
    source: str                 # always "reddit_rss" for this harvester
    post_id: str
    subreddit: str
    title: str
    selftext: str                # capped at 2000 chars
    url: str
    permalink: str
    created_utc: int
    retrieved_at: int
    tickers: list[str]           # watchlist-gated; empty list is valid, never empty-string entries
    comment_count: int
    top_comments: list[dict]     # list of {"text": str, "rank": int}, up to 5
    harvest_run_id: str
    harvest_group: str
    harvest_mode: str

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class HarvestResult:
    """
    OUTPUT CONTRACT — returned by run_harvest() and written verbatim as
    manifest.json. This is what a caller (including the Hermes orchestrator)
    reads to know whether the run worked, without opening the JSONL.
    """
    harvest_run_id: str
    mode: str
    group: str
    started_at: str
    ended_at: Optional[str] = None
    window_min_budget: int = 0
    max_posts_target: int = 0
    posts_discovered: int = 0
    posts_enriched: int = 0
    posts_skipped_seen: int = 0
    posts_skipped_no_ticker: int = 0
    requests_made: int = 0
    retries_made: int = 0
    status: str = "running"       # running | success | success_with_errors | failed
    errors: list[str] = field(default_factory=list)
    output_file: Optional[str] = None
    schema_version: int = SCHEMA_VERSION

    def mark_failed(self, error: str) -> "HarvestResult":
        self.errors.append(error)
        self.status = "failed"
        return self

    def finalize_status(self) -> "HarvestResult":
        if self.status == "running":
            self.status = "success_with_errors" if self.errors else "success"
        return self

    def to_dict(self) -> dict:
        return asdict(self)