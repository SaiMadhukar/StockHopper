"""
Writes harvested posts to a per-run JSONL file, and a summary manifest.json
alongside it. Raw storage is JSONL (structured, streamable) — Markdown is
reserved for the Obsidian vault's human-facing synthesis output, not raw data.
"""
import json
from pathlib import Path


def write_post_jsonl(run_file: Path, post: dict) -> None:
    """Append one post as a single JSON line. Safe to call repeatedly during a run."""
    run_file.parent.mkdir(parents=True, exist_ok=True)
    with open(run_file, "a", encoding="utf-8") as f:
        f.write(json.dumps(post, ensure_ascii=False) + "\n")


def write_manifest(manifest_file: Path, manifest: dict) -> None:
    manifest_file.parent.mkdir(parents=True, exist_ok=True)
    manifest_file.write_text(json.dumps(manifest, indent=2), encoding="utf-8")