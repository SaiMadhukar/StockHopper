#!/usr/bin/env python3
"""bin/hermes_run.py - pipeline entrypoint (stages S0-S7).

  --daily        S1-S2 only. Ingest + normalize. NO re-scoring, NO predictions.
  --cycle        Full S1-S7 over the active universe. The bi-weekly heartbeat.
  --ticker T     Single-ticker full pass (manual/debug).
  --portfolio    Weekly read-only portfolio review.
  --dry-run      Run everything, write nothing, commit nothing.
"""
from __future__ import annotations
import argparse, json, os, subprocess, sys
from datetime import date, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lib import calc, compact                       # noqa: E402

ROOT = Path(os.environ.get("HERMES_ROOT", Path.home() / "hermes"))
MEM = ROOT / "memory"


def log(stage: str, **kw):
    rec = {"ts": datetime.utcnow().isoformat() + "Z", "stage": stage, **kw}
    p = ROOT / "logs" / "runs" / f"{date.today()}.jsonl"
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a") as f:
        f.write(json.dumps(rec) + "\n")
    print(f"[{stage}] " + " ".join(f"{k}={v}" for k, v in kw.items()))


def preflight():
    compact.preflight(MEM)                                   # T0 token budget (R5)
    r = subprocess.run([sys.executable, str(ROOT / "lib" / "chain.py"),
                        "verify", "--root", str(MEM)], capture_output=True, text=True)
    if r.returncode != 0:
        raise SystemExit(f"CHAIN VERIFY FAILED - aborting everything.\n{r.stdout}{r.stderr}")
    log("preflight", t0_ok=True, chain_ok=True)


def active_universe() -> list[str]:
    import csv
    p = MEM / "universe.csv"
    if not p.exists():
        return []
    with p.open() as f:
        return [r["ticker"] for r in csv.DictReader(f)
                if r["status"] in ("active", "watch", "held")]


def stage_ingest(tickers): log("S1_ingest", n=len(tickers))       # TODO wire adapters
def stage_normalize(tickers): log("S2_normalize", n=len(tickers)) # TODO quarters.csv
def stage_score(t): log("S3_score", ticker=t)                     # TODO skills/score
def stage_redteam(t): log("S4_redteam", ticker=t)                 # TODO skills/redteam
def stage_value(t): log("S5_value", ticker=t)                     # TODO skills/forecast
def stage_decide(t): log("S6_decide", ticker=t)                   # TODO chain.append
def stage_dispatch(): log("S7_dispatch")                          # TODO index+telegram


def git_commit(msg: str, dry: bool):
    if dry:
        log("git", skipped="dry-run"); return
    subprocess.run(["git", "-C", str(MEM), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(MEM), "commit", "-m", msg], check=False)


def main():
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--daily", action="store_true")
    g.add_argument("--cycle", action="store_true")
    g.add_argument("--portfolio", action="store_true")
    g.add_argument("--ticker")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--if-cycle-week", action="store_true",
                    help="no-op unless this ISO week is even (bi-weekly guard)")
    a = ap.parse_args()

    if a.if_cycle_week and date.today().isocalendar().week % 2 != 0:
        log("skip", reason="not a cycle week"); return

    preflight()
    tickers = [a.ticker] if a.ticker else active_universe()

    if a.daily:
        stage_ingest(tickers); stage_normalize(tickers)
        git_commit(f"hermes(daily): ingest {len(tickers)} tickers {date.today()}", a.dry_run)
        return

    if a.portfolio:
        log("portfolio_review", note="calc.portfolio_flags then model prose")
        git_commit(f"hermes(portfolio): review {date.today()}", a.dry_run)
        return

    stage_ingest(tickers); stage_normalize(tickers)
    for t in tickers:
        stage_score(t); stage_redteam(t); stage_value(t); stage_decide(t)
    stage_dispatch()
    git_commit(f"hermes(cycle): {len(tickers)} tickers {date.today()}", a.dry_run)


if __name__ == "__main__":
    main()
