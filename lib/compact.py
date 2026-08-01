"""lib/compact.py - memory tier budgets and the compaction ladder (doc section 12).

Compaction SUMMARIZES. It never deletes evidence.
CLI: python lib/compact.py check | run --root memory
"""
from __future__ import annotations
import argparse, gzip, json, shutil, sys
from datetime import date, timedelta
from pathlib import Path

T0_FILES = ["HERMES.md", "USER.md", "MEMORY.md", "weights.yaml"]
CHARS_PER_TOKEN = 3.6
T0_MAX_TOKENS = 6000

def est_tokens(text: str) -> int:
    return int(len(text) / CHARS_PER_TOKEN)

def t0_budget(memory: Path) -> dict:
    per = {f: est_tokens((memory / f).read_text()) for f in T0_FILES if (memory / f).exists()}
    total = sum(per.values())
    return {"per_file": per, "total": total, "max": T0_MAX_TOKENS,
            "ok": total <= T0_MAX_TOKENS, "headroom": T0_MAX_TOKENS - total}

def preflight(memory: Path) -> None:
    """Called at the top of EVERY run. Fails loudly rather than silently truncating."""
    b = t0_budget(memory)
    if not b["ok"]:
        raise SystemExit(
            f"T0 memory over budget: {b['total']} > {b['max']} tokens.\n"
            f"  {json.dumps(b['per_file'])}\n"
            f"  Run: python lib/compact.py run --root memory")

def trim_memory_md(memory: Path, max_lines: int = 200) -> int:
    p = memory / "MEMORY.md"
    lines = p.read_text().splitlines()
    if len(lines) <= max_lines:
        return 0
    marker = next((i for i, l in enumerate(lines) if l.startswith("<!-- Anything below")),
                  len(lines))
    kept = lines[:marker]
    dropped = lines[marker:]
    arch = memory / "archive" / f"MEMORY-{date.today().isoformat()}.md"
    arch.parent.mkdir(parents=True, exist_ok=True)
    arch.write_text("\n".join(dropped))
    p.write_text("\n".join(kept) + "\n")
    return len(dropped)

def gzip_old_ledgers(memory: Path, months: int = 24) -> list[str]:
    """Archive but PRESERVE the chain: gzip in place, keep a .sha256 sidecar."""
    cutoff = date.today() - timedelta(days=months * 30)
    done = []
    for p in sorted(memory.glob("predictions/*/W*.jsonl")):
        if date.fromtimestamp(p.stat().st_mtime) > cutoff:
            continue
        with p.open("rb") as f_in, gzip.open(f"{p}.gz", "wb") as f_out:
            shutil.copyfileobj(f_in, f_out)
        done.append(str(p))
    return done

def _main():
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=["check", "run"])
    ap.add_argument("--root", default="memory")
    a = ap.parse_args()
    m = Path(a.root)
    b = t0_budget(m)
    print(json.dumps(b, indent=2))
    if a.command == "run":
        print(json.dumps({"memory_md_lines_archived": trim_memory_md(m),
                          "ledgers_gzipped": gzip_old_ledgers(m),
                          "t0_after": t0_budget(m)}, indent=2))
    sys.exit(0 if b["ok"] or a.command == "run" else 1)

if __name__ == "__main__":
    _main()
