#!/usr/bin/env python3
"""Build and refresh the pool census, then autopsy the most suspicious ones.

The census is the one asset in Requiem that appreciates: the API caps OHLCV at
~183 days, so a pool's full history only exists if someone recorded it while the
pool was alive. Each run adds one observation per pool and extends the record.

Two things this deliberately does NOT do:

  * It does not treat a pool as dead because liquidity is low today. Low and
    dead are different, and the difference is time.
  * It does not guess a birth date. `pool_created_at` reports the data-migration
    date for a large share of Solana pools, so age is taken from the oldest
    candle we can actually see.

Usage:
    python scripts/census.py                 # one pass
    python scripts/census.py --autopsy 12    # also fetch candles for top 12
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from requiem import coingecko, signals, store  # noqa: E402

DB = ROOT / "data" / "requiem.db"
CACHE = ROOT / "data" / "cache"


def cargo(client: coingecko.Client) -> list[dict]:
    """Collect from both free windows: brand-new pools and the volume leaders."""
    pools: list[dict] = []
    seen: set[str] = set()

    for item in coingecko.new_pools(client):
        address = (item.get("attributes") or {}).get("address")
        if address and address not in seen:
            seen.add(address)
            pools.append(item)

    for item in coingecko.top_pools(client, max_pages=10):
        address = (item.get("attributes") or {}).get("address")
        if address and address not in seen:
            seen.add(address)
            pools.append(item)

    return pools


def autopsy(client: coingecko.Client, address: str) -> dict:
    """Fetch a pool's candle history and derive what we can honestly derive."""
    candles = coingecko.pool_ohlcv(client, address, timeframe="day", limit=1000)
    if not candles:
        return {"candles": 0}

    timestamps = sorted(int(candle[0]) for candle in candles)
    oldest = timestamps[0]
    newest = timestamps[-1]
    closes = [float(candle[4]) for candle in candles]
    highs = [float(candle[2]) for candle in candles]
    volumes = [float(candle[5]) for candle in candles]

    peak_close = max(closes) if closes else None
    last_close = closes[-1] if closes else None
    drawdown = None
    if peak_close and last_close is not None and peak_close > 0:
        drawdown = max(0.0, 1.0 - last_close / peak_close)

    return {
        "candles": len(candles),
        "oldest_candle_at": oldest,
        "newest_candle_at": newest,
        "history_days": round((newest - oldest) / 86400.0, 2),
        "peak_high": max(highs) if highs else None,
        "last_close": last_close,
        "price_drawdown": None if drawdown is None else round(drawdown, 4),
        "median_daily_volume_usd": round(sorted(volumes)[len(volumes) // 2], 2) if volumes else None,
        "zero_volume_days": sum(1 for v in volumes if v <= 0),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--autopsy", type=int, default=0, help="pools to fetch candles for")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args()

    client = coingecko.Client(cache_dir=CACHE)

    if not args.quiet:
        print("collecting pools...", flush=True)
    pools = cargo(client)
    if not args.quiet:
        print(f"collected {len(pools)} pools", flush=True)

    with store.session(DB) as connection:
        before = store.counts(connection)
        added = store.record_many(connection, pools)
        after = store.counts(connection)

    if not args.quiet:
        print(f"upserted {added}; pools {before['pools']} -> {after['pools']}", flush=True)

    if args.autopsy:
        with store.session(DB) as connection:
            # Autopsy the pools where a candle history means something. The first
            # version ordered by lowest reserve, which selected the dust pools
            # that have one candle each — expensive queries, zero evidence. Real
            # diagnosis needs pools that actually held liquidity.
            rows = connection.execute(
                """
                SELECT address, name, reserve_usd, peak_reserve_usd
                FROM pools
                WHERE reserve_usd IS NOT NULL
                  AND reserve_usd > 1000
                  AND COALESCE(reserve_corrupt, 0) = 0
                ORDER BY reserve_usd DESC
                LIMIT ?
                """,
                (args.autopsy,),
            ).fetchall()
            if not rows:
                rows = connection.execute(
                    """
                    SELECT address, name, reserve_usd, peak_reserve_usd
                    FROM pools
                    ORDER BY COALESCE(reserve_usd, 0) DESC
                    LIMIT ?
                    """,
                    (args.autopsy,),
                ).fetchall()

        results: list[dict] = []
        for row in rows:
            detail = autopsy(client, row["address"])
            results.append({"address": row["address"], "name": row["name"], **detail})
            if not args.quiet:
                print(
                    f"  {str(row['name'])[:26]:26} candles={detail.get('candles', 0):4} "
                    f"hist={detail.get('history_days')}d "
                    f"drawdown={detail.get('price_drawdown')}",
                    flush=True,
                )

        # Persist what the autopsy learned. Without this the evidence is thrown
        # away after printing and every downstream verdict sees a pool with no
        # history at all — the exact bug that made the first honest run report
        # 220 pools and rank none of them.
        with store.session(DB) as connection:
            persisted = 0
            for item in results:
                if not item.get("oldest_candle_at"):
                    continue
                connection.execute(
                    """
                    UPDATE pools
                       SET oldest_candle_at = ?,
                           history_days = ?,
                           price_drawdown = ?,
                           zero_volume_days = ?,
                           candle_count = ?
                     WHERE address = ?
                    """,
                    (
                        item["oldest_candle_at"],
                        item.get("history_days"),
                        item.get("price_drawdown"),
                        item.get("zero_volume_days"),
                        item.get("candles"),
                        item["address"],
                    ),
                )
                persisted += 1
            if not args.quiet:
                print(f"  persisted candle history for {persisted} pools", flush=True)

        out = ROOT / "data" / "reports"
        out.mkdir(parents=True, exist_ok=True)
        (out / "autopsy-sample.json").write_text(json.dumps(results, indent=1))

    with store.session(DB) as connection:
        final = store.counts(connection)
    if not args.quiet:
        print("final:", json.dumps(final), flush=True)
        print("client:", client.stats(), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
