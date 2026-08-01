"""lib/chain.py - hash-chained append-only ledger (design rule R2).

Protects the prediction record against you, three months from now,
wanting to look smarter than you were.

CLI:  python lib/chain.py verify --root memory
"""
from __future__ import annotations
import argparse, hashlib, json, sys
from pathlib import Path

GENESIS_PREFIX = "GENESIS"

def canonical(record: dict) -> str:
    r = {k: v for k, v in record.items() if k != "record_hash"}
    return json.dumps(r, sort_keys=True, separators=(",", ":"))

def compute_hash(prev_hash: str, record: dict) -> str:
    return hashlib.sha256((prev_hash + canonical(record)).encode()).hexdigest()

def head(anchor: Path) -> str:
    return anchor.read_text().strip().split()[-1]

def append(ledger: Path, record: dict, anchor: Path) -> dict:
    prev = head(anchor)
    record["prev_hash"] = prev
    record["record_hash"] = compute_hash(prev, record)
    ledger.parent.mkdir(parents=True, exist_ok=True)
    with ledger.open("a") as f:
        f.write(json.dumps(record, separators=(",", ":")) + "\n")
    anchor.write_text(f"HEAD {record['record_hash']}\n")
    return record

def verify(ledgers: list[Path], genesis: str) -> tuple[bool, str]:
    prev = genesis
    for p in sorted(ledgers):
        for i, line in enumerate(p.read_text().splitlines(), 1):
            if not line.strip():
                continue
            rec = json.loads(line)
            if rec.get("prev_hash") != prev:
                return False, f"CHAIN BREAK {p}:{i} prev_hash mismatch"
            if rec.get("record_hash") != compute_hash(prev, rec):
                return False, f"TAMPERED RECORD {p}:{i}"
            prev = rec["record_hash"]
    return True, prev

def _main():
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=["verify"])
    ap.add_argument("--root", default="memory")
    a = ap.parse_args()
    root = Path(a.root)
    anchor = root / "predictions" / "CHAIN.sha256"
    genesis_line = anchor.read_text().strip().splitlines()[0]
    genesis = genesis_line.split()[-1] if genesis_line.startswith(GENESIS_PREFIX) else genesis_line
    ledgers = sorted(root.glob("predictions/*/W*.jsonl"))
    ok, info = verify(ledgers, genesis)
    print(("OK   chain verified, head=" if ok else "FAIL ") + info)
    sys.exit(0 if ok else 1)

if __name__ == "__main__":
    _main()
