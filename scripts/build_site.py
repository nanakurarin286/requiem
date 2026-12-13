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
from statistics import median

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from requiem import signals, store, survival  # noqa: E402

DB = ROOT / "data" / "requiem.db"
UNIVERSE = ROOT / "data" / "universe.json"
WEB = ROOT / "web"

# Measured, not assumed: candles stop at ~183 days on the free tier.
HISTORY_CAP_DAYS = 183

# How many recent gaps define "is the series dense now". A page that reported the
# worst gap ever measured would keep advertising an outage it already fixed, so the
# window is short on purpose: current cadence, not historical sin.
RECENT_HOLES = 24

# The score separates cleanly above 0.15 (top of the ranking) and then goes flat:
# 53 pools sit inside a 0.076-0.084 band where the only lit component is `dust`,
# i.e. the score is a proxy for "there is almost nothing left in this pool" and
# not independent evidence of death. Publishing that band as a ranking would
# dress up one weak measurement as fifty-three findings. Pools below the floor
# are counted on the page, not ranked, and the number is stated so a reader can
# see how much of the list is being withheld and why.
POOL_SCORE_FLOOR = 0.10


def pool_rows(connection, limit: int = 60) -> tuple[list[dict], dict]:
    """Rank pools by suspicion, and account for every pool in the census.

    Returns (ranked, counts). The counts exist because the page prints a
    reconciliation, and a reconciliation that does not add up is worse than no
    number at all — a reader who checks 220 minus 201 and gets 19 while the
    table shows 16 has caught the page lying.

    Three earlier versions got this wrong in different ways:
      1. `WHERE reserve_usd IS NOT NULL OR peak_reserve_usd IS NOT NULL` silently
         dropped pools that had no reserve reading at all (manifest pools), so
         they vanished from every count on the page.
      2. `LIMIT limit * 4` on the candidate rows meant the ranked list was drawn
         from an arbitrary subset, so the count of rejections was really "of the
         first N by reserve" and not "of the census".
      3. The ranked list was capped at `limit` with no record that it had been
         cut, so 163 eligible pools were reported as 16 with no explanation.

    Now every pool is classified into exactly one bucket, and all four buckets
    are returned so the page can print them and have them sum.
    """
    total = connection.execute("SELECT COUNT(*) AS c FROM pools").fetchone()["c"]

    rows = connection.execute(
        "SELECT * FROM pools ORDER BY COALESCE(reserve_usd, 0) ASC"
    ).fetchall()

    no_data = [r for r in rows if r["reserve_usd"] is None and r["peak_reserve_usd"] is None]
    scored = [r for r in rows if not (r["reserve_usd"] is None and r["peak_reserve_usd"] is None)]

    verdicts = [signals.evaluate(row) for row in scored]
    rankable_all = [v for v in verdicts if v.status != "unproven"]
    unproven = len(verdicts) - len(rankable_all)

    rankable_all.sort(key=lambda v: v.coffin_score, reverse=True)
    ranked = [v for v in rankable_all if v.coffin_score >= POOL_SCORE_FLOOR]
    below_floor = len(rankable_all) - len(ranked)
    shown = ranked[:limit]

    counts = {
        "censused": total,
        "no_reserve_data": len(no_data),
        "no_reserve_names": sorted({r["name"] for r in no_data}),
        "unproven": unproven,
        "rankable": len(rankable_all),
        "below_floor": below_floor,
        "floor": POOL_SCORE_FLOOR,
        "shown": len(shown),
        "truncated": len(ranked) - len(shown),
        "limit": limit,
    }

    assert (
        counts["no_reserve_data"] + counts["unproven"] + counts["rankable"] == total
    ), f"pool census does not reconcile: {counts}"
    assert (
        counts["shown"] + counts["truncated"] + counts["below_floor"] + counts["unproven"]
        + counts["no_reserve_data"] == total
    ), f"pool display does not reconcile: {counts}"

    return [v.as_dict() for v in shown], counts


def observation_window(connection) -> tuple[float, float, int, float]:
    """Return (sampled span h, largest recent hole h, sample count, median cadence h).

    Elapsed time is not observation time. A crawler that ran at 17:56 and again at
    00:34 has been running six hours and observed nothing for five of them, and the
    drain component cannot tell the difference because both snapshots look adjacent.
    Publication therefore measures the *sampled* span and the holes in it, so a page
    that says "1.2 hours of observation" is describing snapshots that actually exist
    rather than the clock.

    The hole reported is the worst *recent* one, not the worst ever. A single outage
    in the first hours would otherwise be frozen into the page forever, and a cron
    that has been running perfectly for a week would still be advertising a gap it
    already fixed. Recency is what a reader wants to know: is the series dense now.
    """
    instants = [
        row["taken_at"]
        for row in connection.execute(
            "SELECT DISTINCT taken_at FROM snapshots ORDER BY taken_at"
        )
    ]
    if len(instants) < 2:
        return 0.0, 0.0, len(instants), 0.0

    gaps = [
        (instants[i + 1] - instants[i]) / 3600.0
        for i in range(len(instants) - 1)
    ]
    span = round((instants[-1] - instants[0]) / 3600.0, 2)
    recent = gaps[-RECENT_HOLES:]
    return span, round(max(recent), 2), len(instants), round(median(gaps), 2)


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
    pool_census: dict = {}
    observation_hours = 0
    observation_gap_hours = 0.0
    observation_samples = 0
    observation_cadence_hours = 0.0
    today_counts = {}

    if DB.exists():
        with store.session(DB) as connection:
            connection_counts = store.counts(connection)
            pools, pool_census = pool_rows(connection)
            if pools:
                (
                    observation_hours,
                    observation_gap_hours,
                    observation_samples,
                    observation_cadence_hours,
                ) = observation_window(connection)

    now = int(time.time())
    # Indeks koin ringkas untuk fitur interaktif (sertifikat, explorer, ticker).
    # Dipisah dari data.json supaya digest halaman tidak berubah oleh ukurannya.
    coins_index = []
    for c in coins:
        # "Umur" = tahun kemunculan harga tertua di catatan CoinGecko
        # (min dari tanggal ATH/ATL), karena genesis_date cuma ada untuk
        # segelintir koin.
        dates = [d[:4] for d in (c.get("atl_date"), c.get("ath_date")) if d and d[:4].isdigit()]
        coins_index.append({
            "id": c.get("id"), "s": c.get("symbol") or "", "n": c.get("name") or "",
            "r": c.get("market_cap_rank"), "p": c.get("current_price"),
            "y": c.get("price_change_percentage_1y_in_currency"),
            "ath": c.get("ath"), "ad": c.get("ath_change_percentage"),
            "cap": c.get("market_cap"),
            "g": int(min(dates)) if dates else None,
        })
    coins_index.sort(key=lambda c: (c["r"] is None, c["r"] or 1 << 30))
    (WEB / "coins.json").write_text(json.dumps(coins_index, separators=(",", ":")))

    # Provenansi anchor terakhir: bukti yang sudah dibroadcast, bukan klaim.
    anchor_note = None
    if DB.exists():
        with store.session(DB) as connection:
            anchor_note = store.latest_anchor(connection)

    payload = {
        "built_at": now,
        "built_at_iso": datetime.fromtimestamp(now, timezone.utc).isoformat(),
        "survival": report,
        "pools": pools,
        "pool_census": pool_census,
        "observation_hours": observation_hours,
        "observation_gap_hours": observation_gap_hours,
        "observation_samples": observation_samples,
        "observation_cadence_hours": observation_cadence_hours,
        "history_cap_days": HISTORY_CAP_DAYS,
        "censused": connection_counts,
        "anchor": anchor_note,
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
        if key not in ("built_at", "built_at_iso", "censused", "anchor")
    })
    payload["digest"] = digest

    WEB.mkdir(parents=True, exist_ok=True)
    # String kanonik yang persis di-hash, supaya browser bisa menghitung ulang
    # SHA-256 atas teks yang sama (bukan hasil parse ulang yang bisa beda format).
    canonical = json.dumps(
        {
            key: value
            for key, value in payload.items()
            if key not in ("built_at", "built_at_iso", "censused", "anchor", "digest")
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    (WEB / "canonical.json").write_text(canonical)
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
