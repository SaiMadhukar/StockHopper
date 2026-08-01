---
name: redteam
description: Adversarial review of a bull thesis; must find counter-arguments
version: 1.0.0
stage: S4
model: primary
context_isolation: true
---

# Skill: redteam

## When to use
Immediately after `score`, before `forecast`. Mandatory. Never skipped.

## Preconditions
- Dossier thesis paragraph exists
- CALCULATED_FACTS block available
- **Fresh context.** Do NOT pass the scorecard or valuation into this call.

## Procedure
1. Load ONLY: thesis paragraph + CALCULATED_FACTS + raw facts.jsonl excerpts
2. Adopt the short-seller frame (see prompts/s4_redteam.txt)
3. Produce >= 2 counter-arguments, each citing a DISTINCT source_id
4. Name the single cheapest observable that would prove the bull wrong
5. Write verbatim into dossier `## Red team` — do not summarize or soften

## Hard constraints
- Generic risks are rejected: "competition exists", "market may fall",
  "valuation is high" without a percentile, "execution risk"
- Each argument must name a mechanism AND a source AND a rough magnitude
- If you cannot find 2, return `REDTEAM_FAILED` — the ticker does not advance

## Output
`{arguments: [{claim, mechanism, source_id, magnitude_est, weight}],
  cheapest_disproof: str, passed: bool}`
