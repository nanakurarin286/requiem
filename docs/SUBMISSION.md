# Submission checklist — Long Tail: AI Agents with CoinGecko Data

Deadline submission: **15 Dec 2026**. Build window opened 1 Dec, so this repo
qualifies as new work.

## Blocking items (only you can do these)

- [ ] **Claim the complimentary Analyst API key — form closes 12 Dec 23:59 UTC.**
      This is the hard deadline that matters most right now. Without a real key
      the crawl is rate-limited hard and the data will be thinner.
- [ ] **Authenticate GitHub** (`gh auth login`) so the repo can be pushed public.
- [ ] **Submit on Superteam Earn** for the *AI Agents* track:
      <https://superteam.fun/earn/listing/long-tail-ai-agents-with-coingecko-data/>

## Ready in the repo

- [x] `README.md` — setup steps, "How CoinGecko API is used", "How Solana is
      used", what was built during the window, limitations.
- [x] `.env.example` with no real keys, and a loader so `cp .env.example .env`
      actually works.
- [x] `requirements.txt` — two runtime deps (`solders`, `base58`), both pinned.
- [x] `tests/` — seven tests, all passing.
- [x] Two screenshots in `docs/screenshots/`.
- [x] Secret scan clean: no API keys, no keypairs, no mnemonics tracked.
- [x] CoinGecko attribution in the page footer, per the brand guide.

## Still to produce

- [x] **Live URL**: <https://nanakurarin286.github.io/requiem/> (GitHub Pages,
      branch `gh-pages`). Semua file ikut terdeploy: index.html, app.js,
      data.json, coins.json, canonical.json, fonts/. Diuji di URL live: live
      wire fetch CoinGecko, explorer, sertifikat, dan verifikasi hash MATCH.
- [x] **Demo video, max 3 minutes.** Script below; the 89s cut recorded from
      the live URL is `docs/requiem-demo-live.mp4`.
- [x] **A real anchor signature on devnet**: `5CmBzXpgjLD8gQSsWnruRM4wMAhpAqQiJsReFXUyyn4hD7GUyAS8dkVnfnbJtqkRCixPRSqqzJ6MnEBZZa8sn6st`
      ([Explorer](https://explorer.solana.com/tx/5CmBzXpgjLD8gQSsWnruRM4wMAhpAqQiJsReFXUyyn4hD7GUyAS8dkVnfnbJtqkRCixPRSqqzJ6MnEBZZa8sn6st?cluster=devnet)),
      memo `requiem/site/v1 sha256:02e7ca7f…`, pasted into the README.
- [x] **Demo video** (89s, recorded from the live URL): `docs/requiem-demo-live.mp4`.
      Older cut: `docs/requiem-demo.mp4` (96s).

## Demo video script (3 min)

**0:00–0:25 — The problem, stated as a number.**
Open on the headline. "Three in four of the coins CoinGecko still lists lost more
than half their value in twelve months. The median is down 69%. This is not a
crash — this is the normal state of the market, and nobody publishes it, because
the coins that died are not in the listing anymore."

**0:25–1:10 — The honest part.**
Scroll to the distribution bars. Point at the two zero-count edges. "Of 15,228
listed coins, only 8,079 have a usable twelve-month record. 7,149 have nothing. I
show that number on the page rather than dropping them silently, because dropping
them is exactly the bias that makes every other chart look better than reality."

**1:10–1:50 — The pool post-mortem, and a bug worth admitting.**
Scroll to the table. "ZEC/USDC is down 75% on the daily candles while $3.08M of
liquidity is still sitting in the pool. Liquidity did not leave — the price did.
Those are different deaths and the page names them separately. Earlier my code
ranked a pool holding five hundred-millionths of a dollar as maximally
distressed. It had one candle. That is arithmetic without evidence, so I added
gates and now publish how many pools I rejected: 201 of 217."

**1:50–2:30 — Solana anchor.**
Run `scripts/build_site.py --anchor`. Show the digest and the transaction
signature. Open it in Solana Explorer. "The payload is hashed without the
timestamp, so three rebuilds of the same data produce the same digest. That hash
goes onchain as a memo. This is the difference between a chart and a record: you
can prove the number you are reading is the number that was published."

**2:30–3:00 — Close.**
Back at the headline. "Every number on this page is computed from evidence that
ships with it, and the page says what it cannot see. That is the whole product."

## Judge-facing talking points

- **Usefulness:** a specific reader (analyst, LP, or someone deciding whether a
  listing is worth trusting) gets a number they cannot get elsewhere, because the
  computation includes the coins others drop.
- **CoinGecko data at work:** the listed universe, per-coin twelve-month history,
  Solana pool discovery and 183-day OHLCV all come from the API. Remove it and
  the product does not exist.
- **Execution:** `pytest` passes; the README is step-by-step; the page is static
  and needs no build.
- **Solana integration:** onchain pool data plus a Memo-program anchor that
  timestamps the published digest.
- **Design and demo:** editorial layout, no dashboard chrome, one honest number.

## Known weaknesses, answer them before a judge asks

1. **Only two snapshots per pool.** The liquidity-drain signal needs crawler
   uptime. Say so, and say the score currently leans on candle drawdown.
2. **Delisted coins are invisible.** Already stated on the page.
3. **Pool ages are lower bounds.** `pool_created_at` returns a migration date on
   a large share of Solana pools; the oldest candle is used instead.
