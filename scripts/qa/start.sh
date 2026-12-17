#!/bin/bash
# Builds the web app, then (re)starts the test copy on 127.0.0.1:8200-8202 with fresh made-up data. See README.md.
set -e
cd "$(dirname "$0")/../.."
Q="$HOME/.cache/easystepin-qa"; mkdir -p "$Q"
(cd web && npx --no-install tsc --noEmit && npx --no-install vite build --outDir "$Q/dist" --emptyOutDir)
pkill -f "scripts/qa/app_copy.py" && sleep 3 || true
nohup .venv/bin/python scripts/qa/app_copy.py --fresh > "$Q/app.log" 2>&1 &
for _ in {1..120}; do
  curl -s http://127.0.0.1:8201/api/meetings/77 | grep -q '"status":"ready"' && echo "ready: http://127.0.0.1:8200" && exit 0
  sleep 1
done
echo "not ready after 2 minutes: see $Q/app.log"; exit 1
