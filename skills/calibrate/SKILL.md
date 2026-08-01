---
name: calibrate
description: Resolve matured predictions and regenerate the calibration report
version: 1.0.0
stage: biweekly
model: primary
---

# Skill: calibrate

## When to use
Every second Monday after the full cycle, via `bin/hermes_biweekly.py`.

## Preconditions
- `python lib/chain.py verify` returns OK. **If it fails, abort everything.**

## Procedure
1. Resolve predictions where resolve_on <= today OR an invalidation fired
2. calc.py computes realized return, benchmark alpha, MFE/MAE, Brier, scenario_hit
3. Append to `resolutions.jsonl` (append only, never edit)
4. Regenerate `learning/calibration.md` — full rewrite, never a patch
5. Compute Spearman rho per factor -> `factor_attribution.csv`
   Factors with n < 20 are reported as `n_below_minimum`, never proposed
6. Mine misses for patterns -> append `lessons.jsonl`
7. Emit weight-change PROPOSALS only. Applying them is the monthly job's role.

## Hard constraints
- Never edit or delete a resolution
- Never exclude graveyard tickers from the hit-rate denominator (survivorship)
- Always report the confidence interval alongside the hit rate
- Never propose a weight change on n < 20

## Output
`calibration.md`, `factor_attribution.csv`, new lessons, proposal list
