"""lib/sources/chroma.py - three collections, never one. Filings must not return Reddit noise."""
from __future__ import annotations
from pathlib import Path
import chromadb

source_kind = "vector"
COLLECTIONS = {"filings": None, "news": 180, "social": 90}   # name -> retention days

def client(path: Path):
    return chromadb.PersistentClient(path=str(path))

def ensure(c):
    return {n: c.get_or_create_collection(name=n) for n in COLLECTIONS}

def query(c, collection: str, text: str, ticker: str, k: int = 6):
    return c.get_collection(collection).query(
        query_texts=[text], n_results=k, where={"ticker": ticker})

def purge_expired(c, today):
    """Retention enforcement, called by compact.py."""
    removed = {}
    for name, days in COLLECTIONS.items():
        if days is None:
            continue
        cutoff = (today.toordinal() - days)
        col = c.get_collection(name)
        got = col.get(where={"_ordinal": {"$lt": cutoff}})
        if got["ids"]:
            col.delete(ids=got["ids"]); removed[name] = len(got["ids"])
    return removed
