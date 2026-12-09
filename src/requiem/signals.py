"""Liquidity-drain signals: the shape of a pool dying, measured before it dies.

Why liquidity and not price. Price on a thin pool is whatever the last trade
said; a token can print a +400% candle with $11 of liquidity behind it. Liquidity
is the thing that actually leaves first when a team walks away, and it is
directly observable through `reserve_in_usd` plus the buy/sell split. So the
signal here is about the water level, never about the wave.

Two honest constraints shape everything below:

  1. We only know what we have observed. `history_days` is the width of OUR
     observation window, not the pool's age. A pool five days old cannot produce
     a 30-day trend, and the code refuses to pretend otherwise.
  2. A dead pool and a quiet pool look identical for a while. The score is
     therefore a probability-flavoured rank, not a verdict, and every number
     that contributes to it is reported alongside it so a reader can disagree
     with the arithmetic instead of having to trust it.
"""

from __future__ import annotations

import math
import statistics
import time
from dataclasses import dataclass, field, asdict
from typing import Any, Iterable, Sequence

# Thresholds are stated once, here, and printed in every report so a reader can
# audit the judgement instead of taking it on faith.
DRAIN_ALERT = 0.60      # 60% of peak liquidity gone
DRAIN_DEAD = 0.95       # 95% gone: functionally a corpse
DUST_USD = 500.0        # below this, "liquidity" is a rounding error
QUIET_HOURS = 24 * 3    # no trades for three days

# A pool that has only ever held dust has nothing to drain. Scoring it produces a
# perfect "drain risk" reading from no evidence at all — the first run of this
# project ranked pools holding $0.0000005 above genuinely dying ones. These two
# gates exist because a number computed from absence is worse than no number.
MIN_OBSERVATION_HOURS = 6.0
MIN_PEAK_USD = DUST_USD

WEIGHTS = {
    "drain": 0.42,       # how much of the peak is gone
    "velocity": 0.22,    # how fast it went
    "silence": 0.20,     # how long since a real trade
    "dust": 0.16,        # absolute liquidity left
}


@dataclass
class Verdict:
    address: str
    name: str | None
    status: str
    coffin_score: float
    components: dict[str, float]
    drain_pct: float | None
    peak_reserve_usd: float | None
    reserve_usd: float | None
    reserve_corrupt: bool
    observed_days: float
    history_days: float | None
    oldest_candle_at: int | None
    silent_hours: float | None
    tx_h24: int | None
    dex: str | None = None
    price_drawdown: float | None = None
    zero_volume_days: int | None = None
    candle_count: int | None = None
    reasons: list[str] = field(default_factory=list)
    caveats: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def _clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, value))


def _component_drain(drain_pct: float | None) -> float:
    if drain_pct is None:
        return 0.0
    # 0% gone -> 0, 95% gone -> 1. Clamped so a wipeout cannot exceed 1.
    return _clamp(drain_pct / DRAIN_DEAD)


def _component_velocity(drain_pct: float | None, observed_days: float) -> float:
    """How fast the water left.

    A pool that lost 40% over four months is different from one that lost 40% in
    a day. Second-per-percent is the honest unit, but it divides by an
    observation window we control, so the window is floored at one day and the
    result is capped rather than allowed to explode on a single snapshot.
    """
    if drain_pct is None or observed_days <= 0:
        return 0.0
    if drain_pct <= 0.02:
        return 0.0
    days = max(observed_days, 1.0)
    per_day = drain_pct / days
    # 10%/day is a stampede -> 1.0
    return _clamp(per_day / 0.10)


def _component_silence(silent_hours: float | None) -> float:
    if silent_hours is None:
        return 0.0
    return _clamp(silent_hours / (QUIET_HOURS * 2))


def _component_dust(reserve_usd: float | None) -> float:
    if reserve_usd is None:
        return 0.0
    if reserve_usd <= 0:
        return 1.0
    # log scale: $0 -> 1, $500 -> 0.5, $1M -> 0
    if reserve_usd >= 1_000_000:
        return 0.0
    return _clamp(1.0 - math.log10(reserve_usd + 1) / math.log10(1_000_000))


def evaluate(pool_row: Any, snapshots: Sequence[Any] | None = None,
             oldest_candle_at: int | None = None, now: int | None = None) -> Verdict:
    """Score one pool from its latest row plus (optionally) its snapshot trail."""
    now = now or int(time.time())
    get = (lambda k, d=None: pool_row[k] if k in pool_row.keys() else d) if hasattr(pool_row, "keys") else (lambda k, d=None: pool_row.get(k, d))

    reserve = get("reserve_usd")
    corrupt = bool(get("reserve_corrupt", 0))
    peak = get("peak_reserve_usd")
    first_seen = int(get("first_seen") or now)
    last_seen = int(get("last_seen") or now)
    observed_days = max((now - first_seen) / 86400.0, 0.0)

    drain_pct: float | None = None
    if reserve is not None and peak not in (None, 0):
        drain_pct = _clamp(1.0 - (reserve / peak), 0.0, 1.0)

    # Silence is measured from the latest trade evidence we have, not from
    # last_seen: we can observe a pool and still see that nothing traded.
    trades = get("tx_h24")
    last_trade_at = get("last_trade_at")
    silent_hours: float | None = None
    if (trades == 0 or trades is None) and last_trade_at:
        silent_hours = (now - int(last_trade_at)) / 3600.0

    history_days = None
    # Prefer the explicit argument, then the value already persisted on the row.
    # Reading the column matters: build_site ranks straight out of SQLite and has
    # no candle fetch of its own, so ignoring the column made every pool look
    # unevidenced there while the same row scored correctly elsewhere.
    if oldest_candle_at is None:
        oldest_candle_at = get("oldest_candle_at")
    if oldest_candle_at:
        history_days = max((now - int(oldest_candle_at)) / 86400.0, 0.0)
    elif get("history_days") is not None:
        history_days = float(get("history_days"))

    components = {
        "drain": _component_drain(drain_pct) * WEIGHTS["drain"],
        "velocity": _component_velocity(drain_pct, observed_days) * WEIGHTS["velocity"],
        "silence": _component_silence(silent_hours) * WEIGHTS["silence"],
        "dust": _component_dust(reserve) * WEIGHTS["dust"],
    }
    score = round(sum(components.values()), 4)

    # Candle-derived evidence, scored separately from the liquidity trail.
    # Two snapshots an hour apart cannot show a drain; 183 daily candles can show
    # a price collapse and a year of zero-volume sessions. That is real evidence
    # and it belongs in the score, but it is kept in its own field so nobody
    # mistakes "price fell" for "liquidity left".
    drawdown = get("price_drawdown")
    zero_days = get("zero_volume_days")
    candle_count = get("candle_count")
    collapse = 0.0
    if drawdown is not None:
        # 90% drawdown saturates; below 20% is ordinary noise in this market.
        collapse = _clamp((float(drawdown) - 0.20) / 0.70)
    dead_sessions = 0.0
    if candle_count and zero_days is not None and candle_count > 0:
        dead_sessions = _clamp(float(zero_days) / float(candle_count) * 2.0)

    history_score = round(collapse * 0.6 + dead_sessions * 0.4, 4)

    # Eligibility gates. Without these, a pool that appeared twenty minutes ago
    # holding dust scores as maximally distressed, which is arithmetic without
    # evidence. Such a pool is reported as "unproven" and kept out of rankings.
    #
    # The window that matters is the CANDLE history, not our own uptime. A pool
    # whose candles reach back 182 days is well evidenced even if the crawler
    # met it an hour ago; gating on our uptime rejected 220 of 220 pools on the
    # first honest run of this file, which is a bug, not caution.
    evidence_days = max(observed_days, history_days or 0.0)
    unproven: list[str] = []
    if evidence_days * 24.0 < MIN_OBSERVATION_HOURS:
        unproven.append(
            f"only {evidence_days*24:.1f}h of price history; need {MIN_OBSERVATION_HOURS:.0f}h"
        )
    if peak is None or peak < MIN_PEAK_USD:
        unproven.append(
            f"never held more than ${peak or 0:,.2f}; nothing to drain"
        )
    if corrupt:
        unproven.append("liquidity figure is numerically corrupt upstream")

    if unproven:
        status = "unproven"
    elif reserve is not None and reserve < DUST_USD and (drain_pct or 0) >= DRAIN_DEAD:
        status = "dead"
    elif (drain_pct or 0) >= DRAIN_ALERT or score >= 0.55:
        status = "dying"
    elif history_score >= 0.45:
        # Liquidity is healthy and the pool still trades, but the token has lost
        # most of its value. Calling this "alive" hides the thing worth knowing:
        # the water is fine, the price is not. Those are separate deaths and the
        # page exists to say so.
        status = "wounded"
    else:
        status = "alive"

    # The published score is the worse of the two readings. Liquidity leaving and
    # price collapsing are different deaths, and a pool that did either deserves
    # to rank above one that did neither.
    score = round(max(score, history_score), 4)

    reasons: list[str] = []
    caveats: list[str] = []

    if drain_pct is not None and drain_pct > 0.02:
        reasons.append(f"liquidity down {drain_pct*100:.1f}% from peak ${peak:,.0f}")
    if drawdown is not None and drawdown >= 0.50:
        reasons.append(f"price down {drawdown*100:.0f}% from its high on the daily candles")
    if dead_sessions >= 0.5:
        reasons.append(f"{int(zero_days)} of {int(candle_count)} sessions had zero volume")
    if silent_hours is not None and silent_hours >= QUIET_HOURS:
        reasons.append(f"no trade for {silent_hours/24:.1f} days")
    if reserve is not None and reserve < DUST_USD:
        reasons.append(f"only ${reserve:,.2f} of liquidity left")

    if corrupt:
        caveats.append("reserve figure is numerically corrupt upstream; excluded from stats")
    if observed_days < 7:
        caveats.append(f"only {observed_days:.1f} days of observation; trend is weak")
    if history_days is not None and history_days < 30:
        caveats.append(f"candles only reach back {history_days:.1f} days")
    if drain_pct is not None and peak and peak < DUST_USD:
        caveats.append("peak was never above dust; drain ratio is noisy")
    for note in unproven:
        caveats.append(f"not ranked: {note}")

    return Verdict(
        address=get("address"),
        name=get("name"),
        status=status,
        coffin_score=score,
        components={k: round(v, 4) for k, v in components.items()},
        drain_pct=None if drain_pct is None else round(drain_pct, 4),
        peak_reserve_usd=peak,
        reserve_usd=reserve,
        reserve_corrupt=corrupt,
        observed_days=round(observed_days, 2),
        history_days=None if history_days is None else round(history_days, 2),
        oldest_candle_at=oldest_candle_at,
        silent_hours=None if silent_hours is None else round(silent_hours, 1),
        tx_h24=trades,
        dex=get("dex"),
        price_drawdown=None if drawdown is None else round(float(drawdown), 4),
        zero_volume_days=None if zero_days is None else int(zero_days),
        candle_count=None if candle_count is None else int(candle_count),
        reasons=reasons,
        caveats=caveats,
    )


def cohort_survival(rows: Iterable[Any], now: int | None = None) -> dict[str, Any]:
    """Survival by observation age.

    Deliberately NOT called "survival by token age": we cannot know true age,
    because a big share of pools report a migration date as their birthday. So
    the cohort axis is our own observation window, and the label says so. This is
    the one number in the project that must never be dressed up as more than it
    is.
    """
    now = now or int(time.time())
    buckets = {"<1d": [], "1-7d": [], "7-30d": [], ">30d": []}

    for row in rows:
        get = (lambda k, d=None: row[k] if k in row.keys() else d) if hasattr(row, "keys") else (lambda k, d=None: row.get(k, d))
        age = (now - int(get("first_seen") or now)) / 86400.0
        if age < 1:
            buckets["<1d"].append(row)
        elif age < 7:
            buckets["1-7d"].append(row)
        elif age < 30:
            buckets["7-30d"].append(row)
        else:
            buckets[">30d"].append(row)

    out: dict[str, Any] = {}
    for label, members in buckets.items():
        if not members:
            out[label] = {"n": 0}
            continue
        dead = 0
        for row in members:
            verdict = evaluate(row, now=now)
            if verdict.status == "dead":
                dead += 1
        out[label] = {
            "n": len(members),
            "dead": dead,
            "survival": round(1.0 - dead / len(members), 4),
        }
    return out


def median_or_none(values: Sequence[float]) -> float | None:
    clean = [v for v in values if v is not None]
    return round(statistics.median(clean), 2) if clean else None
