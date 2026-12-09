#!/usr/bin/env python3
"""Assemble web/data.json from the universe snapshot, the census, and signals.

This is the only place the dashboard's numbers come from. Keeping it a separate
step from the crawler means the visual can be rebuilt in a second without
touching the API, which matters when the last thing you do before a deadline is
change a threshold.

The digest is computed over the payload the page renders, then stored and
(optionally) anchored on Solana, so the published numbers are reproducible and
timestamped by the cluster rather than by this script.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from requiem import signals, store, survival  # noqa: E402

DB = ROOT / "data" / "requiem.db"
UNIVERSE = ROOT / "data" / "universe.json"
WEB = ROOT / "web"

# Measured, not assumed: candles stop at ~183 days on the free tier.
HISTORY_CAP_DAYS = 183


def pool_rows(connection, limit: int = 60) -> tuple[list[dict], int]:
    """Rank pools by suspicion, but only those the data can actually support.

    Returns (ranked, unproven_count). The count is surfaced rather than hidden:
    a reader deserves to know how many pools were seen and rejected for lack of
    evidence, because that number is the honest size of the blind spot.
    """
    rows = connection.execute(
        """
        SELECT * FROM pools
        WHERE reserve_usd IS NOT NULL OR peak_reserve_usd IS NOT NULL
        ORDER BY COALESCE(reserve_usd, 0) ASC
        LIMIT ?
        """,
        (limit * 4,),
    ).fetchall()

    verdicts = [signals.evaluate(row) for row in rows]
    ranked = [v for v in verdicts if v.status != "unproven"]
    unproven = len(verdicts) - len(ranked)

    ranked.sort(key=lambda v: v.coffin_score, reverse=True)
    return [v.as_dict() for v in ranked[:limit]], unproven


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--anchor", action="store_true", help="also write the digest onchain")
    parser.add_argument(
        "--broadcast",
        action="store_true",
        help="actually send the anchor transaction instead of simulating it",
    )
    args = parser.parse_args()

    if not UNIVERSE.exists():
        print(f"missing {UNIVERSE}; run scripts/merge_universe.py first")
        return 1

    coins = survival.load_universe(UNIVERSE)
    report = survival.build_report(coins)

    connection_counts = {}
    pools: list[dict] = []
    unproven = 0
    observation_hours = 0
    today_counts = {}

    if DB.exists():
        with store.session(DB) as connection:
            connection_counts = store.counts(connection)
            pools, unproven = pool_rows(connection)
            if pools:
                oldest = connection.execute(
                    "SELECT MIN(first_seen) AS first, MAX(last_seen) AS last FROM pools"
                ).fetchone()
                if oldest and oldest["first"] and oldest["last"]:
                    observation_hours = round((oldest["last"] - oldest["first"]) / 3600.0, 2)

    now = int(time.time())
    payload = {
        "built_at": now,
        "built_at_iso": datetime.fromtimestamp(now, timezone.utc).isoformat(),
        "survival": report,
        "pools": pools,
        "pools_unproven": unproven,
        "observation_hours": observation_hours,
        "history_cap_days": HISTORY_CAP_DAYS,
        "censused": connection_counts,
        "capabilities": {
            "onchain_anomaly_feed": True,
            "death_prediction": False,
            "note": (
                "Scores rank suspicion from liquidity drain and trading silence. "
                "No causal model of death is claimed, and no price forecast is made."
            ),
        },
    }

    digest = None
    from requiem.anchor import digest_of

    # Hash the evidence, not the moment of assembly. Included timestamps made the
    # digest change on every rebuild of identical data, which meant the one thing
    # an onchain anchor is for — proving this payload is the payload — could never
    # be checked. built_at stays in the payload as metadata and is excluded here.
    # `censused.reports` counts the rows this very script inserts, so hashing it
    # made each build change the next build's digest — a loop, not evidence. The
    # count is still shown on the page; it is only excluded from the hash.
    digest = digest_of({
        key: value
        for key, value in payload.items()
        if key not in ("built_at", "built_at_iso", "censused")
    })
    payload["digest"] = digest

    WEB.mkdir(parents=True, exist_ok=True)
    (WEB / "data.json").write_text(json.dumps(payload, indent=1))

    if DB.exists():
        with store.session(DB) as connection:
            store.save_report(connection, "site", payload, digest, created_at=now)

    print(f"wrote {WEB / 'data.json'}")
    print(f"digest  {digest}")
    print(f"pools   {len(pools)}")
    print(f"coins   {report['summary']['with_1y_data']:,} measured "
          f"of {report['summary']['total_listed']:,}")

    if args.anchor:
        from requiem import anchor

        try:
            result = anchor.anchor(
                digest,
                memo_prefix="requiem/site/v1",
                simulate_only=not args.broadcast,
            )
            state = "simulated" if result.simulated else "broadcast"
            print(f"anchor {state}: {result.signature}")
            print(f"explorer {result.explorer}")
            if DB.exists():
                with store.session(DB) as connection:
                    connection.execute(
                        "UPDATE reports SET anchored_sig = ? WHERE sha256 = ?",
                        (result.signature, digest),
                    )
        except anchor.AnchorError as exc:
            print(f"anchor skipped: {exc}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
