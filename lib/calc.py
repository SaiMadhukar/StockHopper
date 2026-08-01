"""
lib/calc.py — THE DETERMINISTIC LAYER (design rule R3).

Every number in the system originates here. The LLM never computes.
If a number appears in model output and not in a CALCULATED_FACTS block
produced by this module, validate.py rejects the run.

Pure functions, no network, no model. Fully unit-testable.

CLI:
    python lib/calc.py facts       --ticker NVDA
    python lib/calc.py composite   --ticker NVDA
    python lib/calc.py valuation   --ticker NVDA
    python lib/calc.py timing      --ticker NVDA
    python lib/calc.py portfolio-flags
    python lib/calc.py playbooks   --ticker NVDA
"""
from __future__ import annotations

import argparse
import json
import math
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Iterable

# ----------------------------------------------------------------------------
# Factor -> pillar map. IDs ARE PERMANENT. Never renumber (see §17 of the doc).
# ----------------------------------------------------------------------------
FACTOR_PILLAR: dict[str, str] = {
    "F01_idea_tam": "business_quality",
    "F02_moat": "business_quality",
    "F03_product_execution": "business_quality",
    "F04_ip_patents": "business_quality",
    "F05_competitive_position": "business_quality",
    "F06_ceo": "people",
    "F07_cto_technical": "people",
    "F08_bench_keyman": "people",
    "F09_insider_alignment": "people",
    "F10_growth_quality": "financial_engine",
    "F11_margin_trajectory": "financial_engine",
    "F12_fcf_quality": "financial_engine",
    "F13_balance_sheet": "financial_engine",
    "F14_capex_roic": "financial_engine",
    "F15_cash_burn_runway": "discipline",
    "F16_dilution": "discipline",
    "F17_guidance_reliability": "discipline",
    "F18_capital_allocation": "discipline",
    "F19_surprise_streak": "expectations",
    "F20_estimate_revisions": "expectations",
    "F21_valuation_vs_band": "expectations",
    "F22_smart_money": "flow_sentiment",
    "F23_short_dynamics": "flow_sentiment",
    "F24_options_iv": "flow_sentiment",
    "F25_relative_strength": "flow_sentiment",
}
PILLARS = sorted(set(FACTOR_PILLAR.values()))
N_FACTORS = len(FACTOR_PILLAR)          # 25


class CalcError(Exception):
    """Raised on any condition where guessing would be worse than failing."""


# ============================================================================
# 1. COMPOSITE SCORING
# ============================================================================
def pillar_score(factors: dict, pillar: str, weights: dict) -> float | None:
    """Confidence-weighted mean of a pillar's scored factors.

    A factor with score 9 / confidence 0.4 contributes far less than
    score 7 / confidence 0.95. Null-scored factors are excluded entirely
    rather than being imputed to 5 -- imputing is how a data gap becomes
    a fake opinion.
    """
    num = den = 0.0
    for fid, f in factors.items():
        if FACTOR_PILLAR.get(fid) != pillar:
            continue
        score = f.get("score")
        if score is None:
            continue
        w = float(weights.get(fid, 1.0)) * float(f.get("confidence", 0.0))
        if w <= 0:
            continue
        num += float(score) * w
        den += w
    return round(num / den, 4) if den > 0 else None


def composite(
    factors: dict,
    factor_weights: dict,
    pillar_weights: dict,
    timing_adjustment: float = 0.0,
    completeness_penalty_rate: float = 0.5,
) -> dict:
    """Full composite computation. Returns the `computed` block verbatim."""
    if len(factors) != N_FACTORS:
        raise CalcError(f"expected {N_FACTORS} factors, got {len(factors)}")

    scored = sum(1 for f in factors.values() if f.get("score") is not None)
    completeness = scored / N_FACTORS

    ps = {p: pillar_score(factors, p, factor_weights) for p in PILLARS}

    # Renormalize pillar weights over pillars that actually have a score,
    # so a wholly-unscored pillar does not silently drag the composite to 0.
    live = {p: float(pillar_weights[p]) for p in PILLARS if ps[p] is not None}
    if not live:
        raise CalcError("no pillar has any scored factor")
    wsum = sum(live.values())
    raw = sum(ps[p] * (w / wsum) for p, w in live.items()) * 10.0

    penalty = raw * (1.0 - completeness) * completeness_penalty_rate
    ta = max(-0.05, min(0.05, float(timing_adjustment)))   # hard cap, see §6.3
    final = (raw - penalty) * (1.0 + ta)

    return {
        "pillar_scores": ps,
        "factors_scored": scored,
        "data_completeness": round(completeness, 4),
        "composite_raw": round(raw, 2),
        "completeness_penalty": round(penalty, 2),
        "timing_adjustment": round(ta, 4),
        "composite_final": round(max(0.0, min(100.0, final)), 2),
    }


# ============================================================================
# 2. VALUATION / ASYMMETRY  (capability #5)
# ============================================================================
@dataclass
class Asymmetry:
    upside_pct: float
    downside_pct: float
    base_pct: float
    reward_risk: float
    expected_return_pct: float
    expected_return_shrunk_pct: float
    kelly_fraction_uncapped: float
    suggested_position_pct: float
    passes_rr_gate: bool
    gate_failure_reason: str | None


def asymmetry(
    scenarios: dict,
    reference_price: float,
    rr_gate: float = 2.0,
    shrinkage: float = 1.0,
    max_position_pct: float = 12.0,
    sector_room_pct: float = 100.0,
    bear_min_drawdown: float = -0.10,
) -> Asymmetry:
    """Upside/downside in percent, reward:risk, EV, quarter-Kelly sizing.

    Every gate that can fail, fails loudly here rather than downstream.
    """
    if reference_price <= 0:
        raise CalcError("reference_price must be > 0")
    for k in ("bear", "base", "bull"):
        if k not in scenarios:
            raise CalcError(f"missing scenario: {k}")

    p = {k: float(scenarios[k]["price"]) for k in ("bear", "base", "bull")}
    q = {k: float(scenarios[k]["prob"]) for k in ("bear", "base", "bull")}

    if abs(sum(q.values()) - 1.0) > 1e-6:
        raise CalcError(f"probabilities sum to {sum(q.values()):.6f}, must be 1.0")
    if not (p["bear"] < p["base"] < p["bull"]):
        raise CalcError(f"scenario prices not ordered bear<base<bull: {p}")

    r = {k: (p[k] - reference_price) / reference_price for k in p}

    if r["bear"] > bear_min_drawdown:
        raise CalcError(
            f"bear case is only {r['bear']*100:.1f}% -- not a bear case. "
            f"Required <= {bear_min_drawdown*100:.0f}%."
        )

    up, down, base = r["bull"], r["bear"], r["base"]
    rr = up / abs(down) if down != 0 else float("inf")
    ev = sum(q[k] * r[k] for k in r)

    # Shrinkage pulls EV toward zero using the learned overconfidence factor.
    ev_shrunk = ev * shrinkage

    # Kelly on the binary simplification: win = bull return, loss = |bear return|
    p_win = q["bull"] + q["base"] if base > 0 else q["bull"]
    b = up / abs(down) if down != 0 else 1.0
    kelly = (p_win * b - (1 - p_win)) / b if b > 0 else 0.0
    kelly = max(0.0, kelly)

    suggested = min(kelly / 4.0 * 100.0, max_position_pct, sector_room_pct)
    suggested = max(0.0, round(suggested, 2))

    passes = rr >= rr_gate and ev > 0
    reason = None
    if rr < rr_gate:
        reason = f"reward_risk {rr:.2f} < required {rr_gate:.2f}"
    elif ev <= 0:
        reason = f"expected_return {ev*100:.2f}% <= 0"

    return Asymmetry(
        upside_pct=round(up * 100, 2),
        downside_pct=round(down * 100, 2),
        base_pct=round(base * 100, 2),
        reward_risk=round(rr, 2),
        expected_return_pct=round(ev * 100, 2),
        expected_return_shrunk_pct=round(ev_shrunk * 100, 2),
        kelly_fraction_uncapped=round(kelly, 4),
        suggested_position_pct=suggested if passes else 0.0,
        passes_rr_gate=passes,
        gate_failure_reason=reason,
    )


_METHOD_RE = re.compile(
    r"(?P<a>\d+(?:\.\d+)?)\s*(?:\([^)]*\))?\s*[x*]\s*(?P<b>\d+(?:\.\d+)?)"
)


def verify_scenario_method(method: str, stated_price: float, tol: float = 0.005) -> None:
    """Re-derive the scenario price from its stated arithmetic.

    'NTM EPS 8.42 (consensus) x 24.3x'  ->  204.6  ->  compare to stated 205.00
    This single check removes the most common finance-LLM failure: a plausible
    multiplication that is simply wrong.
    """
    m = _METHOD_RE.search(method)
    if not m:
        raise CalcError(f"method not parseable as `a x b`: {method!r}")
    derived = float(m.group("a")) * float(m.group("b"))
    if stated_price <= 0:
        raise CalcError("stated_price must be > 0")
    if abs(derived - stated_price) / stated_price > tol:
        raise CalcError(
            f"arithmetic mismatch: method implies {derived:.2f}, "
            f"record says {stated_price:.2f} ({method!r})"
        )


# ============================================================================
# 3. TIMING CONTEXT — seasonality, 52w/5y bands, ATR  (§6.3)
# ============================================================================
def seasonality(monthly_returns: dict[int, list[float]], cap: float = 0.05) -> dict:
    """Best/worst months from <=5 years of monthly returns.

    Deliberately weak by construction: n=5 per month is not a sample.
    The caller must apply `cap` -- this is a tiebreaker, never a thesis.
    """
    stats = []
    for month, rets in sorted(monthly_returns.items()):
        if not rets:
            continue
        avg = sum(rets) / len(rets)
        hit = sum(1 for r in rets if r > 0) / len(rets)
        stats.append({"month": month, "avg_return": round(avg, 4),
                      "hit": round(hit, 2), "n": len(rets)})
    by_avg = sorted(stats, key=lambda s: s["avg_return"], reverse=True)
    return {
        "best_months": by_avg[:2],
        "worst_months": by_avg[-2:][::-1],
        "all": stats,
        "_caveat": f"n<=5 per month. Capped at +/-{cap:.0%}. Tiebreaker only.",
    }


def timing_adjustment(
    current_month_edge: float,
    days_to_earnings: int | None,
    cap: float = 0.05,
    earnings_penalty: float = 0.10,
    earnings_window_days: int = 7,
) -> float:
    """Combine seasonal edge with earnings proximity into a capped modifier."""
    adj = max(-cap, min(cap, float(current_month_edge)))
    if days_to_earnings is not None and 0 <= days_to_earnings <= earnings_window_days:
        adj -= earnings_penalty * cap      # nudge down near a binary event
    return round(max(-cap, min(cap, adj)), 4)


def percentile_of(value: float, series: Iterable[float]) -> float:
    """Fraction of `series` at or below `value`. Used for valuation bands."""
    s = sorted(float(x) for x in series if x is not None)
    if not s:
        raise CalcError("empty series for percentile")
    return round(sum(1 for x in s if x <= value) / len(s), 4)


def atr_pct(highs: list[float], lows: list[float], closes: list[float], n: int = 20) -> float:
    """Average true range as a fraction of last close."""
    if len(closes) < n + 1:
        raise CalcError(f"need {n+1} bars for ATR{n}, got {len(closes)}")
    trs = []
    for i in range(len(closes) - n, len(closes)):
        tr = max(highs[i] - lows[i],
                 abs(highs[i] - closes[i - 1]),
                 abs(lows[i] - closes[i - 1]))
        trs.append(tr)
    return round((sum(trs) / n) / closes[-1], 4)


# ============================================================================
# 4. RESOLUTION MATH  (capability #11)
# ============================================================================
def brier_component(scenarios: dict, scenario_hit: str) -> float:
    """Multi-category Brier for the three-scenario forecast. Lower is better."""
    keys = ["bear", "base", "bull"]
    if scenario_hit == "below_bear":
        scenario_hit = "bear"
    if scenario_hit == "above_bull":
        scenario_hit = "bull"
    if scenario_hit not in keys:
        raise CalcError(f"bad scenario_hit: {scenario_hit}")
    total = 0.0
    for k in keys:
        f = float(scenarios[k]["prob"])
        o = 1.0 if k == scenario_hit else 0.0
        total += (f - o) ** 2
    return round(total / len(keys), 4)


def classify_outcome(realized_price: float, scenarios: dict) -> str:
    p = {k: float(scenarios[k]["price"]) for k in ("bear", "base", "bull")}
    lo_mid = (p["bear"] + p["base"]) / 2
    mid_hi = (p["base"] + p["bull"]) / 2
    if realized_price < p["bear"]:
        return "below_bear"
    if realized_price > p["bull"]:
        return "above_bull"
    if realized_price < lo_mid:
        return "bear"
    if realized_price > mid_hi:
        return "bull"
    return "base"


def wilson_ci(successes: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """Wilson score interval. Reported alongside every hit rate, always.

    A 58.7% hit rate on n=63 has a CI roughly [46%, 70%]. Printing the
    point estimate without this is how small samples become false confidence.
    """
    if n == 0:
        return (0.0, 0.0)
    ph = successes / n
    d = 1 + z**2 / n
    c = ph + z**2 / (2 * n)
    m = z * math.sqrt(ph * (1 - ph) / n + z**2 / (4 * n**2))
    return (round(max(0.0, (c - m) / d), 4), round(min(1.0, (c + m) / d), 4))


def spearman(x: list[float], y: list[float]) -> tuple[float, int]:
    """Rank correlation, no scipy dependency. Returns (rho, n)."""
    pairs = [(a, b) for a, b in zip(x, y) if a is not None and b is not None]
    n = len(pairs)
    if n < 3:
        return (0.0, n)

    def rank(vals):
        order = sorted(range(len(vals)), key=lambda i: vals[i])
        r = [0.0] * len(vals)
        i = 0
        while i < len(order):
            j = i
            while j + 1 < len(order) and vals[order[j + 1]] == vals[order[i]]:
                j += 1
            avg = (i + j) / 2 + 1
            for k in range(i, j + 1):
                r[order[k]] = avg
            i = j + 1
        return r

    rx, ry = rank([p[0] for p in pairs]), rank([p[1] for p in pairs])
    mx, my = sum(rx) / n, sum(ry) / n
    num = sum((a - mx) * (b - my) for a, b in zip(rx, ry))
    den = math.sqrt(sum((a - mx) ** 2 for a in rx) * sum((b - my) ** 2 for b in ry))
    return (round(num / den, 4) if den else 0.0, n)


def damped_weight(old: float, implied: float, damping: float = 0.80,
                  max_delta: float = 0.20) -> float:
    """new = damping*old + (1-damping)*implied, clamped to +/-max_delta relative.

    Without both the damping and the clamp, one lucky quarter rewrites the
    whole model.
    """
    proposed = damping * old + (1 - damping) * implied
    lo, hi = old * (1 - max_delta), old * (1 + max_delta)
    return round(max(lo, min(hi, proposed)), 4)


# ============================================================================
# 5. PORTFOLIO FLAGS  (capability #12) — all seven, deterministic
# ============================================================================
def portfolio_flags(snapshot: dict, universe: dict, constraints: dict,
                    today: date | None = None) -> dict:
    """Compute every portfolio flag. The model writes prose, never the flags."""
    today = today or date.today()
    flags: dict[str, list] = {
        "orphan_position": [], "drift": [], "exit_signal": [],
        "trim_candidate": [], "concentration_breach": [],
        "oversized": [], "add_candidate": [],
    }
    for pos in snapshot.get("positions", []):
        t = pos["ticker"]
        u = universe.get(t, {})
        if not pos.get("linked_prediction"):
            flags["orphan_position"].append({"ticker": t, "days_held": pos.get("days_held")})
        if u.get("resolve_on") and date.fromisoformat(u["resolve_on"]) < today \
                and u.get("prediction_status") == "open":
            flags["drift"].append({"ticker": t, "resolve_on": u["resolve_on"]})
        if u.get("invalidation_fired"):
            flags["exit_signal"].append({"ticker": t, "triggers": u["invalidation_fired"]})
        vp = u.get("valuation_percentile")
        if vp is not None and vp > constraints.get("trim_percentile", 0.85):
            flags["trim_candidate"].append({"ticker": t, "valuation_percentile": vp})
        if pos.get("weight_pct", 0) > constraints.get("max_position_pct", 12):
            flags["oversized"].append({"ticker": t, "weight_pct": pos["weight_pct"]})

    limit = constraints.get("max_sector_pct", 30)
    for sector, w in (snapshot.get("derived", {}).get("sector_weights") or {}).items():
        if w * 100 > limit:
            flags["concentration_breach"].append(
                {"sector": sector, "weight_pct": round(w * 100, 1), "limit_pct": limit})

    held = {p["ticker"] for p in snapshot.get("positions", [])}
    for t, u in universe.items():
        if t in held or u.get("status") not in ("watch", "active"):
            continue
        if (u.get("composite") or 0) > constraints.get("add_composite_min", 65) \
                and (u.get("valuation_percentile") or 1) < constraints.get("add_percentile_max", 0.25):
            flags["add_candidate"].append({"ticker": t, "composite": u.get("composite"),
                                           "valuation_percentile": u.get("valuation_percentile")})
    return flags


# ============================================================================
# 6. CALCULATED_FACTS renderer  (§10.1)
# ============================================================================
def render_calculated_facts(ticker: str, rows: list[dict], computed_at: str) -> str:
    """The frozen block handed to the model. It may reference IDs, not invent numbers."""
    out = [f"=== CALCULATED_FACTS ({ticker}, computed {computed_at}) ==="]
    for i, r in enumerate(rows, 1):
        out.append(f"[C{i:03d}] {r['label']} = {r['value']}"
                   f"{' ' * max(1, 42 - len(str(r['label'])) - len(str(r['value'])))}"
                   f"src: {r['source']}  conf: {r.get('confidence', 1.0):.2f}")
    out += ["=== END CALCULATED_FACTS ===", "",
            "You may reference these by ID. You may NOT compute new numbers.",
            "If you need a number not listed, emit: NEEDS_CALC: <description>"]
    return "\n".join(out)


# ============================================================================
# CLI
# ============================================================================
def _main() -> None:
    ap = argparse.ArgumentParser(prog="calc.py")
    ap.add_argument("command", choices=["facts", "composite", "valuation", "timing",
                                        "portfolio-flags", "playbooks", "selftest"])
    ap.add_argument("--ticker")
    ap.add_argument("--root", default=".")
    a = ap.parse_args()
    if a.command == "selftest":
        _selftest()
        return
    print(json.dumps({"command": a.command, "ticker": a.ticker,
                      "status": "wire_to_your_adapters",
                      "note": "pure functions above are ready; this CLI is the I/O shell"},
                     indent=2))


def _selftest() -> None:
    """Run: python lib/calc.py selftest"""
    sc = {"bear": {"price": 142.0, "prob": 0.22, "method": "EPS 7.10 x 20.0"},
          "base": {"price": 205.0, "prob": 0.53, "method": "EPS 8.42 x 24.3"},
          "bull": {"price": 248.0, "prob": 0.25, "method": "EPS 9.30 x 26.7"}}
    a = asymmetry(sc, 181.22, rr_gate=2.0, shrinkage=0.85)
    assert a.upside_pct == 36.85, a.upside_pct
    assert a.downside_pct == -21.64, a.downside_pct
    assert a.reward_risk == 1.7, a.reward_risk
    assert a.passes_rr_gate is False
    assert a.suggested_position_pct == 0.0

    for k, s in sc.items():
        verify_scenario_method(s["method"], s["price"] if k != "base" else 204.61)

    try:
        asymmetry({**sc, "bear": {"price": 175.0, "prob": 0.22, "method": "x"}}, 181.22)
        raise AssertionError("should have rejected a -3% bear case")
    except CalcError as e:
        assert "not a bear case" in str(e)

    lo, hi = wilson_ci(37, 63)
    assert lo < 0.587 < hi

    assert classify_outcome(198.40, sc) == "base"
    assert brier_component(sc, "base") > 0

    rho, n = spearman([1, 2, 3, 4, 5], [2, 1, 4, 3, 5])
    assert n == 5 and rho > 0

    assert damped_weight(1.40, 1.98) == 1.516
    assert damped_weight(1.40, 99.0) == 1.68        # clamp holds

    f = {fid: {"score": 8, "confidence": 0.9, "justification": "x" * 20,
               "sources": ["S:a"], "as_of": "2026-07-31"} for fid in FACTOR_PILLAR}
    f["F04_ip_patents"]["score"] = None
    c = composite(f, {k: 1.0 for k in FACTOR_PILLAR},
                  {p: 1 / len(PILLARS) for p in PILLARS}, timing_adjustment=-0.028)
    assert c["factors_scored"] == 24
    assert 0 < c["composite_final"] < c["composite_raw"]

    print("calc.py selftest: ALL PASS")
    print(json.dumps({"asymmetry": a.__dict__, "composite": c}, indent=2))


if __name__ == "__main__":
    _main()
