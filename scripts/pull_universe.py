#!/usr/bin/env python3
"""Pull the full CoinGecko universe with 1y change into a local snapshot.

83 pages is the hard cap on the free tier: page 84 returns an empty array. At
250 rows per page that is 20,750 coins, against 20,976 in /coins/list, so this
is effectively the whole listed universe and the honest denominator for any
survivorship claim built on it.

Runs slowly on purpose. The public host has no Retry-After header and punishes
bursts, so the client spaces calls 6.2s apart; a full pass takes about nine
minutes. Cache is on, so a second run is nearly free.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from requiem.coingecko import ApiError, Client  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "universe.json"
CACHE = ROOT / "data" / "cache"
CG = "https://api.coingecko.com/api/v3"


def page_url(page: int) -> str:
    return (
        f"{CG}/coins/markets?vs_currency=usd&order=market_cap_desc"
        f"&per_page=250&page={page}&price_change_percentage=1y"
    )


def main() -> int:
    client = Client(cache_dir=CACHE)
    rows: list[dict] = []

    for page in range(1, 90):
        try:
            payload = client.get(page_url(page), cache=True)
        except ApiError as exc:
            print(f"page {page}: HTTP {exc.status} {exc.body[:110]}", flush=True)
            break

        if not isinstance(payload, list) or not payload:
            # One empty page is a stopped run; two in a row is the end of data.
            try:
                confirm = client.get(page_url(page + 1), cache=True)
            except ApiError:
                confirm = []
            if not isinstance(confirm, list) or not confirm:
                print(f"page {page}: end of data at page {page}", flush=True)
                break
            continue

        rows.extend(payload)
        last = payload[-1]
        print(
            f"page {page:3} +{len(payload):4} total={len(rows):6} "
            f"last_mcap={last.get('market_cap')}",
            flush=True,
        )

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({"fetched_at": int(time.time()), "coins": rows}))
    print(f"\nwrote {len(rows)} coins -> {OUT}", flush=True)
    print("client:", client.stats(), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
