"""Tests for the HTTP cache TTL.

The cache is the difference between a census that observes and one that repeats
itself. Without a TTL, the second run reads the first run's body off disk and
records it as a fresh observation, so the snapshot table grows while containing
one moment repeated. The drain component never lights up, and the page's gap
figure stops being a measurement and becomes a lie.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from requiem import coingecko  # noqa: E402


def write_cache_entry(client, cache_dir, url, payload, age_seconds):
    path = client._cache_path(cache_dir, url)
    path.write_text(json.dumps(payload))
    stamp = time.time() - age_seconds
    os.utime(path, (stamp, stamp))
    return path


def test_cache_default_is_cache_forever():
    """The default stays "cache forever" — the universe pull depends on it."""
    import inspect

    sig = inspect.signature(coingecko.Client.get)
    assert sig.parameters["ttl"].default is None


def test_stale_entry_is_refetched_when_a_ttl_is_given(tmp_path, monkeypatch):
    """A body older than the TTL must be refetched, not replayed."""
    client = coingecko.Client(cache_dir=tmp_path)
    url = "https://api.geckoterminal.com/api/v2/networks/solana/new_pools"
    write_cache_entry(client, tmp_path, url, {"data": ["stale"]}, age_seconds=3600)

    fetched = []

    def fake_request(u):
        fetched.append(u)
        return {"data": ["fresh"]}

    monkeypatch.setattr(client, "_request", fake_request)

    payload = client.get(url, cache=True, ttl=coingecko.LIVE_TTL)

    assert payload == {"data": ["fresh"]}
    assert fetched == [url]


def test_fresh_entry_is_reused_inside_the_ttl(tmp_path, monkeypatch):
    """A body younger than the TTL must be reused, so a double run is cheap."""
    client = coingecko.Client(cache_dir=tmp_path)
    url = "https://api.geckoterminal.com/api/v2/networks/solana/new_pools"
    write_cache_entry(client, tmp_path, url, {"data": ["fresh"]}, age_seconds=10)

    def explode(u):
        raise AssertionError(f"should not refetch inside the TTL: {u}")

    monkeypatch.setattr(client, "_request", explode)

    assert client.get(url, cache=True, ttl=coingecko.LIVE_TTL) == {"data": ["fresh"]}


def test_live_ttl_is_shorter_than_the_crawl_interval():
    """A 15-minute crawl must always see fresh data."""
    assert coingecko.LIVE_TTL < 15 * 60


def test_census_sampling_calls_all_pass_a_ttl():
    """Every call that samples a live quantity must be TTL'd.

    One un-TTL'd call is enough to freeze a series: that endpoint keeps returning
    the same body while the rest of the census moves, and the drain component sees
    a pool that never changes. The universe pull is deliberately excluded — it
    caches forever on purpose, and is called through coin_markets().
    """
    source = (ROOT / "src" / "requiem" / "coingecko.py").read_text()
    live_calls = [
        line.strip()
        for line in source.splitlines()
        if "client.get(" in line and "cache=True" in line and "LIVE_TTL" not in line
    ]
    # coin_markets is the universe pull, not a census sample.
    assert all("payload = client.get(url, cache=True)" in c for c in live_calls), (
        f"cache=True without a ttl: {live_calls}"
    )
    assert len(live_calls) <= 1, f"more than one un-TTL'd call: {live_calls}"
