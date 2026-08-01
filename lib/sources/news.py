"""lib/sources/news.py - consumes the cloud box's Crawl4AI bundle from Drive."""
from __future__ import annotations
import hashlib, json
from pathlib import Path
from datetime import datetime

source_kind = "web"; reliability = 0.70

def load_bundle(bundle_dir: Path) -> list[dict]:
    """Read the nightly markdown bundle + its manifest produced on the cloud box."""
    manifest = bundle_dir / "manifest.jsonl"
    if not manifest.exists():
        raise FileNotFoundError(f"no bundle manifest at {manifest}")
    return [json.loads(l) for l in manifest.read_text().splitlines() if l.strip()]

def content_hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()

def dedupe(records: list[dict], seen: set[str]) -> list[dict]:
    """Skip anything already indexed. Cheapest possible optimization."""
    return [r for r in records if r["content_sha256"] not in seen]
