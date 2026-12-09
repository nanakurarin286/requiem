# Requiem

**A ledger of what the market actually did to the coins that are still listed.**

Most crypto analytics assume the market is a ladder. It is not. It is a
survivor-biased sample with good lighting: the coins that died quietly are gone
from the listing entirely, so every published return figure is measured on the
ones that lived. Requiem measures the other side — what happened to the sample
that survived — and anchors the result onchain so the number cannot be quietly
revised later.

Two things ship in this repo:

1. **A survival audit** of every coin CoinGecko still lists, measured over
   twelve months, including the ones with no usable record (counted, not hidden).
2. **A pool post-mortem** for Solana DEX liquidity, scored from the only history
   that actually reaches back far enough on the free tier: 183 days of daily
   candles.

## What it found

Measured 2026-12-09 against CoinGecko's free tier:

| | |
|---|---|
| Coins listed today | 15,228 |
| With a twelve-month record | 8,079 |
| Median twelve-month change | **−68.99%** |
| Lost more than half | **6,190 (76.6%)** |
| Lost 90% or more | 1,418 |
| More than doubled | 143 |
| Top ten share of listed value | 88% |

The headline is not "the market fell." The headline is that among the coins we
can still measure, **three in four lost more than half their value**, and the
top ten names absorbed 88% of what value remains. The long tail is not a ladder.

## Why this is not another dashboard

Every number on the page is computed from evidence that is shipped alongside it,
and the page states what it cannot see:

- Coins delisted entirely **do not appear at all**. So the survival rate here is
  a **ceiling**, not a floor.
- The free tier caps OHLCV at roughly **183 days**, so "twelve months" for coins
  is the exchange's history, not the coin's life.
- A pool with only two snapshots **cannot show a liquidity drain**. Requiem does
  not pretend otherwise: it reports 201 of 217 pools as *rejected for lack of
  evidence* rather than ranking them.

The last point is the design principle. In the first working version of this
code, a pool holding $0.0000005 with one candle ranked as maximally distressed.
That is arithmetic without evidence. The fix was a set of eligibility gates, and
the count of rejected pools is printed on the page instead of hidden.

## How CoinGecko API is used

CoinGecko is the spine of the product, not a decoration.

| Endpoint | What it drives |
|---|---|
| `/coins/markets` (paginated to 15,228) | The full listed universe, price, market cap, 1y change |
| `/coins/{id}/market_chart` | Twelve-month change per coin, for the survival audit |
| Onchain `/networks/solana/pools` | Pool discovery, reserve, volume, transaction counts |
| Onchain `/networks/solana/pools/{address}/ohlcv` | 183-day daily candles — drawdown and zero-volume sessions |
| `/global` | Total market value, for the concentration figure |

The survival audit pulls the entire listed universe (61 paginated market calls),
then a per-coin history call for the subset that has a twelve-month window. All
responses are cached to disk with a TTL so a rebuild does not re-spend quota.

Attribution follows the CoinGecko brand guide: the "Data by CoinGecko API" credit
sits in the page footer with a link, and every onchain figure is credited to
GeckoTerminal.

## How Solana is used

Two real integrations, both required for the product to work:

1. **Onchain data.** Every pool figure — reserve, volume, transactions, candles —
   comes from CoinGecko's Solana onchain endpoints (`network=solana`).
2. **Onchain anchoring.** The published payload is hashed (sha256, excluding the
   build timestamp so the digest is reproducible) and written as a Memo
   instruction, so a reader can prove the numbers they are looking at are the
   numbers that were published.

   Status, stated precisely: the transaction is built, signed, and validated
   against devnet — the cluster accepts its structure and rejects it only with
   `InvalidAccountForFee` because the fee payer holds no SOL. As of December 2026
   the devnet RPC faucet returns `410 Faucet is closed` and `faucet.solana.com`
   requires a GitHub login, so funding a key is a manual step. **No broadcast
   signature exists yet**, and nothing on the page pretends otherwise. The code
   path to broadcast is one flag (`--broadcast`) and is covered by tests up to the
   cluster boundary.

The digest is deliberately reproducible: three consecutive builds over identical
data produce the same hash, which is the only way an anchor is worth anything.

## Setup

```bash
git clone <repo>
cd requiem
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env    # add your CoinGecko key
```

Then:

```bash
# 1. Pull the listed universe (slow: ~60 API calls)
.venv/bin/python scripts/pull_universe.py

# 2. Merge into the survival report
.venv/bin/python scripts/merge_universe.py

# 3. Census Solana pools and autopsy the liquid ones
.venv/bin/python scripts/census.py --autopsy 16

# 4. Build the page
.venv/bin/python scripts/build_site.py

# 5. Serve it
cd web && python3 -m http.server 8099
```

Open `http://127.0.0.1:8099/index.html`.

To run the anchor path:

```bash
# 1. Create a devnet keypair (writes to ~/.config/solana/requiem-devnet.json)
.venv/bin/python scripts/devnet_wallet.py

# 2. Fund it. As of December 2026 the RPC faucet returns 410 and
#    faucet.solana.com requires a GitHub login, so this is a manual step at
#    https://faucet.solana.com — there is no anonymous CLI airdrop any more.

# 3. Simulate (default): builds, signs, and validates against the cluster
SOLANA_KEYPAIR=~/.config/solana/requiem-devnet.json \
  .venv/bin/python scripts/build_site.py --anchor

# 4. Broadcast for real
SOLANA_KEYPAIR=~/.config/solana/requiem-devnet.json \
  .venv/bin/python scripts/build_site.py --anchor --broadcast
```

**The anchor path is verified up to the cluster boundary, not past it.** The
transaction is built, signed, and serialised; the local signature verifies; the
cluster accepts the transaction's structure and rejects it solely with
`InvalidAccountForFee` because the fee payer holds 0 lamports. No signature has
been produced onchain from this machine, and the README does not claim one.
With a funded key the same call with `--broadcast` writes the memo — that step is
untested here rather than asserted.

The memo written is `<prefix> sha256:<digest>`, where the digest is sha256 over
the canonical JSON of the report excluding the build timestamp, so three rebuilds
of identical data produce the same digest. `anchor.verify_onchain(signature)`
reads a memo back from any cluster with no key at all, which is how a reader
checks the claim instead of trusting it.

## Tests

```bash
.venv/bin/python -m pytest tests/ -q
```

Thirteen tests, all passing, no network and no funds required. Six encode bugs
that actually shipped:

- A dust pool with one candle must not be ranked.
- Candle history counts as evidence even when the crawler just met the pool.
- A numerically corrupt reserve is never ranked.
- A large drawdown with healthy liquidity is `wounded`, not `alive`.
- Zero-volume sessions raise the score.
- The digest ignores build time and report count.

## Limitations, stated plainly

- **Snapshot history is shallow.** The liquidity-drain signal needs days of
  crawler uptime. As of submission the database holds two snapshots per pool, so
  drain reads 0% everywhere and the score leans on candle drawdown instead.
- **Delisted coins are invisible.** This is the central caveat and it is printed
  on the page, not buried in this file.
- **`pool_created_at` is unreliable** for a large share of Solana pools — it
  reports a migration date, not a birth date. Pool age is therefore taken from
  the oldest candle, which is a lower bound on true age.
- **No death prediction is claimed.** The score is a rank of suspicion from
  observable evidence, not a causal model. The page says so.

## What was built during the hackathon

Everything. The build window opened 1 December 2026; this repository was created
inside it. There is no pre-existing project underneath it.

## Screenshots

See `docs/screenshots/`.
