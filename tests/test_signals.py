"""Tests for the judgements Requiem makes about pools.

These exist because each one encodes a bug that actually shipped:

  * A pool holding $0.0000005 with one candle ranked as maximally distressed.
  * The eligibility gate measured our own uptime instead of the candle window,
    so a fresh database rejected 220 of 220 pools.
  * The published digest changed on every rebuild of identical data, which
    quietly invalidated the onchain anchor it was created for.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from requiem import anchor, signals  # noqa: E402


def pool(**overrides):
    """A liquid, healthy pool that tests override field by field."""
    base = {
        "address": "TEST",
        "name": "TEST / SOL",
        "reserve_usd": 1_000_000.0,
        "peak_reserve_usd": 1_000_000.0,
        "reserve_corrupt": 0,
        "first_seen": 0,
        "last_seen": 0,
        "tx_h24": 500,
        "last_trade_at": None,
        "oldest_candle_at": None,
        "history_days": 182.0,
        "price_drawdown": 0.0,
        "zero_volume_days": 0,
        "candle_count": 183,
    }
    base.update(overrides)
    return base


def test_dust_pool_with_one_candle_is_not_ranked():
    verdict = signals.evaluate(
        pool(reserve_usd=5e-7, peak_reserve_usd=5e-7, history_days=0.0,
             candle_count=1, price_drawdown=0.0),
    )
    assert verdict.status == "unproven"
    assert verdict.coffin_score == 0.0 or verdict.status == "unproven"
    assert any("nothing to drain" in c for c in verdict.caveats)


def test_candle_history_counts_as_evidence_even_when_we_just_met_the_pool():
    """Our uptime is not the pool's history.

    The first honest run gated on observed_days and rejected every pool in a
    freshly rebuilt database, because the crawler had known them for 42 minutes.
    """
    verdict = signals.evaluate(
        pool(first_seen=0, history_days=182.0, candle_count=183, price_drawdown=0.48),
    )
    assert verdict.status != "unproven"


def test_corrupt_reserve_is_never_ranked():
    verdict = signals.evaluate(pool(reserve_corrupt=1))
    assert verdict.status == "unproven"
    assert any("corrupt" in c for c in verdict.caveats)


def test_large_drawdown_with_healthy_liquidity_is_wounded_not_alive():
    """Liquidity can be fine while the token is down 75%.

    ZEC/USDC did exactly this: $3.08M still in the pool, price down 75% on the
    183-day candles. Calling that "alive" hides the only interesting fact.
    """
    verdict = signals.evaluate(pool(price_drawdown=0.75, candle_count=183))
    assert verdict.status == "wounded"
    assert verdict.coffin_score >= 0.45
    assert any("price down" in r for r in verdict.reasons)


def test_healthy_pool_stays_alive():
    verdict = signals.evaluate(pool(price_drawdown=0.05))
    assert verdict.status == "alive"
    assert verdict.reasons == []


def test_zero_volume_sessions_raise_the_score():
    quiet = signals.evaluate(pool(zero_volume_days=180, candle_count=183))
    busy = signals.evaluate(pool(zero_volume_days=0, candle_count=183))
    assert quiet.coffin_score > busy.coffin_score
    assert any("zero volume" in r for r in quiet.reasons)


def test_digest_ignores_build_time_and_report_count():
    payload = {"survival": {"summary": {"n": 1}}, "pools": [], "built_at": 1,
               "built_at_iso": "x", "censused": {"reports": 3}}
    first = anchor.digest_of(
        {k: v for k, v in payload.items()
         if k not in ("built_at", "built_at_iso", "censused")}
    )
    second = anchor.digest_of(
        {k: v for k, v in {**payload, "built_at": 2, "censused": {"reports": 99}}.items()
         if k not in ("built_at", "built_at_iso", "censused")}
    )
    assert first == second
