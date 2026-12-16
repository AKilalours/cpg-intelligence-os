#!/usr/bin/env bash
# Build the analyst dashboard (dashboard/, Evidence: open-source BI as code) as static files.
# Data: the CSV extracts in dashboard/sources/cpg (python scripts/analyst_extract.py, after make dbt).
#   bash scripts/build_dashboard.sh [out_dir]     -> default .public-build/out/analytics
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
OUT="$(mkdir -p "${1:-$ROOT/.public-build/out/analytics}" && cd "${1:-$ROOT/.public-build/out/analytics}" && pwd)"
cd "$ROOT/dashboard"
# Direct dependencies are pinned exactly in package.json; with no lockfile yet, npm resolves the rest once.
if [ -f package-lock.json ]; then npm ci --no-audit --no-fund; else npm install --no-audit --no-fund; fi
npm run sources
npm run build
SRC=build
[ -d build/cpg-intelligence-os/analytics ] && SRC=build/cpg-intelligence-os/analytics
test -f "$SRC/index.html" || { echo "No index.html in dashboard/$SRC" >&2; exit 1; }
cp -R "$SRC/." "$OUT/"
echo "Dashboard: $OUT ($(du -sh "$OUT" | cut -f1))"
