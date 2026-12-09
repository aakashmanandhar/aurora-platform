#!/usr/bin/env bash
# Bring the server up to the newest main, rebuilding the containers only when the website changed.
set -euo pipefail

cd "$(dirname "$0")/.."

log() { echo "$(date -Is) $*"; }

# Do nothing if an earlier update is still running.
exec 9>/tmp/aurora-deploy.lock
flock -n 9 || exit 0

# A DNS or network hiccup is common on this host, so try a few times before giving up.
fetched=false
for attempt in 1 2 3; do
  if output=$(git fetch --quiet origin main 2>&1); then
    fetched=true
    break
  fi
  sleep $((attempt * 20))
done
if [ "$fetched" = false ]; then
  log "could not reach GitHub after 3 attempts: ${output//$'\n'/ }"
  exit 1
fi

target=$(git rev-parse origin/main)
marker=.deployed
current=$(cat "$marker" 2>/dev/null || echo none)
[ "$current" = "$target" ] && exit 0

git merge --ff-only --quiet origin/main
if [ "$current" != none ] && git diff --quiet "$current" "$target" -- api web compose.prod.yaml; then
  log "now at ${target:0:7}, nothing to rebuild"
else
  if ! output=$(docker compose -f compose.prod.yaml up --build -d 2>&1); then
    log "build of ${target:0:7} failed, will retry: $(echo "$output" | tail -3 | tr '\n' ' ')"
    exit 1
  fi
  log "deployed ${target:0:7}"
fi

# Written last, so a failed build is tried again on the next run.
echo "$target" > "$marker"
