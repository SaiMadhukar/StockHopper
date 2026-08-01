---
name: portfolio-review
description: Weekly read-only portfolio review against theses and USER.md limits
version: 1.0.0
stage: weekly
model: primary
---

# Skill: portfolio-review

## When to use
Sundays, or `hermes portfolio`.

## Preconditions
- Robinhood MCP reachable with read-only scope
- `USER.md` constraints parsed

## Procedure
1. `robinhood_mcp.get_positions()` + `get_account()` -> snapshot JSON
2. `python lib/calc.py portfolio-flags` computes ALL seven flags deterministically:
   orphan_position, drift, exit_signal, trim_candidate,
   concentration_breach, oversized, add_candidate
3. Write reasoning ONLY for flagged items (typically 3-6)
4. Always include a `No action` section listing untouched holdings
5. Emit `portfolio/reviews/YYYY-Www.md` + Telegram

## Hard constraints
- READ ONLY. You have no order tools. Never phrase output as an executed action.
- Never compute a flag yourself; read them from calc.py output
- Never recommend an add that breaches a USER.md limit — say it is blocked
- Recommendations are recommendations. The human decides.

## Output
Markdown review with sections: Exit signals / Trim / Orphan / Add / No action
