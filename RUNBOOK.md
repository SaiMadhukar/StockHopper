# Hermes Phase 1 — Completeness Audit & Command Runbook

Companion to `hermes_phase1_setup.md`. This document does two things: reports
honestly what was and wasn't delivered in the first pass, and gives you every
command needed to run the system.

---

## Part 1 — Audit of the original document

I re-read the setup doc and checked every file declared in the §3 directory
contract against whether contents were actually provided. You were right.

### ✅ Delivered complete in the first pass (18)

`bootstrap.sh` · `.env` · `HERMES.md` · `USER.md` · `MEMORY.md` · `weights.yaml` ·
`universe.csv` · `dossier.md` · `valuation.yaml` · `facts.jsonl` · `timeline.md` ·
`quarters.csv` · `predictions/Wnn.jsonl` · `resolutions.jsonl` · `calibration.md` ·
`lessons.jsonl` · playbook template · graveyard template · portfolio snapshot ·
portfolio review · `prediction.schema.json` · `fact.schema.json` · `chain.py` ·
`skills/score/SKILL.md` · `sources/base.py` · `com.hermes.daily.plist`

### ⚠️ Partial — shown but incomplete (5)

| File | What was wrong | Now |
|---|---|---|
| `scorecard.yaml` | Only F01–F02 shown, then "… F03 through F25" | All 25 factors, grouped by pillar |
| `config.yaml` | Only the MCP block (§9.2) | Full 98-line config |
| `INDEX.md` | One fragment in §3.1 | Full generated-file template |
| `validate.py` | Only the cross-field assertion snippet | Full three-layer implementation |
| `launchd` | Only the daily plist; others described | All four plists |

### ❌ Missing entirely (22)

`scorecard.schema.json` · `resolution.schema.json` · `valuation.schema.json` ·
`factor_attribution.csv` · `corpus/manifest.jsonl` · `calc.py` · `compact.py` ·
`llm.py` · `sources/prices.py` · `sources/edgar.py` · `sources/robinhood_mcp.py` ·
`sources/reddit.py` · `sources/news.py` · `sources/chroma.py` ·
`bin/hermes_run.py` · `bin/hermes_biweekly.py` · `bin/hermes_monthly.py` ·
`skills/ingest` · `skills/redteam` · `skills/forecast` · `skills/portfolio-review` ·
`skills/calibrate` · `skills/compact` · S3/S5 prompt templates

**All 27 are in this scaffold.** The tree is now complete against the §3 contract.

### 🔴 One substantive error found

`calc.py`'s self-test caught a wrong number in the original doc. The worked
example claimed `expected_return_pct: 12.41`. The correct probability-weighted
value is **11.41%**:

```
bear (142.00, p=0.22) → -21.642% × 0.22 = -4.761%
base (205.00, p=0.53) → +13.122% × 0.53 = +6.955%
bull (248.00, p=0.25) → +36.850% × 0.25 = +9.213%
                                    EV  = +11.407%
```

Corrected in the scaffold. Worth noting *how* it surfaced — an assertion in the
deterministic layer, not a human re-reading prose. That's the entire argument
for design rule R3 demonstrated on its own author.

### What is still genuinely incomplete, and why

I want to be straight about this rather than let the tree look more finished
than it is. Three things are deliberately stubs:

| File | State | Why |
|---|---|---|
| `sources/robinhood_mcp.py` | Response field mapping is `TODO` | I will not guess the MCP response schema. Run `hermes mcp describe robinhood`, read the real shape, then fill it. Inventing field names would produce code that looks right and silently fails. |
| `bin/hermes_run.py` stages S1–S7 | Orchestration + logging + gates are real; stage bodies are `TODO` | These are where your prompts meet your adapters. They need to be written against real responses, iteratively, in the day 4–10 window. |
| `edgar.py` XBRL → `quarters.csv` | Tag map provided, extraction loop `TODO` | Company-specific tag variation is the whole difficulty. Build it against your first three tickers. |

Everything else — all math, validation, chaining, compaction, budgets — is
complete and tested.

### Verification evidence

```
$ python lib/calc.py selftest
calc.py selftest: ALL PASS

$ python lib/chain.py verify        # clean ledger
OK   chain verified

$ # after editing one byte in a committed record:
FAIL TAMPERED RECORD memory/predictions/2026/W31.jsonl:2
```

---

## Part 2 — Installation

```bash
# 1. Unpack the scaffold over your hermes root
mkdir -p ~/hermes && cd ~/hermes
tar xzf ~/Downloads/hermes_phase1_scaffold.tar.gz --strip-components=1

# 2. Environment
python3.12 -m venv .venv && source .venv/bin/activate
pip install --upgrade pip
pip install mlx-lm chromadb docling pydantic jsonschema pyyaml \
            pandas numpy scipy yfinance pandas-market-calendars \
            praw requests beautifulsoup4 httpx feedparser sec-edgar-downloader \
            rich typer python-dotenv tenacity

# 3. Secrets
cp .env.example .env && chmod 600 .env && $EDITOR .env

# 4. Point config at your machine
sed -i '' "s|/Users/YOU|$HOME|g" launchd/*.plist
echo "export HERMES_ROOT=$HOME/hermes" >> ~/.zshrc
echo "export PATH=\$PATH:$HOME/hermes/bin" >> ~/.zshrc
source ~/.zshrc

# 5. Memory becomes a git repo (rule R7)
cd memory && git init -q && git add -A \
  && git commit -qm "chore: hermes memory, schema 1.0.0" && cd ..

# 6. Seed the chain anchor
printf 'GENESIS %s\n' "$(printf '0%.0s' {1..64})" > memory/predictions/CHAIN.sha256

# 7. Health check — must pass before anything else
hermes doctor
```

Expected output of step 7:

```
{"per_file": {...}, "total": 4820, "max": 6000, "ok": true, "headroom": 1180}
OK   chain verified, head=GENESIS...
calc.py selftest: ALL PASS
```

---

## Part 3 — Starting the model

```bash
# Primary reasoner — leave running
python -m mlx_lm.server --model <your-qwen-3.5-9b-mlx-path> --port 8080

# Extractor — started by the ingest stage, unloaded after. Do not run both.
python -m mlx_lm.server --model mlx-community/Qwen2.5-Coder-14B-Instruct-4bit --port 8081

# Confirm the reasoner is reachable
curl -s localhost:8080/v1/models | python3 -m json.tool
```

---

## Part 4 — Daily commands

```bash
hermes doctor                       # budget + chain + math selftest. Run this first, always.
hermes daily                        # S1-S2. Ingest + normalize. No scoring, no predictions.
hermes daily --dry-run              # same, writes nothing
```

## Part 5 — The bi-weekly cycle

```bash
hermes cycle --dry-run              # full pass, nothing written — do this the first ~5 times
hermes cycle                        # full S1-S7 over the active universe
hermes calibrate                    # resolve matured predictions, regenerate calibration.md
cat memory/learning/calibration.md
```

## Part 6 — Single ticker (how you'll spend weeks 1–2)

```bash
hermes ticker NVDA --dry-run        # full pipeline, one name, nothing written

# Or step through stages manually while tuning prompts:
python lib/calc.py facts     --ticker NVDA        # the frozen CALCULATED_FACTS block
python lib/calc.py timing    --ticker NVDA        # seasonality, bands, ATR
python lib/calc.py composite --ticker NVDA        # after the model writes factors
python lib/calc.py valuation --ticker NVDA        # asymmetry + gates
```

## Part 7 — Portfolio (read-only)

```bash
hermes portfolio
cat memory/portfolio/reviews/$(date +%Y-W%V).md
python lib/calc.py portfolio-flags                # the seven flags, raw
```

## Part 8 — Monthly learning

```bash
hermes learn                        # DRY RUN — prints the weight diff, changes nothing
hermes learn --approve              # applies damped weight updates + runs compaction
git -C memory log --oneline -5
```

`hermes learn` without `--approve` is the default on purpose. Weight changes are
one of the four human-in-the-loop checkpoints.

## Part 9 — Validation and integrity

```bash
hermes verify                                        # hash chain
hermes budget                                        # T0 token budget
hermes validate scorecard  --file memory/tickers/NVDA/scorecard.yaml
hermes validate prediction --file memory/predictions/2026/W31.jsonl
hermes validate output     --file /tmp/model_out.md --facts /tmp/facts.txt
hermes compact                                       # run the compaction ladder
```

## Part 10 — Scheduling

```bash
cp launchd/*.plist ~/Library/LaunchAgents/
for j in daily cycle portfolio monthly; do
  launchctl load -w ~/Library/LaunchAgents/com.hermes.$j.plist
done
launchctl list | grep hermes

# Turn one off
launchctl unload -w ~/Library/LaunchAgents/com.hermes.cycle.plist

# Debug a scheduled job that silently failed
tail -40 logs/cycle.err
```

**Do not do this until you've run two weeks manually.** You'll find prompt
failures and adapter edge cases that no design catches, and they are far easier
to fix while you're watching.

## Part 11 — Recovery

```bash
git -C memory log --oneline -20                 # what changed and when
git -C memory diff HEAD~1 -- weights.yaml       # what the learning loop did
git -C memory revert <sha>                      # undo a bad cycle

hermes verify || echo "CHAIN BROKEN — stop, do not run calibrate"
```

If the chain breaks, everything stops. A broken chain means either a bug wrote a
record incorrectly, or a file was edited outside the system. Find out which
before appending anything else — the calibration record is only worth what its
integrity is worth.

---

## Part 12 — Revised build order

Days 1–3 are now already done by this scaffold. The remaining work is
adapters, prompts, and wiring.

| Day | Task | Done when |
|---|---|---|
| ~~1–3~~ | ~~tree, memory files, schemas, validator~~ | **shipped in this scaffold** |
| **1** | Unpack, install, `.env`, `hermes doctor` passes | doctor green |
| **2** | `prices.py` → 5y history for 3 tickers; verify `bands()` and `seasonality()` against a chart | numbers match a manual check |
| **3** | `edgar.py` → `quarters.csv` for 3 tickers | 20 quarters, spot-checked against the actual 10-Q |
| **4** | Wire `calc.py facts` → real CALCULATED_FACTS block | block renders for all 3 tickers |
| **5** | S3 scoring: tune `prompts/s3_score.txt` until `validate scorecard` passes 3 times running | 3 clean scorecards |
| **6** | S4 red team; confirm generic arguments are actually rejected | `passed: false` fires on a weak run |
| **7** | S5 forecast; confirm `verify_scenario_method` catches deliberately bad arithmetic | rejection fires |
| **8** | S6 emit + chain + `validate prediction` | 3 predictions in the ledger, chain verifies |
| **9** | `robinhood_mcp.py` field mapping; `hermes portfolio` | all 7 flags computed on real holdings |
| **10** | Telegram, `INDEX.md` regen, launchd | one unattended cycle end to end |

## Part 13 — First-run checklist

```
[ ] hermes doctor passes
[ ] USER.md hard constraints filled in with YOUR actual numbers (not placeholders)
[ ] active_profile set in USER.md
[ ] Robinhood OAuth granted READ ONLY — verify in the Robinhood app, not just config
[ ] .env is chmod 600 and gitignored
[ ] memory/ committed to git
[ ] Start with 5 tickers. Not 50.
[ ] First 10 cycles: --dry-run, then read the output yourself before trusting it
```

---

## Command quick reference

```
hermes doctor              health: budget + chain + math
hermes daily               S1-S2 ingest only
hermes cycle [--dry-run]   full bi-weekly pass
hermes ticker NVDA         single-name pass
hermes portfolio           weekly read-only review
hermes calibrate           resolve + regenerate calibration
hermes learn [--approve]   monthly weights (dry-run by default)
hermes compact             compaction ladder
hermes verify              hash chain
hermes budget              T0 token budget
hermes validate <kind>     schema + rule gate
hermes log [n]             memory git history
```
