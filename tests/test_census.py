"""Tests for the pool census on the site.

These exist because the published page said "220 pools censused, 201 rejected,
16 ranked" and a reader who did the subtraction got 19. The gap was three pools
that had no reserve reading at all and were dropped by a WHERE clause without
being counted anywhere. A number on a page that does not reconcile is worse than
no number, because it looks checkable and is not.

The second bug these lock down is subtler: the ranking was capped at 60 rows
without recording that it had been cut, so 163 eligible pools were reported as
16. Every pool now lands in exactly one bucket and the buckets sum to the census.
"""

from __future__ import annotations

import importlib
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from requiem import store  # noqa: E402


def insert_pool(connection, address, name, reserve, peak=None,
                history_days=182.0, drawdown=0.0, candle_count=183,
                tx_h24=500):
    """Insert one pool row directly, bypassing the crawler's upsert helper."""
    connection.execute(
        """
        INSERT INTO pools (
            address, dex, name, first_seen, last_seen,
            reserve_usd, reserve_corrupt, peak_reserve_usd,
            tx_h24, history_days, price_drawdown, zero_volume_days, candle_count
        ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
        """,
        (address, "orca", name, 0, 0,
         reserve, 0, peak if peak is not None else reserve,
         tx_h24, history_days, drawdown, 0, candle_count),
    )
    connection.commit()


@pytest.fixture
def build_site():
    return importlib.import_module("build_site")


@pytest.fixture
def conn(tmp_path):
    with store.session(tmp_path / "requiem.db") as connection:
        yield connection


def test_pool_with_no_reserve_is_counted_not_dropped(build_site, conn):
    """A pool with no reserve reading must still be accounted for.

    This is the exact case that left the page's arithmetic short by three:
    `WHERE reserve_usd IS NOT NULL OR peak_reserve_usd IS NOT NULL` filtered
    them out before anything could count them.
    """
    insert_pool(conn, "A", "LIQUID / SOL", 5_000_000.0)
    insert_pool(conn, "B", "CASH / USDC", None, peak=None)

    _, counts = build_site.pool_rows(conn)

    assert counts["censused"] == 2
    assert counts["no_reserve_data"] == 1
    assert counts["no_reserve_names"] == ["CASH / USDC"]


def test_buckets_are_exhaustive_and_sum_to_the_census(build_site, conn):
    """Every pool lands in exactly one bucket, and the buckets sum."""
    insert_pool(conn, "A", "LIQUID / SOL", 5_000_000.0, drawdown=0.75)
    insert_pool(conn, "B", "MID / SOL", 30_000.0, drawdown=0.30)
    insert_pool(conn, "C", "DUST / SOL", 40.0, peak=41.0)
    insert_pool(conn, "D", "NODATA / USDC", None, peak=None)

    _, counts = build_site.pool_rows(conn)

    parts = (counts["shown"] + counts["truncated"] + counts["below_floor"]
             + counts["unproven"] + counts["no_reserve_data"])
    assert parts == counts["censused"] == 4


def test_floor_sits_above_the_dust_only_band(build_site):
    """0.076-0.084 is where the size term is the only lit component."""
    assert 0.084 < build_site.POOL_SCORE_FLOOR <= 0.16


def test_no_dust_only_pool_is_ever_ranked(build_site):
    """A pool whose only lit component is `dust` must never be published.

    There are two independent gates and this test exists because a first version
    only checked the second. A pool under $500 peak is rejected as unproven ("never
    held more than $500; nothing to drain") before the score is even consulted. A
    pool that did hold real money but is now dust necessarily has a large drain
    ratio, so `drain` lights up and it is no longer dust-only. Between them the two
    gates mean no dust-only pool can reach the table, which is what the sweep below
    asserts across the whole reserve range rather than at one hand-picked value.
    """
    sys.path.insert(0, str(ROOT / "src"))
    from requiem import signals

    published = []
    for reserve in (1.0, 40.0, 177.0, 499.0, 500.0, 900.0, 1500.0, 2000.0):
        verdict = signals.evaluate({
            "address": "X", "name": "TINY / SOL", "reserve_usd": reserve,
            "peak_reserve_usd": reserve, "reserve_corrupt": 0, "first_seen": 0,
            "last_seen": 0, "tx_h24": 500, "last_trade_at": None,
            "oldest_candle_at": None, "history_days": 182.0,
            "price_drawdown": 0.0, "zero_volume_days": 0, "candle_count": 183,
        })
        lit = {k for k, v in verdict.components.items() if v > 0}
        if lit == {"dust"}:
            rankable = (verdict.status != "unproven"
                        and verdict.coffin_score >= build_site.POOL_SCORE_FLOOR)
            if rankable:
                published.append((reserve, verdict.coffin_score))

    assert not published, f"dust-only pools would be published: {published}"


def test_large_pool_with_big_drawdown_outranks_dust(build_site, conn):
    """Price collapse must beat smallness, or the ranking is upside down."""
    insert_pool(conn, "A", "LIQUID / SOL", 5_000_000.0, drawdown=0.75)
    insert_pool(conn, "B", "DUST / SOL", 40.0, peak=41.0)

    ranked, counts = build_site.pool_rows(conn)

    assert counts["shown"] >= 1
    assert ranked[0]["name"] == "LIQUID / SOL"


def test_observation_span_ignores_the_gap_between_runs(build_site, conn):
    """Elapsed wall-clock time must not be reported as observation time.

    The crawler ran at 17:56, twice around 19:00, then not again until 00:34. The
    page used to derive observation_hours from MAX(last_seen) - MIN(first_seen) and
    announced six hours of observation from four snapshots with a five-hour hole in
    the middle. That number is load-bearing: it is the reason the page tells readers
    the drain component reads zero, so if it is wrong the caveat is wrong too.
    """
    instants = [0, 3360, 4320, 23880]  # 17:56, 18:52, 19:08, 00:34
    insert_pool(conn, "A", "A / SOL", 1000.0, drawdown=0.5)
    for instant in instants:
        conn.execute(
            "INSERT INTO snapshots (address, taken_at, reserve_usd, price_usd,"
            " vol_h24, tx_h24, status) VALUES (?,?,?,?,?,?,?)",
            ("A", instant, 1000.0, 1.0, 0.0, 5, "alive"),
        )
    conn.commit()

    span, gap, samples, cadence = build_site.observation_window(conn)

    assert samples == len(instants)
    assert gap == pytest.approx(5.43, abs=0.01)   # 19560s between 19:08 and 00:34
    assert span == pytest.approx(6.63, abs=0.01)  # 23880s from 17:56 to 00:34
    # The hole must be reported separately, because a span with a hole in it is
    # not a series and must never be described as one.
    assert gap < span
    # Median cadence is smaller than the worst hole, which is the whole point:
    # one outage must not be allowed to describe the whole series.
    assert cadence < gap


def test_a_repaired_outage_stops_being_advertised(build_site, conn):
    """An old gap must not haunt the page after a dense crawl fixes it.

    The first version of this function reported the largest gap *ever*, so one
    outage in the first hours was frozen into the page permanently: a cron running
    perfectly for a week would still tell readers the series had five-hour holes.
    Recency is the honest measure, so only the most recent gaps are considered.
    """
    insert_pool(conn, "A", "A / SOL", 1000.0, drawdown=0.5)
    # One bad outage, then a dense tail of 40 samples 15 minutes apart.
    instants = [0, 19560] + list(range(19600, 19600 + 40 * 900, 900))
    for instant in instants:
        conn.execute(
            "INSERT INTO snapshots (address, taken_at, reserve_usd, price_usd,"
            " vol_h24, tx_h24, status) VALUES (?,?,?,?,?,?,?)",
            ("A", instant, 1000.0, 1.0, 0.0, 5, "alive"),
        )
    conn.commit()

    _, gap, _, cadence = build_site.observation_window(conn)

    # The old outage was ~5.4 hours; the recent tail is 0.25 hours apart.
    assert gap == pytest.approx(0.25, abs=0.01), "stale outage still reported"
    assert cadence == pytest.approx(0.25, abs=0.01)


def test_single_snapshot_reports_no_span(build_site, conn):
    """One snapshot is not one hour of observation, it is one sample."""
    insert_pool(conn, "A", "A / SOL", 1000.0, drawdown=0.5)
    conn.execute(
        "INSERT INTO snapshots (address, taken_at, reserve_usd, price_usd,"
        " vol_h24, tx_h24, status) VALUES (?,?,?,?,?,?,?)",
        ("A", 1000, 1000.0, 1.0, 0.0, 5, "alive"),
    )
    conn.commit()

    span, gap, samples, cadence = build_site.observation_window(conn)

    assert samples == 1
    assert span == 0.0
    assert gap == 0.0
    assert cadence == 0.0


# A real GeckoTerminal payload, trimmed. Price carries enough digits that two
# distinct reads never collide, so equality here means the same response.
def pool_payload(address="A", reserve="1000.5", price="0.000012345678901234",
                 vol="662.3977314608", buys=4, sells=3):
    return {
        "attributes": {
            "address": address,
            "reserve_in_usd": reserve,
            "base_token_price_usd": price,
            "fdv_usd": "5000000.0",
            "market_cap_usd": "4000000.0",
            "pool_created_at": "2026-11-01T00:00:00Z",
            "volume_usd": {"h24": vol},
            "transactions": {"h24": {"buys": buys, "sells": sells}},
        },
        "relationships": {
            "base_token": {"data": {"id": "solana_" + address}},
            "quote_token": {"data": {"id": "solana_SO11111111111111111111111111111111111111112"}},
            "dex": {"data": {"id": "orca"}},
        },
    }


def test_identical_payload_does_not_create_a_second_snapshot(conn):
    """Replaying the HTTP cache must not be recorded as a fresh measurement.

    The crawler serves from its file cache inside the TTL window, so two runs a
    minute apart hand `record_pool` the same bytes. Storing both produced two
    observation instants 59 seconds apart with zero differing rows, and the page
    then published a cadence that described the cache rather than the market.
    """
    store.record_pool(conn, pool_payload(), now=1_000)
    store.record_pool(conn, pool_payload(), now=1_059)
    conn.commit()

    instants = [r[0] for r in conn.execute("SELECT taken_at FROM snapshots ORDER BY taken_at")]
    assert instants == [1_000], "cached payload was stored as a new observation"


def test_a_genuinely_changed_reading_is_still_recorded(conn):
    """Dedupe must not swallow real change: one field moving is enough."""
    store.record_pool(conn, pool_payload(reserve="1000.5"), now=1_000)
    store.record_pool(conn, pool_payload(reserve="980.25"), now=1_059)
    store.record_pool(conn, pool_payload(reserve="980.25", buys=5), now=1_120)
    conn.commit()

    instants = [r[0] for r in conn.execute("SELECT taken_at FROM snapshots ORDER BY taken_at")]
    assert instants == [1_000, 1_059, 1_120]


def test_observation_span_ignores_cached_replays(build_site, conn):
    """The published cadence must come from real reads, end to end."""
    store.record_pool(conn, pool_payload(), now=2_000)
    store.record_pool(conn, pool_payload(), now=2_030)          # cache replay
    store.record_pool(conn, pool_payload(reserve="999.0"), now=3_600)
    conn.commit()

    span, gap, samples, cadence = build_site.observation_window(conn)

    assert samples == 2, "cached replay counted as an observation"
    assert span == pytest.approx(1600 / 3600, abs=0.01)
    assert cadence == pytest.approx(1600 / 3600, abs=0.01)
