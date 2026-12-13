#!/usr/bin/env python3
"""Merge the cached pages of the CoinGecko universe into one snapshot.

Written after a run died at page 61 with `market_cap` pinned at 0.0. The cached
pages are still good, so this rebuilds the snapshot from disk instead of asking
the API for 15,250 rows a second time.

The zero-cap tail is a real property of the data, not a bug: below roughly
15,000 ranks CoinGecko reports market_cap 0 for coins with no reliable supply
figure. Those rows are kept — they are still part of the listed universe — but
they are flagged so downstream statistics can choose whether to include them.
"""

from __future__ import annotations

import json
import os
import sys
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / "data" / "cache"
OUT = ROOT / "data" / "universe.json"
CG = os.environ.get("COINGECKO_BASE_URL", "https://api.coingecko.com/api/v3").rstrip("/")


def page_url(page: int) -> str:
    return (
        f"{CG}/coins/markets"
        "?vs_currency=usd&order=market_cap_desc&per_page=250"
        f"&page={page}&price_change_percentage=1y"
    )


def cache_path(page: int) -> Path:
    digest = urllib.parse.quote(page_url(page), safe="")[-180:]
    return CACHE / (digest + ".json")


def main() -> int:
    rows: list[dict] = []
    pages = 0

    for page in range(1, 95):
        path = cache_path(page)
        if not path.exists():
            break
        try:
            payload = json.loads(path.read_text())
        except Exception:
            print(f"page {page}: unreadable cache, stopping", flush=True)
            break
        if not isinstance(payload, list) or not payload:
            break
        rows.extend(payload)
        pages += 1

    if not rows:
        print("no cached pages found", flush=True)
        return 1

    # Deduplicate by id: a page boundary can shift between runs and repeat a row.
    seen: dict[str, dict] = {}
    for row in rows:
        key = row.get("id")
        if key and key not in seen:
            seen[key] = row
    unique = list(seen.values())

    zero_cap = sum(1 for row in unique if not row.get("market_cap"))
    with_1y = sum(
        1 for row in unique
        if row.get("price_change_percentage_1y_in_currency") is not None
    )

    payload = {
        "fetched_at": int(__import__("time").time()),
        "pages": pages,
        "coins": unique,
        "stats": {
            "rows_raw": len(rows),
            "rows_unique": len(unique),
            "zero_market_cap": zero_cap,
            "with_1y_change": with_1y,
        },
    }
    OUT.write_text(json.dumps(payload))

    print(f"pages merged : {pages}")
    print(f"rows raw     : {len(rows)}")
    print(f"rows unique  : {len(unique)}")
    print(f"zero cap     : {zero_cap}")
    print(f"with 1y data : {with_1y}")
    print(f"-> {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
