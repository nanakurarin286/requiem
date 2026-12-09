"""The survivorship audit: what the listed universe actually did over one year.

The claim this module makes is narrow and checkable: among coins CoinGecko lists
today, a large share have lost almost everything over the last twelve months.
Every number is computed from `price_change_percentage_1y_in_currency`, a field
CoinGecko computes server-side, so the arithmetic here cannot be accused of
cherry-picking endpoints.

Three honesty rules are baked in:

  1. Coins with no 1-year figure are reported as `unknown`, never folded into a
     bucket where they would silently change a percentage.
  2. The denominator is stated everywhere. "Of 20,750 listed coins" is a very
     different sentence from "of coins that were around a year ago".
  3. The result is framed as what it is — an audit of survivors — not as a
     forecast, and not as evidence that any specific token will die.
"""

from __future__ import annotations

import json
import math
import statistics
from pathlib import Path
from typing import Any, Iterable

# Buckets are wide on purpose. A tight threshold invites an argument about
# whether -89.9% counts; a bucket does not.
BUCKETS = [
    ("down_100", lambda change: change <= -99.9),
    ("down_99", lambda change: -99.9 < change <= -99.0),
    ("down_95", lambda change: -99.0 < change <= -95.0),
    ("down_90", lambda change: -95.0 < change <= -90.0),
    ("down_75", lambda change: -90.0 < change <= -75.0),
    ("down_50", lambda change: -75.0 < change <= -50.0),
    ("down_25", lambda change: -50.0 < change <= -25.0),
    ("flat_25", lambda change: -25.0 < change < 25.0),
    ("up_100", lambda change: 25.0 <= change < 100.0),
    ("up_100_plus", lambda change: change >= 100.0),
]

LABELS = {
    "down_100": "essentially zero (-99.9% or worse)",
    "down_99": "-99.9% to -99%",
    "down_95": "-99% to -95%",
    "down_90": "-95% to -90%",
    "down_75": "-90% to -75%",
    "down_50": "-75% to -50%",
    "down_25": "-50% to -25%",
    "flat_25": "roughly flat (-25% to +25%)",
    "up_100": "+25% to +100%",
    "up_100_plus": "more than double",
}


def _change(row: dict) -> float | None:
    value = row.get("price_change_percentage_1y_in_currency")
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    # -100 exactly means "price is zero now"; anything past that is a formatting
    # artefact from a dust price and gets pinned, not dropped.
    return max(number, -100.0)


def load_universe(path: Path | str) -> list[dict]:
    payload = json.loads(Path(path).read_text())
    coins = payload.get("coins") if isinstance(payload, dict) else payload
    return coins if isinstance(coins, list) else []


def summarise(coins: Iterable[dict]) -> dict[str, Any]:
    rows = list(coins)
    known: list[dict] = []
    unknown = 0

    for row in rows:
        if _change(row) is None:
            unknown += 1
        else:
            known.append(row)

    changes = [_change(row) for row in known]
    changes = [c for c in changes if c is not None]

    buckets: dict[str, dict[str, Any]] = {}
    for key, predicate in BUCKETS:
        members = [c for c in changes if predicate(c)]
        buckets[key] = {
            "label": LABELS[key],
            "n": len(members),
            "share_of_known": round(len(members) / len(changes), 4) if changes else 0.0,
        }

    # The headline. "Lost more than half" is the sentence a person repeats.
    lost_over_half = sum(1 for c in changes if c <= -50.0)
    lost_over_ninety = sum(1 for c in changes if c <= -90.0)
    lost_everything = sum(1 for c in changes if c <= -99.9)
    doubled = sum(1 for c in changes if c >= 100.0)

    # Market-cap weighting matters because the median coin is a rounding error.
    # Both are reported: unweighted tells you about the population, weighted
    # tells you where the money is, and they disagree sharply.
    weighted_numerator = 0.0
    weighted_denominator = 0.0
    weighted_log_numerator = 0.0
    weighted_log_denominator = 0.0
    for row in known:
        cap = row.get("market_cap") or 0
        change = _change(row)
        if not cap or change is None:
            continue
        weighted_numerator += change * cap
        weighted_denominator += cap
        factor = max(1.0 + change / 100.0, 1e-9)
        weighted_log_numerator += math.log(factor) * cap
        weighted_log_denominator += cap

    return {
        "total_listed": len(rows),
        "with_1y_data": len(changes),
        "unknown_1y": unknown,
        "coverage": round(len(changes) / len(rows), 4) if rows else 0.0,
        "lost_over_half": {
            "n": lost_over_half,
            "share_of_known": round(lost_over_half / len(changes), 4) if changes else 0.0,
        },
        "lost_over_ninety": {
            "n": lost_over_ninety,
            "share_of_known": round(lost_over_ninety / len(changes), 4) if changes else 0.0,
        },
        "lost_everything": {
            "n": lost_everything,
            "share_of_known": round(lost_everything / len(changes), 4) if changes else 0.0,
        },
        "doubled_or_more": {
            "n": doubled,
            "share_of_known": round(doubled / len(changes), 4) if changes else 0.0,
        },
        "median_change_pct": round(statistics.median(changes), 2) if changes else None,
        "mean_change_pct": round(statistics.fmean(changes), 2) if changes else None,
        "geometric_mean_change_pct": geometric_mean(changes),
        "trimmed_mean_change_pct": trimmed_mean(changes),
        "outlier_note": (
            "The arithmetic mean is dominated by a handful of micro-cap coins "
            "that went from dust to something, so it is reported but not relied "
            "on. The median and the geometric mean are the honest summary."
        ),
        "market_cap_weighted_change_pct": (
            round(weighted_numerator / weighted_denominator, 2)
            if weighted_denominator
            else None
        ),
        # The naive cap-weighted mean is unusable on this data: a $58k micro-cap
        # with a 869-trillion-percent gain dominated the total and produced a
        # figure of 2.68 million percent. Cap-weighting a log return is the
        # correct fix — it asks "how did a dollar of market value fare", not
        # "what does the arithmetic mean of raw percentages say".
        "market_cap_weighted_log_change_pct": (
            round(
                (math.exp(weighted_log_numerator / weighted_log_denominator) - 1.0)
                * 100.0,
                2,
            )
            if weighted_log_denominator
            else None
        ),
        "buckets": buckets,
    }


def geometric_mean(changes: list[float]) -> float | None:
    """Geometric mean of total-return factors.

    This is the correct average for compounded returns, and it is the only one
    that cannot be dragged to absurdity by a single 100,000x micro-cap. A factor
    is floored at 0.0001 (a -99.99% loss) because log(0) is undefined and a coin
    that went to literal zero should contribute a wipeout, not an error.
    """
    factors = [max(1.0 + change / 100.0, 0.0001) for change in changes]
    if not factors:
        return None
    import math

    log_sum = sum(math.log(factor) for factor in factors)
    return round((math.exp(log_sum / len(factors)) - 1.0) * 100.0, 2)


def trimmed_mean(changes: list[float], proportion: float = 0.05) -> float | None:
    """Mean after dropping the extreme tails, which is what a reader expects."""
    if len(changes) < 20:
        return None
    ordered = sorted(changes)
    cut = int(len(ordered) * proportion)
    kept = ordered[cut : len(ordered) - cut]
    return round(statistics.fmean(kept), 2) if kept else None


def ladder_from_top(coins: list[dict], top_n: int = 50, step: int = 250) -> list[dict]:
    """Survival at successive market-cap ranks.

    The order of /coins/markets is market-cap descending, so slicing at fixed
    ranks gives "how did the coins at rank 1-50 do" versus "rank 1001-1250".
    This is the graph that makes the point without a caption: the further down
    the list you go, the more of the cohort is gone.
    """
    out: list[dict] = []
    index = 0

    # The first rung is the very top, which is smaller than a full page.
    head = coins[:top_n]
    if head:
        out.append(_rung(f"rank 1-{top_n}", head))
        index = top_n

    while index < len(coins):
        chunk = coins[index : index + step]
        if not chunk:
            break
        lo, hi = index + 1, index + len(chunk)
        out.append(_rung(f"rank {lo:,}-{hi:,}", chunk))
        index += step

    return out


def _rung(label: str, coins: list[dict]) -> dict[str, Any]:
    changes = [c for c in (_change(row) for row in coins) if c is not None]
    if not changes:
        return {"label": label, "n": len(coins), "with_1y_data": 0}
    return {
        "label": label,
        "n": len(coins),
        "with_1y_data": len(changes),
        "median_change_pct": round(statistics.median(changes), 2),
        "share_down_90": round(sum(1 for c in changes if c <= -90.0) / len(changes), 4),
        "share_up": round(sum(1 for c in changes if c > 0) / len(changes), 4),
    }


def concentration(coins: list[dict], top_n: int = 10) -> dict[str, Any]:
    """How much of the listed universe's market cap sits in the top names."""
    caps = []
    named = []
    for row in coins:
        cap = row.get("market_cap") or 0
        if cap:
            caps.append(float(cap))
            named.append((row.get("symbol") or "?", float(cap)))
    total = sum(caps)
    if not total:
        return {"total_market_cap_usd": 0, "top": []}
    named.sort(key=lambda pair: pair[1], reverse=True)
    top = named[:top_n]
    return {
        "total_market_cap_usd": round(total, 2),
        "coins_with_cap": len(caps),
        "top_share": round(sum(cap for _, cap in top) / total, 4),
        "top": [
            {"symbol": symbol, "market_cap_usd": round(cap, 2), "share": round(cap / total, 6)}
            for symbol, cap in top
        ],
    }


def build_report(coins: list[dict], source: str = "coingecko /coins/markets") -> dict[str, Any]:
    return {
        "kind": "survivorship",
        "source": source,
        "caveat": (
            "Survivors only. This audits coins CoinGecko still lists today and "
            "cannot see the ones that were delisted entirely, so real losses are "
            "worse than these figures, not better."
        ),
        "summary": summarise(coins),
        "ladder": ladder_from_top(coins),
        "concentration": concentration(coins),
    }


def to_markdown(report: dict[str, Any]) -> str:
    summary = report["summary"]
    lines = [
        "# Requiem — survivorship audit",
        "",
        f"Source: {report['source']}",
        "",
        f"> {report['caveat']}",
        "",
        "## The year in one line",
        "",
        f"- Listed coins measured: **{summary['total_listed']:,}**",
        f"- With a 1-year figure: **{summary['with_1y_data']:,}** "
        f"({summary['coverage']*100:.1f}% coverage)",
        f"- Lost more than half: **{summary['lost_over_half']['n']:,}** "
        f"({summary['lost_over_half']['share_of_known']*100:.1f}%)",
        f"- Lost 90% or more: **{summary['lost_over_ninety']['n']:,}** "
        f"({summary['lost_over_ninety']['share_of_known']*100:.1f}%)",
        f"- Essentially zero: **{summary['lost_everything']['n']:,}** "
        f"({summary['lost_everything']['share_of_known']*100:.1f}%)",
        f"- Doubled or more: **{summary['doubled_or_more']['n']:,}** "
        f"({summary['doubled_or_more']['share_of_known']*100:.1f}%)",
        f"- Median change: **{summary['median_change_pct']}%**",
        f"- Geometric mean change: **{summary['geometric_mean_change_pct']}%**",
        f"- 5% trimmed mean: **{summary['trimmed_mean_change_pct']}%**",
        f"- Arithmetic mean (outlier-dominated): {summary['mean_change_pct']}%",
        f"- Market-cap weighted change: **{summary['market_cap_weighted_change_pct']}%**",
        "",
        "## Distribution",
        "",
    ]
    for key, bucket in summary["buckets"].items():
        lines.append(
            f"- {bucket['label']}: {bucket['n']:,} "
            f"({bucket['share_of_known']*100:.1f}%)"
        )

    lines += ["", "## Survival by market-cap rank", ""]
    for rung in report["ladder"]:
        if not rung.get("with_1y_data"):
            continue
        lines.append(
            f"- {rung['label']}: median {rung['median_change_pct']}%, "
            f"{rung['share_down_90']*100:.1f}% down 90%+, "
            f"{rung['share_up']*100:.1f}% up"
        )

    conc = report["concentration"]
    lines += [
        "",
        "## Concentration",
        "",
        f"- Top 10 share of listed market cap: **{conc['top_share']*100:.1f}%**",
    ]
    for row in conc["top"][:10]:
        lines.append(f"  - {row['symbol']}: {row['share']*100:.2f}%")

    return "\n".join(lines) + "\n"
