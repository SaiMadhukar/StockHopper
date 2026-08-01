---
name: forecast
description: Build bear/base/bull scenarios and emit a validated prediction record
version: 1.0.0
stage: S5-S6
model: primary
---

# Skill: forecast

## When to use
Only after `score` (>=18 factors) AND `redteam` (passed).

## Preconditions
- `scorecard.yaml` computed block filled
- redteam passed
- reference price fresh (< 1 trading day)

## Procedure
1. Choose method from the active profile in USER.md
2. Build exactly three scenarios. Each needs:
   price, prob, `method` as a PARSEABLE expression, >=1 driver
   bear and bull additionally need `what_makes_this_happen`
3. `python lib/calc.py valuation --ticker T` re-derives each price from `method`.
   Mismatch > 0.5% -> your scenario is rejected, fix the arithmetic
4. calc.py fills `computed`: upside, downside, RR, EV, Kelly/4, gate result
5. If `passes_rr_gate` is false -> verdict downgrades to WATCH automatically
6. Write >= 2 invalidation triggers. Each must be observable without judgment
7. `python bin/hermes_run.py --emit-prediction --ticker T` hash-chains and appends

## Hard constraints
- Probabilities sum to exactly 1.0
- bear < base < bull
- bear drawdown <= -10% (a -6% bear case is optimism in disguise)
- Never set `resolve_on` yourself; it is created_at + horizon_days
- Never edit an existing prediction. Supersede it with a new record.

## Output
Prediction record + 6-line Telegram-ready summary
