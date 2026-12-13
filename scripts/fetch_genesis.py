#!/usr/bin/env python3
"""Ambil genesis_date untuk N koin teratas, cache per koin.

CoinGecko tidak menyediakan umur koin di /coins/markets; satu-satunya jalan
adalah /coins/{id} per koin. Cache per id supaya tidak diulang tiap build.
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from requiem import coingecko  # noqa: E402

CACHE = ROOT / "data" / "genesis_cache"
OUT = ROOT / "data" / "genesis.json"
UNIVERSE = ROOT / "data" / "universe.json"
LIMIT = int(sys.argv[1]) if len(sys.argv) > 1 else 1000


def main() -> int:
    CACHE.mkdir(parents=True, exist_ok=True)
    coins = json.loads(UNIVERSE.read_text())["coins"]
    ranked = [c for c in coins if c.get("market_cap_rank")]
    ranked.sort(key=lambda c: c["market_cap_rank"])
    client = coingecko.Client(cache_dir=ROOT / "data" / "cache")
    out = {}
    for i, c in enumerate(ranked[:LIMIT]):
        cid = c["id"]
        path = CACHE / (cid.replace("/", "_") + ".json")
        if path.exists():
            out[cid] = json.loads(path.read_text()).get("genesis_date")
            continue
        try:
            payload = client.get(f"{coingecko.CG}/coins/{cid}?localization=false&tickers=false&market_data=false&community_data=false&developer_data=false")
            gen = payload.get("genesis_date")
        except Exception as exc:  # noqa: BLE001
            print(f"{cid}: {exc}", flush=True)
            continue
        path.write_text(json.dumps({"genesis_date": gen}))
        out[cid] = gen
        if i % 100 == 0:
            print(f"{i}/{LIMIT} {cid} {gen}", flush=True)
    OUT.write_text(json.dumps(out))
    print(f"wrote {OUT} ({len(out)} coins, {client.stats()})", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
