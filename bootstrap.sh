#!/usr/bin/env bash
set -euo pipefail
ROOT="${HOME}/hermes"

mkdir -p "$ROOT"/{memory,corpus,schemas,skills,lib,bin,logs}
mkdir -p "$ROOT"/memory/{tickers,predictions,portfolio,learning,graveyard,archive}
mkdir -p "$ROOT"/memory/predictions/"$(date +%Y)"
mkdir -p "$ROOT"/memory/portfolio/{snapshots,reviews}
mkdir -p "$ROOT"/memory/learning/playbooks
mkdir -p "$ROOT"/corpus/{raw,chroma}
mkdir -p "$ROOT"/lib/sources
mkdir -p "$ROOT"/skills/{ingest,score,redteam,forecast,portfolio-review,calibrate,compact}
mkdir -p "$ROOT"/logs/runs

# --- memory becomes a git repo (R7) ---
cd "$ROOT/memory"
git init -q
cat > .gitignore <<'EOF'
*.tmp
.DS_Store
EOF
git add -A && git commit -qm "chore: initialize hermes memory, schema 1.0.0"

# --- secrets ---
cd "$ROOT"
cat > .env <<'EOF'
REDDIT_CLIENT_ID=
REDDIT_CLIENT_SECRET=
REDDIT_USER_AGENT=HermesResearch/1.0
TELEGRAM_BOT_TOKEN=
TELEGRAM_CHAT_ID=
SEC_USER_AGENT=you@example.com
LLM_BASE_URL=http://localhost:8080/v1
LLM_MODEL=qwen-3.5-9b
HERMES_ROOT=/Users/YOU/hermes
EOF
chmod 600 .env

# --- hash chain anchor ---
printf '%s\n' "GENESIS $(date -u +%FT%TZ)" > memory/predictions/CHAIN.sha256

echo "Hermes root ready at $ROOT"
