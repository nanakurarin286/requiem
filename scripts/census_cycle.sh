#!/usr/bin/env bash
# One census cycle: collect a snapshot, rebuild the page, log the result.
#
# Deliberately dumb and idempotent. It takes a lock so an overlapping run exits
# instead of corrupting the snapshot table, and it never fails silently: every
# cycle appends one line to logs/census.log with the outcome, because the page
# now publishes the gap between snapshots and a cron that quietly stops is worse
# than no cron at all.
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT" || exit 1

LOG="$ROOT/logs/census.log"
LOCK="$ROOT/logs/.census.lock"
mkdir -p "$ROOT/logs"

stamp() { date -u +"%Y-%m-%dT%H:%M:%SZ"; }

# Overlap guard. mkdir is atomic and needs no dependency; a stale lock older than
# two hours is almost certainly a killed run, so it is cleared rather than left
# to block every future cycle.
if ! mkdir "$LOCK" 2>/dev/null; then
  age=$(( $(date +%s) - $(stat -c %Y "$LOCK" 2>/dev/null || echo 0) ))
  if [ "$age" -gt 7200 ]; then
    echo "$(stamp) stale lock ${age}s old, clearing" >>"$LOG"
    rmdir "$LOCK" 2>/dev/null
    mkdir "$LOCK" 2>/dev/null || { echo "$(stamp) lock still held, skipping" >>"$LOG"; exit 0; }
  else
    echo "$(stamp) previous run still active (${age}s), skipping" >>"$LOG"
    exit 0
  fi
fi
trap 'rmdir "$LOCK" 2>/dev/null' EXIT

# Collect. The census client already spaces its own calls; the timeout is a
# backstop so a hung socket cannot hold the lock into the next cycle.
out=$(timeout 900 python3 scripts/census.py 2>&1)
rc=$?
if [ $rc -ne 0 ]; then
  echo "$(stamp) census FAILED rc=$rc :: $(echo "$out" | tail -3 | tr '\n' ' ')" >>"$LOG"
  exit $rc
fi

# Rebuild the page from whatever the census just recorded. A failure here is
# separate: the snapshot is banked even if the presentation breaks.
build=$(timeout 300 python3 scripts/build_site.py 2>&1)
brc=$?
if [ $brc -ne 0 ]; then
  echo "$(stamp) build FAILED rc=$brc :: $(echo "$build" | tail -3 | tr '\n' ' ')" >>"$LOG"
  exit $brc
fi

final=$(echo "$out" | grep -o 'final: .*' | head -1)
pools=$(echo "$build" | grep -o 'pools *[0-9]*' | head -1)
echo "$(stamp) ok $final $pools" >>"$LOG"
