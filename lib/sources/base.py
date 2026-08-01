"""lib/sources/base.py - the adapter contract. One file per source."""
from __future__ import annotations
from datetime import datetime
from typing import Iterable, Protocol

class Source(Protocol):
    source_kind: str      # filing | price | social | broker | web | vector
    reliability: float    # 0-1 prior, breaks conflicts (doc section 10.3)

    def fetch(self, ticker: str, since: datetime) -> Iterable[dict]:
        """Yield raw records. MUST NOT interpret or summarize."""

    def to_facts(self, raw: dict) -> Iterable[dict]:
        """Yield records conforming to schemas/fact.schema.json.
        Every fact MUST carry source_id, source_url, as_of, confidence."""

RELIABILITY = {
    "edgar": 1.00, "prices": 0.98, "robinhood": 0.95,
    "news": 0.70, "reddit": 0.30,
}

def resolve_conflict(a: dict, b: dict) -> tuple[dict, bool]:
    """Returns (winner, needs_escalation). Rules from doc section 10.3."""
    ra, rb = a.get("reliability", 0.5), b.get("reliability", 0.5)
    if abs(ra - rb) < 0.15:
        return (a if a["as_of"] >= b["as_of"] else b), True   # CONFLICT: surface both
    return (a if ra > rb else b), False
