"""SQLite store for the pool census.

The whole premise of Requiem is that the graveyard cannot be borrowed: the API
hard-caps OHLCV at ~183 days, so any pool older than that has no retrievable
history. The only way to own a long series is to record it while it is still
alive. This module is that record.

Design notes that matter:

  * One row per pool, updated in place. `first_seen` is written once and never
    moved; it is the honest birth of our observation, which is NOT the same as
    the pool's true birth — see `born_at_is_reliable`.
  * Every observation is also appended to `snapshots`, so a pool's decline can
    be replayed rather than inferred from two endpoints. Storage is cheap,
    amnesia is not.
  * `reserve_in_usd` arrives as a string. Occasionally it arrives as a
    100-decimal string that only survives as a float — that is recorded in a
    separate column so a corrupted value never masquerades as a real one.
"""

from __future__ import annotations

import json
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterable

SCHEMA = """
CREATE TABLE IF NOT EXISTS pools (
    address             TEXT PRIMARY KEY,
    network             TEXT NOT NULL DEFAULT 'solana',
    dex                 TEXT,
    name                TEXT,
    base_token          TEXT,
    quote_token         TEXT,
    base_address        TEXT,

    -- Observation lifetime. `first_seen` is when WE first saw it, which is the
    -- only birth date we can defend; `born_at_raw` is what the API claimed.
    first_seen          INTEGER NOT NULL,
    last_seen           INTEGER NOT NULL,
    born_at_raw         TEXT,
    born_at_is_reliable INTEGER NOT NULL DEFAULT 0,

    -- Latest state.
    reserve_usd         REAL,
    reserve_raw         TEXT,
    reserve_corrupt     INTEGER NOT NULL DEFAULT 0,
    fdv_usd             REAL,
    market_cap_usd      REAL,
    price_usd           REAL,

    -- Activity at last observation.
    vol_h24             REAL,
    tx_h24              INTEGER,
    buys_h24            INTEGER,
    sells_h24           INTEGER,

    -- Lifecycle.
    status              TEXT NOT NULL DEFAULT 'alive',
    peak_reserve_usd    REAL,
    peak_at             INTEGER,
    last_trade_at       INTEGER,
    died_at             INTEGER,
    death_reason        TEXT,

    -- Derived evidence, refreshed by the analyst.
    oldest_candle_at    INTEGER,
    history_days        REAL,
    drain_pct           REAL,
    coffin_score        REAL,

    -- Candle-derived evidence. Price and volume are the only history that
    -- actually reaches back 183 days on the free tier, so these carry the
    -- weight the two-snapshot liquidity trail cannot.
    price_drawdown      REAL,
    zero_volume_days    INTEGER,
    candle_count        INTEGER
);

CREATE TABLE IF NOT EXISTS snapshots (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    address     TEXT NOT NULL,
    taken_at    INTEGER NOT NULL,
    reserve_usd REAL,
    price_usd   REAL,
    vol_h24     REAL,
    tx_h24      INTEGER,
    status      TEXT,
    FOREIGN KEY (address) REFERENCES pools(address)
);

CREATE TABLE IF NOT EXISTS reports (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    kind        TEXT NOT NULL,
    created_at  INTEGER NOT NULL,
    payload     TEXT NOT NULL,
    sha256      TEXT NOT NULL,
    anchored_sig TEXT
);

CREATE INDEX IF NOT EXISTS idx_pools_status ON pools(status);
CREATE INDEX IF NOT EXISTS idx_pools_last_seen ON pools(last_seen);
CREATE INDEX IF NOT EXISTS idx_snapshots_address ON snapshots(address, taken_at);
CREATE INDEX IF NOT EXISTS idx_reports_kind ON reports(kind, created_at);
"""


def _migrate(connection: sqlite3.Connection) -> None:
    """Add columns that appeared after a database was first created.

    `CREATE TABLE IF NOT EXISTS` silently does nothing on an existing file, so a
    schema change would otherwise only reach fresh databases — the exact way a
    project ends up with two different definitions of "ready" depending on when
    the file was made.
    """
    existing = {
        row["name"]
        for row in connection.execute("PRAGMA table_info(pools)").fetchall()
    }
    additions = {
        "price_drawdown": "REAL",
        "zero_volume_days": "INTEGER",
        "candle_count": "INTEGER",
    }
    for column, sql_type in additions.items():
        if column not in existing:
            connection.execute(f"ALTER TABLE pools ADD COLUMN {column} {sql_type}")


def connect(path: Path | str) -> sqlite3.Connection:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(str(path), timeout=30)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA journal_mode=WAL")
    connection.execute("PRAGMA foreign_keys=ON")
    connection.executescript(SCHEMA)
    _migrate(connection)
    return connection


@contextmanager
def session(path: Path | str):
    connection = connect(path)
    try:
        yield connection
        connection.commit()
    finally:
        connection.close()


def parse_reserve(raw: Any) -> tuple[float | None, bool]:
    """Return (value, corrupt).

    GeckoTerminal returns `reserve_in_usd` as a string. For large tokens it
    comes back with a hundred-odd decimal places, which is a broken serialiser
    upstream, not a real number. Anything past float precision is flagged so
    downstream statistics can exclude it instead of averaging garbage.
    """
    if raw is None:
        return None, False
    text = str(raw).strip()
    if not text:
        return None, False
    corrupt = False
    if "." in text and len(text.split(".", 1)[1]) > 12:
        corrupt = True
    try:
        return float(text), corrupt
    except (TypeError, ValueError):
        return None, True


def _int(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _pair_count(transactions: dict, bucket: str, side: str) -> int | None:
    node = (transactions or {}).get(bucket) or {}
    return _int(node.get(side))


def record_pool(connection: sqlite3.Connection, pool: dict, now: int | None = None) -> str:
    """Insert or refresh one pool from a GeckoTerminal pool object."""
    now = now or int(time.time())
    attributes = pool.get("attributes") or {}
    relationships = pool.get("relationships") or {}

    address = attributes.get("address") or pool.get("id", "").split("_")[-1]
    if not address:
        return ""

    base_token = (relationships.get("base_token") or {}).get("data") or {}
    quote_token = (relationships.get("quote_token") or {}).get("data") or {}
    dex = (relationships.get("dex") or {}).get("data") or {}
    base_address = (base_token.get("id") or "").split("_")[-1] or None

    reserve, corrupt = parse_reserve(attributes.get("reserve_in_usd"))
    transactions = attributes.get("transactions") or {}
    volume = attributes.get("volume_usd") or {}
    tx_h24 = _pair_count(transactions, "h24", "buys")
    sells_h24 = _pair_count(transactions, "h24", "sells")
    total_tx = (tx_h24 or 0) + (sells_h24 or 0) if (tx_h24 is not None or sells_h24 is not None) else None

    # A pool cannot trade six figures of volume through four cents of liquidity.
    # Upstream does serve this: ACR / SOL reported reserve_in_usd 0.0061 while
    # carrying 86,806 swaps and 2,029 distinct buyers in 24 hours. Read literally
    # that is a 100% drain and the score hands it 0.80, "dead" — the top of the
    # ranking — so a broken feed field becomes the page's strongest claim. The
    # combination is arithmetically impossible rather than merely surprising, and
    # it is exactly the contradiction this page exists to notice, so the row is
    # marked corrupt and routed to `unproven` instead of being published as a
    # collapse.
    if (
        not corrupt
        and reserve is not None
        and total_tx is not None
        and total_tx >= 1000
        and reserve < total_tx * 0.01
    ):
        corrupt = True

    born_raw = attributes.get("pool_created_at")
    # A large share of Solana pools report 2026-05-01T00:00:00Z — a data
    # migration date, not a birthday. Treating it as age would make every old
    # pool look young and poison the survival curve.
    born_reliable = 0
    if born_raw and not str(born_raw).startswith(("2026-05-01T00:00:0",)):
        born_reliable = 1

    existing = connection.execute(
        "SELECT first_seen, peak_reserve_usd, peak_at FROM pools WHERE address = ?",
        (address,),
    ).fetchone()

    price_text = attributes.get("base_token_price_usd")
    price = None
    try:
        price = float(price_text) if price_text not in (None, "") else None
    except (TypeError, ValueError):
        price = None

    if existing is None:
        connection.execute(
            """
            INSERT INTO pools (
                address, dex, name, base_token, quote_token, base_address,
                first_seen, last_seen, born_at_raw, born_at_is_reliable,
                reserve_usd, reserve_raw, reserve_corrupt, fdv_usd, market_cap_usd,
                price_usd, vol_h24, tx_h24, buys_h24, sells_h24,
                peak_reserve_usd, peak_at, last_trade_at
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                address,
                dex.get("id"),
                attributes.get("name"),
                base_token.get("id"),
                quote_token.get("id"),
                base_address,
                now,
                now,
                born_raw,
                born_reliable,
                reserve,
                attributes.get("reserve_in_usd"),
                int(corrupt),
                _float(attributes.get("fdv_usd")),
                _float(attributes.get("market_cap_usd")),
                price,
                _float(volume.get("h24")),
                total_tx,
                tx_h24,
                sells_h24,
                reserve,
                now if reserve else None,
                now if (total_tx or 0) > 0 else None,
            ),
        )
    else:
        peak = existing["peak_reserve_usd"]
        peak_at = existing["peak_at"]
        if reserve is not None and (peak is None or reserve > peak):
            peak = reserve
            peak_at = now
        connection.execute(
            """
            UPDATE pools SET
                last_seen = ?, reserve_usd = ?, reserve_raw = ?, reserve_corrupt = ?,
                fdv_usd = ?, market_cap_usd = ?, price_usd = ?,
                vol_h24 = ?, tx_h24 = ?, buys_h24 = ?, sells_h24 = ?,
                peak_reserve_usd = ?, peak_at = ?,
                last_trade_at = CASE WHEN ? > 0 THEN ? ELSE last_trade_at END
            WHERE address = ?
            """,
            (
                now, reserve, attributes.get("reserve_in_usd"), int(corrupt),
                _float(attributes.get("fdv_usd")),
                _float(attributes.get("market_cap_usd")),
                price,
                _float(volume.get("h24")),
                total_tx, tx_h24, sells_h24,
                peak, peak_at,
                total_tx or 0, now,
                address,
            ),
        )

    # A snapshot is evidence that the pool was measured at a moment. Writing one
    # from a cached payload is not a measurement, and the crawler replays its HTTP
    # cache inside the TTL window: two runs 59 seconds apart inserted 220 identical
    # rows, byte for byte, and the page then reported an observation density that
    # described the file system rather than the market. Price carries ~15
    # significant digits, so an unchanged reserve/price/volume/tx tuple is the same
    # payload, not the same market. Identical readings are therefore not stored,
    # which keeps `taken_at` meaning "a fresh observation happened here".
    previous = connection.execute(
        """
        SELECT reserve_usd, price_usd, vol_h24, tx_h24
        FROM snapshots WHERE address = ? ORDER BY taken_at DESC LIMIT 1
        """,
        (address,),
    ).fetchone()
    if previous is not None and (
        previous["reserve_usd"],
        previous["price_usd"],
        previous["vol_h24"],
        previous["tx_h24"],
    ) == (reserve, price, _float(volume.get("h24")), total_tx):
        return address

    connection.execute(
        """
        INSERT INTO snapshots (address, taken_at, reserve_usd, price_usd, vol_h24, tx_h24, status)
        VALUES (?,?,?,?,?,?,?)
        """,
        (address, now, reserve, price, _float(volume.get("h24")), total_tx, "alive"),
    )
    return address


def _float(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def record_many(connection: sqlite3.Connection, pools: Iterable[dict], now: int | None = None) -> int:
    now = now or int(time.time())
    seen = 0
    for item in pools:
        if record_pool(connection, item, now=now):
            seen += 1
    return seen


def all_pools(connection: sqlite3.Connection, status: str | None = None) -> list[sqlite3.Row]:
    if status:
        return connection.execute(
            "SELECT * FROM pools WHERE status = ? ORDER BY first_seen DESC", (status,)
        ).fetchall()
    return connection.execute("SELECT * FROM pools ORDER BY first_seen DESC").fetchall()


def snapshots_for(connection: sqlite3.Connection, address: str) -> list[sqlite3.Row]:
    return connection.execute(
        "SELECT * FROM snapshots WHERE address = ? ORDER BY taken_at ASC", (address,)
    ).fetchall()


def counts(connection: sqlite3.Connection) -> dict[str, int]:
    def one(sql: str, args: tuple = ()) -> int:
        row = connection.execute(sql, args).fetchone()
        return int(row[0]) if row else 0

    return {
        "pools": one("SELECT COUNT(*) FROM pools"),
        "alive": one("SELECT COUNT(*) FROM pools WHERE status='alive'"),
        "dead": one("SELECT COUNT(*) FROM pools WHERE status='dead'"),
        "snapshots": one("SELECT COUNT(*) FROM snapshots"),
        "reports": one("SELECT COUNT(*) FROM reports"),
    }


def save_report(
    connection: sqlite3.Connection,
    kind: str,
    payload: dict,
    sha256: str,
    created_at: int | None = None,
) -> int:
    cursor = connection.execute(
        "INSERT INTO reports (kind, created_at, payload, sha256) VALUES (?,?,?,?)",
        (kind, created_at or int(time.time()), json.dumps(payload, sort_keys=True), sha256),
    )
    return int(cursor.lastrowid or 0)


def recent_reports(connection: sqlite3.Connection, kind: str, limit: int = 20) -> list[sqlite3.Row]:
    return connection.execute(
        "SELECT * FROM reports WHERE kind = ? ORDER BY created_at DESC LIMIT ?", (kind, limit)
    ).fetchall()


def latest_anchor(connection: sqlite3.Connection) -> dict | None:
    """Anchor terakhir yang benar-benar dibroadcast, dengan tautan explorer.

    Dibaca dari reports.anchored_sig, jadi hanya bukti onchain yang sudah ada
    yang bisa muncul di halaman - bukan niat anchor yang belum dikirim.
    """
    row = connection.execute(
        "SELECT sha256, anchored_sig, created_at FROM reports "
        "WHERE anchored_sig IS NOT NULL AND anchored_sig != '' "
        "ORDER BY created_at DESC LIMIT 1"
    ).fetchone()
    if not row:
        return None
    return {
        "digest": row["sha256"],
        "signature": row["anchored_sig"],
        "explorer": (
            f"https://explorer.solana.com/tx/{row['anchored_sig']}?cluster=devnet"
        ),
    }
