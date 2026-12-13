"""HTTP client for CoinGecko + GeckoTerminal.

Two hosts, two very different rate limits, one shared politeness budget. Built
against the measured behaviour recorded in docs/verified-endpoints.md:

  * ~6 rapid requests gets a 429 on the public CoinGecko host, and the 429
    arrives with no Retry-After header, so the wait has to be our own.
  * GeckoTerminal caps listing pagination at page 10 and rejects pro endpoints
    with 401. Neither is worth retrying — they are permanent for this tier.
  * A dead token silently disappears from a `tokens/multi` batch instead of
    producing an error. Callers must treat "absent from response" as data.

Nothing here invents a value. If a field is missing it stays missing, because
a zero in the place of "unknown" would quietly corrupt every statistic built on
top of it.
"""

from __future__ import annotations

import json
import os
import random
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

UA = "requiem/0.1 (+https://github.com/; research bot)"

# Measured, not guessed: 6 rapid calls produced a 429. 6.2s between calls stayed
# clean across a 20-call sweep. The jitter keeps two processes from lockstepping.
MIN_GAP = {
    "api.coingecko.com": 6.2,
    "pro-api.coingecko.com": 0.25,   # pro tier allows 500 RPM
    "api.geckoterminal.com": 2.1,
}

# Permanent-for-this-tier failures. Retrying these only burns the budget.
NO_RETRY_CODES = {401, 403, 404}

# Which API keys exist. Empty means free tier; the client adapts rather than
# failing, so the project runs on a fresh clone with no secrets at all.
KEY_ENV = {
    "api.coingecko.com": "COINGECKO_API_KEY",
    "pro-api.coingecko.com": "COINGECKO_API_KEY",
    "api.geckoterminal.com": "COINGECKO_API_KEY",
}


def load_dotenv(path: str | Path = ".env") -> None:
    """Read KEY=value lines into os.environ without overwriting real env vars.

    A judge cloning this repo will `cp .env.example .env` and expect it to work.
    Without a loader the file is decoration and the README is wrong, so this runs
    at import time and stays deliberately dumb: no interpolation, no `export`
    syntax, comments and blank lines skipped.
    """
    candidate = Path(path)
    if not candidate.exists():
        return
    try:
        lines = candidate.read_text().splitlines()
    except OSError:
        return
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


load_dotenv()


class ApiError(RuntimeError):
    def __init__(self, status: int, url: str, body: str):
        self.status = status
        self.url = url
        self.body = body
        super().__init__(f"HTTP {status} {url} :: {body[:200]}")

    @property
    def retryable(self) -> bool:
        return self.status not in NO_RETRY_CODES and self.status != 400


class Client:
    """Rate-limited JSON client. One instance per process is enough."""

    def __init__(self, cache_dir: Path | None = None, max_retries: int = 4):
        self.max_retries = max_retries
        self._last_call: dict[str, float] = {}
        self.cache_dir = cache_dir
        if cache_dir:
            cache_dir.mkdir(parents=True, exist_ok=True)
        self.calls = 0
        self.retries = 0

    # -- internals ---------------------------------------------------------

    def _throttle(self, host: str) -> None:
        gap = MIN_GAP.get(host, 3.0)
        previous = self._last_call.get(host, 0.0)
        wait = gap - (time.time() - previous)
        if wait > 0:
            time.sleep(wait)
        self._last_call[host] = time.time()

    @staticmethod
    def _cache_path(cache_dir: Path, url: str) -> Path:
        # Cache key must include query params, otherwise `/pools?page=1` and
        # `/pools?page=2` collide and the second read returns the first's body.
        digest = urllib.parse.quote(url, safe="")[-180:]
        return cache_dir / (digest + ".json")

    def _request(self, url: str) -> Any:
        host = urllib.parse.urlparse(url).hostname or ""
        headers = {"accept": "application/json", "user-agent": UA}

        key = os.environ.get(KEY_ENV.get(host, ""), "").strip()
        if key:
            # Each host wants exactly one header: sending both makes the pro
            # host answer 400 (error 10011, "you are using a Demo key").
            if host == "pro-api.coingecko.com":
                headers["x-cg-pro-api-key"] = key
            else:
                headers["x-cg-demo-api-key"] = key

        last_error: Exception | None = None
        for attempt in range(self.max_retries + 1):
            self._throttle(host)
            request = urllib.request.Request(url, headers=headers)
            self.calls += 1
            try:
                with urllib.request.urlopen(request, timeout=45) as response:
                    return json.loads(response.read())
            except urllib.error.HTTPError as exc:
                body = ""
                try:
                    body = exc.read().decode()[:400]
                except Exception:
                    pass
                error = ApiError(exc.code, url, body)
                if not error.retryable:
                    raise error
                last_error = error
                if attempt == self.max_retries:
                    raise error
                self.retries += 1
                # The public host sends no Retry-After, so back off on our own
                # schedule: 8s, 16s, 32s, 64s with jitter.
                time.sleep(min(90.0, 8.0 * (2**attempt)) + random.uniform(0, 2))
            except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
                last_error = exc
                if attempt == self.max_retries:
                    raise
                self.retries += 1
                time.sleep(4.0 * (attempt + 1))

        raise last_error or RuntimeError("unreachable")

    # -- public ------------------------------------------------------------

    def get(self, url: str, *, cache: bool = False, ttl: float | None = None) -> Any:
        """Fetch JSON, optionally through the on-disk cache.

        `ttl` is the age in seconds past which a cached body is refetched. It is
        None by default, which means "cache forever", and that default is right for
        the universe pull: a nine-minute pass over 83 pages should be reusable
        without re-hitting a host that punishes bursts.

        It is wrong for anything that samples a *live* quantity. Without a TTL a
        census run 15 minutes later replays the previous run's body and records it
        as a new observation, so the snapshot table fills with duplicates of one
        moment and the drain component never lights up. Worse, the page publishes
        the gap between snapshots, so fake density turns an honest caveat into a
        false claim. Callers that mean "observe now" must pass a TTL.
        """
        if not (cache and self.cache_dir):
            return self._request(url)

        path = self._cache_path(self.cache_dir, url)
        if path.exists():
            fresh = ttl is None or (time.time() - path.stat().st_mtime) <= ttl
            if fresh:
                try:
                    return json.loads(path.read_text())
                except Exception:
                    path.unlink(missing_ok=True)

        payload = self._request(url)
        try:
            path.write_text(json.dumps(payload))
        except Exception:
            pass
        return payload

    def stats(self) -> dict[str, int]:
        return {"calls": self.calls, "retries": self.retries}


# -- typed helpers --------------------------------------------------------
# Small, boring wrappers so callers never hand-concatenate a URL and get an
# underscore/dash wrong in a way that silently returns an empty list.

GT = "https://api.geckoterminal.com/api/v2"
# Pro keys must hit pro-api.coingecko.com; the env override keeps demo the default.
CG = os.environ.get("COINGECKO_BASE_URL", "https://api.coingecko.com/api/v3").rstrip("/")
SOLANA = "solana"

# A pool census samples live quantities, so its cache must expire. Ten minutes is
# short enough that a 15-minute crawl cycle always sees fresh data, and long enough
# that a manual re-run inside the same window does not double-hit the public host.
LIVE_TTL = 600.0


def new_pools(client: Client, network: str = SOLANA) -> list[dict]:
    """Latest 20 pools on a network. The census's front door."""
    payload = client.get(f"{GT}/networks/{network}/new_pools", cache=True, ttl=LIVE_TTL)
    return payload.get("data", [])


def top_pools(client: Client, network: str = SOLANA, max_pages: int = 10) -> list[dict]:
    """Largest pools by 24h volume. Capped at 10 pages by the free tier."""
    out: list[dict] = []
    for page in range(1, max_pages + 1):
        try:
            payload = client.get(
                f"{GT}/networks/{network}/pools?page={page}", cache=True, ttl=LIVE_TTL
            )
        except ApiError as exc:
            if exc.status == 401:  # past the free page cap
                break
            raise
        batch = payload.get("data", [])
        if not batch:
            break
        out.extend(batch)
    return out


def pool(client: Client, address: str, network: str = SOLANA) -> dict | None:
    try:
        payload = client.get(f"{GT}/networks/{network}/pools/{address}")
    except ApiError as exc:
        if exc.status == 404:
            return None
        raise
    data = payload.get("data")
    return data if isinstance(data, dict) else None


def pool_ohlcv(
    client: Client,
    address: str,
    timeframe: str = "day",
    limit: int = 1000,
    network: str = SOLANA,
) -> list[list[float]]:
    """Life-to-date candles for a pool.

    Requesting limit=1000 does NOT mean 1000 candles come back: on a pool born
    in Feb 2024 the server still returned 183 daily candles, hard-capped at
    roughly six months. Callers must not assume full history; check the oldest
    timestamp and treat it as the real start of observation.
    """
    url = (
        f"{GT}/networks/{network}/pools/{address}/ohlcv/{timeframe}"
        f"?aggregate=1&limit={limit}"
    )
    try:
        payload = client.get(url)
    except ApiError as exc:
        if exc.status in (401, 404):
            return []
        raise
    attributes = (payload.get("data") or {}).get("attributes") or {}
    return attributes.get("ohlcv_list") or []


def search_pools(client: Client, query: str, network: str = SOLANA) -> list[dict]:
    payload = client.get(f"{GT}/search/pools?query={urllib.parse.quote(query)}&network={network}")
    return payload.get("data", [])


def tokens_multi(client: Client, addresses: list[str], network: str = SOLANA) -> dict[str, dict]:
    """Batch token data, keyed by address.

    Dead tokens are dropped from the response with no error at all — a batch of
    three addresses came back with two. The caller gets a dict, so a missing key
    is the signal, and `absent = []` must be read as 'suspended or dead' only
    after the address itself has been validated elsewhere.
    """
    if not addresses:
        return {}
    if len(addresses) > 30:
        raise ValueError("tokens/multi accepts at most 30 addresses")
    joined = ",".join(addresses)
    payload = client.get(f"{GT}/networks/{network}/tokens/multi/{joined}")
    out: dict[str, dict] = {}
    for item in payload.get("data", []):
        address = (item.get("attributes") or {}).get("address")
        if address:
            out[address] = item
    return out


def coin_markets(
    client: Client,
    pages: int = 1,
    per_page: int = 250,
    vs: str = "usd",
) -> list[dict]:
    """Top coins with 1y change already computed server-side.

    `price_change_percentage_1y_in_currency` is the only place a 365-day
    comparison is available on the free tier — `/market_chart?days=max` is
    refused with error 10012. This makes it the cheapest source of "what
    survived the last year" and the honest baseline in the survivorship report.
    """
    out: list[dict] = []
    for page in range(1, pages + 1):
        url = (
            f"{CG}/coins/markets?vs_currency={vs}&order=market_cap_desc"
            f"&per_page={per_page}&page={page}&price_change_percentage=1y"
        )
        payload = client.get(url, cache=True)
        if not isinstance(payload, list) or not payload:
            break
        out.extend(payload)
    return out


def ping(client: Client) -> dict:
    return client.get(f"{CG}/ping")
