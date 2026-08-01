#!/usr/bin/env python3
"""bin/hermes_biweekly.py - resolve matured predictions, regenerate calibration.

Emits weight-change PROPOSALS only. Applying them is the monthly job's role.
"""
from __future__ import annotations
import json, os, subprocess, sys
from datetime import date, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lib import calc, chain                              # noqa: E402

ROOT = Path(os.environ.get("HERMES_ROOT", Path.home() / "hermes"))
MEM = ROOT / "memory"


def load_open_predictions() -> list[dict]:
    out = []
    for p in sorted(MEM.glob("predictions/*/W*.jsonl")):
        for line in p.read_text().splitlines():
            if line.strip():
                r = json.loads(line)
                if r.get("status") == "open":
                    out.append(r)
    return out


def resolve(pred: dict, realized_price: float, bench_ret: float,
            mfe: float, mae: float, seq: int) -> dict:
    ref = pred["reference_price"]
    ret = (realized_price - ref) / ref
    hit = calc.classify_outcome(realized_price, pred["scenarios"])
    return {
        "schema_version": "1.0.0",
        "resolution_id": f"R-{pred['prediction_id'][2:]}",
        "prediction_id": pred["prediction_id"],
        "resolved_at": datetime.utcnow().isoformat() + "Z",
        "resolution_type": "horizon_reached",
        "reference_price": ref, "realized_price": realized_price,
        "realized_return_pct": round(ret * 100, 2),
        "benchmark": pred.get("benchmark", "SPY"),
        "benchmark_return_pct": round(bench_ret * 100, 2),
        "alpha_pct": round((ret - bench_ret) * 100, 2),
        "max_favorable_excursion_pct": round(mfe * 100, 2),
        "max_adverse_excursion_pct": round(mae * 100, 2),
        "scenario_hit": hit,
        "brier_component": calc.brier_component(pred["scenarios"], hit),
        "direction_correct": (ret > 0) == (pred["verdict"] == "BUY_CANDIDATE"),
        "band_correct": hit in ("bear", "base", "bull"),
        "invalidation_fired": [], "factor_snapshot": {}, "lesson_ids": [],
    }


def calibration_report(resolutions: list[dict]) -> str:
    n = len(resolutions)
    hits = sum(1 for r in resolutions if r["direction_correct"])
    lo, hi = calc.wilson_ci(hits, n) if n else (0, 0)
    brier = sum(r["brier_component"] for r in resolutions) / n if n else 0
    return (f"---\ngenerated: {datetime.utcnow().isoformat()}Z\n"
            f"n_resolved_total: {n}\n---\n\n# CALIBRATION REPORT\n\n"
            f"- Directional hit rate: {hits/n*100:.1f}% ({hits}/{n}) "
            f"- 95% CI [{lo*100:.1f}%, {hi*100:.1f}%]\n"
            f"- Mean Brier: {brier:.3f} (0.25 = coin flip)\n"
            if n else "# CALIBRATION REPORT\n\nNo resolutions yet.\n")


def main():
    ok, info = chain.verify(sorted(MEM.glob("predictions/*/W*.jsonl")),
                            (MEM / "predictions" / "CHAIN.sha256").read_text().split()[-1])
    if not ok:
        raise SystemExit(f"ABORT - {info}")
    print("chain verified")
    print(f"open predictions: {len(load_open_predictions())}")
    # TODO(day-10): fetch realized prices via lib.sources.prices, append resolutions,
    #               compute per-factor spearman -> factor_attribution.csv,
    #               emit weight proposals (NEVER apply here).
    (MEM / "learning" / "calibration.md").write_text(calibration_report([]))
    subprocess.run(["git", "-C", str(MEM), "add", "-A"], check=False)
    subprocess.run(["git", "-C", str(MEM), "commit", "-m",
                    f"hermes(calibrate): cycle {date.today()}"], check=False)


if __name__ == "__main__":
    main()
