---
name: ingest
description: Pull new source material into the corpus and append sourced facts
version: 1.0.0
stage: S1
model: extractor
---

# Skill: ingest

## When to use
Nightly daily run, or `hermes ingest --ticker T`. Never during scoring.

## Preconditions
- Cloud bundle present at `corpus/raw/<date>/` OR direct adapters reachable
- `corpus/manifest.jsonl` writable

## Procedure
1. For each adapter in [edgar, prices, news, reddit, robinhood]: `fetch(ticker, since=last_seen)`
2. Dedupe by `content_sha256` against `manifest.jsonl` — skip anything already indexed
3. Docling layout-aware chunk (filings/news only); never split a table across chunks
4. Embed into the correct Chroma collection (filings | news | social) with full metadata
5. Extract structured facts -> `schemas/fact.schema.json` -> append `facts.jsonl`
6. Append one manifest row per source with `content_sha256` and `status: indexed`

## Hard constraints
- Every fact carries source_id, source_url, as_of, confidence. No exceptions.
- Social sources may ONLY produce sentiment facts. Never a financial fact.
- Never overwrite a fact. Corrections append with `supersedes` set.
- Unload the extractor model before returning (RAM discipline).

## Output
`{ingested: n, deduped: n, facts_appended: n, errors: [...]}`
