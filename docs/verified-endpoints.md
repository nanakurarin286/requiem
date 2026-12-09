# Requiem — verifikasi teknis CoinGecko / GeckoTerminal

Semua diuji langsung pada 9 Des 2026 dari mesin ini, tanpa API key.
Hasil di bawah adalah **output nyata**, bukan asumsi. Jangan ubah angka ini
tanpa menguji ulang.

## Endpoint yang JALAN di tier gratis (tanpa key)

| Endpoint | Status | Catatan |
|---|---|---|
| `api.coingecko.com/api/v3/ping` | 200 | sehat |
| `api.coingecko.com/api/v3/coins/list` | 200 | 20.976 koin, ~1,4 MB |
| `api.coingecko.com/api/v3/coins/markets` | 200 | 250/page, punya `price_change_percentage_1y_in_currency` |
| `geckoterminal/api/v2/networks/solana/pools` | 200 | 20/page, **maks page 10** (200 pool) |
| `geckoterminal/api/v2/networks/solana/new_pools` | 200 | 20/page — pintu masuk census |
| `geckoterminal/api/v2/networks/solana/tokens/multi/{≤30 addr}` | 200 | batch, tapi token tanpa DEX aktif **hilang dari respons** |
| `geckoterminal/api/v2/networks/solana/pools/{addr}` | 200 | detail pool |
| `geckoterminal/api/v2/networks/solana/pools/{addr}/ohlcv/{tf}` | 200 | **lihat batas 183 hari** |
| `geckoterminal/api/v2/search/pools?query=&network=solana` | 200 | bisa menemukan pool lama (uji: pool 2024-02) |

## Endpoint yang DITOLAK di tier gratis

| Endpoint | Error | Pesan |
|---|---|---|
| `coins/{id}/market_chart?days=max` | 401 / 10012 | "Public API users are limited to querying historical data within the past 365 days" |
| `coins/list?status=inactive` | 401 / 10005 | "InActive coin data access is only available for pro-api users only" |
| `pools?page=100` | 401 | "exceeds the allowed max number for page (10). Upgrade to Analyst plan" |
| `pools/megafilter` | 404 | tidak ada di host GT publik; **pro-only** di `pro-api.coingecko.com` |
| `tokens/{addr}/ohlcv/day` | 401 | "Unauthorized" (pro-only) |

## Batas yang paling menentukan: 183 hari

Pool yang dibuat **2024-02-08** di-query `ohlcv/day?limit=1000`:

```
candles: 183
oldest : 2026-06-10
newest : 2026-12-09
```

Limit 1000 diminta, dikembalikan 183. Artinya server memotong di ~6 bulan.
`ohlcv/hour` mengembalikan 1000 candle tapi hanya sampai 2026-10-29 (~41 hari).

**Konsekuensi desain:** kita TIDAK bisa merekonstruksi kuburan historis dari
REST. Setiap pool harus dilacak dengan snapshot sendiri, dan nilai Requiem
tumbuh seiring waktu. Kuburan itu harus *dibangun*, bukan *dipinjam*.

## Batas yang menguntungkan: OHLCV bertahan setelah pool mati

Pool `J7A6wcRiXyA2CDmL9M4xV4NCyARwUuPtWnVGNaToJyZh` mengembalikan candle,
jadi riwayat harga tetap bisa dibaca meski likuiditas sudah tidak ada.
Ini yang membuat autopsy mungkin.

## Bentuk data nyata (jangan dikarang)

`new_pools` / `pools` attributes:
```
address, base_token_price_native_currency, base_token_price_quote_token,
base_token_price_usd, fdv_usd, market_cap_usd, name, pool_created_at,
price_change_percentage, quote_token_price_base_token, quote_token_price_usd,
reserve_in_usd, transactions, volume_usd
```
`transactions` berisi bucket {m5, m15, m30, h1, h6, h24} masing-masing
`{buys, sells, buyers, sellers}`.
`volume_usd` berisi bucket yang sama.

OHLCV list entry: `[timestamp_s, open, high, low, close, volume]`, terbaru dulu.

## Jebakan yang sudah kena

1. **Rate limit 429** muncul setelah ~6 request cepat. `coins/list` (1,4 MB)
   ikut kena. Perlu jeda ≥6 detik antar request dan retry dengan backoff.
2. **`reserve_in_usd` untuk token besar rusak** — SOL mengembalikan angka
   dengan 100+ digit desimal. Harus di-float-kan hati-hati; jangan pernah
   memformat apa adanya. Untuk pool, nilainya normal.
3. **`tokens/multi` menghilangkan token mati** — mengirim 3 alamat, hanya 2
   yang balik (SOL, USDC). Yang mati dibuang diam-diam, tanpa error. Jadi
   "tidak ada di respons" = sinyal mati, tapi harus dibedakan dari alamat salah.
4. **`pool_created_at` bisa palsu** — banyak pool Solana melaporkan
   `2026-05-01T00:00:00Z` (tanggal migrasi data GT), bukan tanggal lahir asli.
   Jangan pakai sebagai umur; pakai `oldest candle` dari OHLCV.
