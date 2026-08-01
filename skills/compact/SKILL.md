---
name: compact
description: Enforce memory tier budgets and run the compaction ladder
version: 1.0.0
stage: monthly
model: primary
---

# Skill: compact

## When to use
Monthly job, or whenever the T0 preflight budget check fails.

## Preconditions
- Clean git working tree (compaction rewrites files; you want a rollback point)

## Procedure
1. Measure T0 token count. Target < 6000, hard fail above.
2. `MEMORY.md`: drop resolved rows, drop entries older than 30d -> archive
3. Dossiers: `Recent events` beyond 8 -> one line each into `timeline.md`
4. `timeline.md`: quarters 9-16 -> one line; beyond 24 months -> one paragraph/year
5. `facts.jsonl`: move superseded facts older than 12m to `archive/`
6. Chroma: drop `news` > 180d, `social` > 90d
7. Predictions/resolutions older than 24 months: gzip, PRESERVE the hash chain
8. Retire playbooks with 3 consecutive contradictions (mark, never delete)
9. `git commit -m "compact(YYYY-MM): ..."`

## Hard constraints
- Compaction SUMMARIZES, it never deletes evidence
- Never compact a ticker with an open prediction below full detail
- Never break the hash chain. Verify after every archive operation.
- Never touch the graveyard — burial records are permanent

## Output
`{t0_tokens_before, t0_tokens_after, files_compacted, bytes_archived, chain_ok}`
