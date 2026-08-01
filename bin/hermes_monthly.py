#!/usr/bin/env python3
"""bin/hermes_monthly.py - apply approved weights, promote playbooks, compact.

Weight changes REQUIRE --approve. Without it this prints the diff and exits 0.
"""
from __future__ import annotations
import argparse, csv, json, os, subprocess, sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lib import calc, cfg                              # noqa: E402

try:
    import yaml
except ImportError:
    raise SystemExit("pyyaml not installed: pip install pyyaml")

ROOT = Path(os.environ.get("HERMES_ROOT", Path.home() / "hermes"))
MEM = ROOT / "memory"


def proposals() -> list[dict]:
    p = MEM / "learning" / "factor_attribution.csv"
    if not p.exists():
        return []
    with p.open() as f:
        rows = list(csv.DictReader(f))
    return [r for r in rows if r.get("status") == "proposed"]


def apply_weights(props: list[dict], lc: dict, approve: bool) -> dict:
    wp = MEM / "weights.yaml"
    if not wp.exists():
        raise SystemExit(f"weights.yaml not found at {wp}")
    w = yaml.safe_load(wp.read_text())
    fw = w.get("factor_weights", {})
    changes, skipped = {}, []

    for p in props:
        fid = p.get("factor_id")
        if fid not in fw:
            skipped.append({"factor": fid, "why": "not in weights.yaml"}); continue
        try:
            n = int(p["n_resolved"]); implied = float(p["implied_weight"])
        except (KeyError, ValueError) as e:
            skipped.append({"factor": fid, "why": f"bad row: {e}"}); continue
        if n < lc["min_resolved_for_attribution"]:
            skipped.append({"factor": fid,
                            "why": f"n={n} < {lc['min_resolved_for_attribution']}"})
            continue
        old = float(fw[fid])
        new = calc.damped_weight(old, implied, lc["weight_damping"],
                                 lc["weight_max_delta_per_cycle"])
        if abs(new - old) > 1e-6:
            changes[fid] = {"old": old, "new": new,
                            "delta_pct": round((new / old - 1) * 100, 1),
                            "rho": p.get("spearman_rho"), "n": n}
            if approve:
                fw[fid] = new

    if approve and changes:
        w["factor_weights"] = fw
        w["last_updated"] = date.today().isoformat()
        w.setdefault("change_log", []).append({
            "date": date.today().isoformat(),
            "change": f"applied {len(changes)} damped weight updates",
            "n_resolved": max((c["n"] for c in changes.values()), default=0)})
        wp.write_text(yaml.safe_dump(w, sort_keys=False))
    return {"changes": changes, "skipped": skipped}


def main() -> int:
    ap = argparse.ArgumentParser(
        prog="hermes learn",
        epilog="Default is a dry run. Pass --approve to actually write weights.yaml.")
    ap.add_argument("--approve", action="store_true",
                    help="write weights.yaml and run compaction")
    a = ap.parse_args()

    lc = cfg.section("learning")                    # never KeyErrors now
    props = proposals()
    res = apply_weights(props, lc, a.approve)

    print(json.dumps({
        "config_source": cfg.source(),
        "mode": "APPLIED" if a.approve else "DRY-RUN (re-run with --approve to write)",
        "proposals_found": len(props),
        **res}, indent=2))

    if not props:
        print("\nNothing to apply yet. factor_attribution.csv has no rows with "
              "status=proposed.\nThat is expected until `hermes calibrate` has "
              f"resolved >= {lc['min_resolved_for_attribution']} predictions.")

    if a.approve:
        subprocess.run([sys.executable, str(ROOT / "lib" / "compact.py"),
                        "run", "--root", str(MEM)], check=False)
        subprocess.run(["git", "-C", str(MEM), "add", "-A"], check=False)
        subprocess.run(["git", "-C", str(MEM), "commit", "-q", "-m",
                        f"hermes(learn): {date.today():%Y-%m} weights+compaction"],
                       check=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())
