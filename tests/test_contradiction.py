"""Tests for the upstream-contradiction guard.

GeckoTerminal served ACR / SOL with reserve_in_usd of 0.0061 alongside 86,806
swaps and 2,029 distinct buyers in 24 hours. Read literally, that is a pool that
lost 100% of its liquidity in one interval, and the score ranked it first on the
page with status "dead". A pool holding four cents cannot clear eighty-six
thousand trades, so the figure is broken rather than dramatic — and a page whose
argument is "trust this measurement" must not lead with a measurement that
cannot be true.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from requiem import store  # noqa: E402


def gecko_pool(reserve, buys=0, sells=0):
    """Minimal GeckoTerminal pool payload with the fields store reads."""
    return {
        "id": "solana_abc",
        "type": "pool",
        "attributes": {
            "name": "TEST / SOL",
            "address": "abc",
            "reserve_in_usd": str(reserve),
            "base_token_price_usd": "0.01",
            "fdv_usd": "1000",
            "market_cap_usd": "1000",
            "pool_created_at": "2026-01-01T00:00:00Z",
            "transactions": {"h24": {"buys": buys, "sells": sells}},
            "volume_usd": {"h24": "500"},
        },
        "relationships": {
            "base_token": {"data": {"id": "solana_tok1"}},
            "quote_token": {"data": {"id": "solana_tok2"}},
            "dex": {"data": {"id": "pumpswap"}},
        },
    }


def corrupt_flag(connection, payload):
    """Record the pool, then read back what the crawler actually stored."""
    store.record_pool(connection, payload)
    row = connection.execute(
        "SELECT reserve_corrupt FROM pools WHERE address = ?", ("abc",)
    ).fetchone()
    return row["reserve_corrupt"]


@pytest.fixture
def conn(tmp_path):
    with store.session(tmp_path / "requiem.db") as connection:
        yield connection


def test_four_cents_cannot_clear_eighty_six_thousand_swaps(conn):
    """The exact ACR case must be flagged corrupt, not ranked as a total collapse."""
    flag = corrupt_flag(conn, gecko_pool(0.0061, buys=60098, sells=26708))
    assert flag == 1


def test_a_big_drawdown_that_still_trades_is_not_flagged(conn):
    """A real collapse keeps its evidence: $3M after a fall still trades fine."""
    flag = corrupt_flag(conn, gecko_pool(3_000_000.0, buys=5000, sells=4500))
    assert flag == 0


def test_the_guard_scales_with_activity_not_one_dollar_figure(conn):
    """A flat threshold would either miss broken rows or convict honest ones."""
    assert corrupt_flag(conn, gecko_pool(5.0, buys=50_000, sells=50_000)) == 1
    assert corrupt_flag(conn, gecko_pool(50_000.0, buys=50_000, sells=50_000)) == 0


def test_a_quiet_dead_pool_is_not_swept_up(conn):
    """A genuinely empty pool has no activity to contradict its emptiness.

    This matters because the guard must not make dead pools unreportable: silence
    plus emptiness is the honest picture of a pool that died, and only a live
    trade count beside an impossible balance is evidence of a broken feed.
    """
    assert corrupt_flag(conn, gecko_pool(5.0, buys=0, sells=0)) == 0


def test_corrupt_rows_are_routed_to_unproven(conn):
    """A corrupt reserve must never be published as a collapse."""
    store.record_pool(conn, gecko_pool(0.0061, buys=60098, sells=26708))
    row = conn.execute("SELECT * FROM pools WHERE address = ?", ("abc",)).fetchone()

    from requiem import signals

    verdict = signals.evaluate(row)

    assert verdict.status == "unproven"
    assert any("corrupt" in r for r in verdict.caveats)
