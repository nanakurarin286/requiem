/* Fitur interaktif Requiem: ticker live, explorer, sertifikat, verifikasi.
   Terisolasi dari skrip utama - membaca data.json & coins.json sendiri. */
(() => {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const num = (n) => n == null ? "n/a" : Math.round(n).toLocaleString("en-US");
  const pct = (n, d = 1) => n == null ? "n/a" : (n * 100).toFixed(d) + "%";
  const signed = (n, d = 0) => {
    if (n == null) return "n/a";
    const s = n > 0 ? "+" : n < 0 ? "\u2212" : "";
    return s + Math.abs(n).toFixed(d) + "%";
  };
  const usd = (n) => n == null ? "n/a"
    : n >= 1e9 ? "$" + (n / 1e9).toFixed(2) + "B"
    : n >= 1e6 ? "$" + (n / 1e6).toFixed(2) + "M"
    : n >= 1e3 ? "$" + (n / 1e3).toFixed(1) + "K"
    : "$" + Math.round(n);

  const state = { data: null, coins: [], genesis: {} };

  async function boot() {
    const [data, coins] = await Promise.all([
      fetch("data.json", { cache: "no-store" }).then((r) => r.json()),
      fetch("coins.json", { cache: "no-store" }).then((r) => r.json()).catch(() => []),
    ]);
    state.data = data;
    state.coins = coins;
    initLadder();
    initExplorer();
    initCertificate();
    initVerify();
    initTicker();
  }

  /* ============================================================== ladder */
  /* Toggle per irisan: kerugian terukur, yang bertahan, tidak diketahui,
     dan batas optimis/pesimis untuk yang tidak diketahui. */
  function initLadder() {
    const ladder = $("ladder");
    if (!ladder || !state.data || !state.data.survival) return;
    const rows = state.data.survival.ladder || [];
    const bar = document.createElement("div");
    bar.className = "ladder-modes";
    bar.innerHTML =
      '<span class="ctl-label">show</span>' +
      '<button type="button" class="chip on" data-mode="all">all three</button>' +
      '<button type="button" class="chip" data-mode="dead">measured losses</button>' +
      '<button type="button" class="chip" data-mode="live">measured survivors</button>' +
      '<button type="button" class="chip" data-mode="none">unknown</button>' +
      '<button type="button" class="chip" data-mode="bounds">bounds for the missing</button>';
    ladder.parentElement.insertBefore(bar, ladder);

    const render = (mode) => {
      ladder.innerHTML = rows.map((row, index) => {
        const dead = Math.round(row.share_down_90 * row.with_1y_data);
        const live = Math.max(0, row.with_1y_data - dead);
        const none = Math.max(0, row.n - row.with_1y_data);
        const label = row.label.replace("rank ", "").replace("-", "\u2013");
        const delay = Math.min(index * 12, 460);
        const show = (kind) => mode === "all" || mode === kind;
        let bounds = "";
        if (mode === "bounds") {
          const lo = dead / row.n;
          const hi = (dead + none) / row.n;
          bounds =
            `<b class="seg-band" style="--n:${Math.max(none, 0.001)};--delay:${delay}ms"` +
            ` title="${label}: if every missing coin is counted as a loss, ${pct(hi, 0)} fell 90%+; if none is, ${pct(lo, 0)}"></b>`;
        }
        return `
      <div class="cohort">
        <span class="rank">${label}</span>
        <span class="track-full"
              title="${label}: ${num(dead)} down 90%+, ${num(live)} seen and less bad, ${num(none)} with no record">
          <b class="seg-dead" style="--n:${show("dead") ? dead : 0.001};--delay:${delay}ms"></b>
          <b class="seg-live" style="--n:${show("live") ? live : 0.001};--delay:${delay}ms"></b>
          <b class="seg-none" style="--n:${show("none") ? none : 0.001};--delay:${delay}ms"></b>
          ${bounds}
        </span>
        <span class="median ${row.median_change_pct > 0 ? "up" : ""}">${signed(row.median_change_pct, 0)}</span>
      </div>`;
      }).join("");
    };
    bar.addEventListener("click", (evt) => {
      const b = evt.target.closest("button");
      if (!b) return;
      bar.querySelectorAll("button").forEach((x) => x.classList.toggle("on", x === b));
      render(b.dataset.mode);
    });
    render("all");
  }

  /* ============================================================ explorer */
  const RANK_BANDS = {
    all: () => true,
    "100": (r) => r != null && r <= 100,
    "1000": (r) => r != null && r <= 1000,
    "5000": (r) => r != null && r <= 5000,
    tail: (r) => r == null || r > 5000,
  };
  /* Umur dari tahun saja (CoinGecko hanya memberi tanggal, kita simpan tahun):
     pakai pertengahan tahun supaya bucket <1 tahun / 1-3 / >3 bisa dibedakan. */
  const ageOf = (c) => {
    if (c.g == null) return null;
    const now = new Date();
    return now.getFullYear() + (now.getMonth() + 1) / 12 - (c.g + 0.5);
  };

  function initExplorer() {
    const lossChips = [...document.querySelectorAll("#f-loss .chip")];
    const run = () => {
      const band = RANK_BANDS[$("f-rank").value];
      const ageSel = $("f-age").value;
      const th = +document.querySelector("#f-loss .chip.on").dataset.th;
      const selected = state.coins.filter((c) => band(c.r));
      const aged = selected.filter((c) => {
        if (ageSel === "all") return true;
        const a = ageOf(c);
        if (a == null) return false;
        if (ageSel === "1") return a < 1;
        if (ageSel === "3") return a >= 1 && a < 3;
        return a >= 3;
      });
      const measured = aged.filter((c) => c.y != null);
      const fell = measured.filter((c) => c.y <= -th);
      const share = measured.length ? fell.length / measured.length : null;
      const coverage = aged.length ? measured.length / aged.length : null;
      $("explorer-headline").innerHTML = share == null
        ? "No measured coin in this selection."
        : `<b>${pct(share, 0)}</b> of the measured coins in this selection fell more than ${th}% over twelve months.`;
      $("explorer-denom").innerHTML =
        `selected <b>${num(aged.length)}</b> listed coins \u00b7 measured <b>${num(measured.length)}</b> \u00b7 ` +
        `coverage <b>${coverage == null ? "n/a" : pct(coverage, 0)}</b> \u00b7 ` +
        `${num(aged.length - measured.length)} have no usable year of history` +
        (ageSel !== "all" ? ` \u00b7 age from the oldest price on record (CoinGecko ATH/ATL dates)` : "");
    };
    $("f-rank").addEventListener("change", run);
    $("f-age").addEventListener("change", run);
    lossChips.forEach((chip) => chip.addEventListener("click", () => {
      lossChips.forEach((c) => c.classList.toggle("on", c === chip));
      run();
    }));
    run();
  }

  /* ========================================================== sertifikat */
  function lookupCoin(q) {
    const s = q.trim().toLowerCase();
    if (!s) return null;
    return state.coins.find((c) => c.id.toLowerCase() === s)
      || state.coins.find((c) => c.n.toLowerCase() === s)
      || state.coins.find((c) => c.s.toLowerCase() === s)
      || state.coins.find((c) => c.n.toLowerCase().startsWith(s))
      || state.coins.find((c) => c.s.toLowerCase().startsWith(s));
  }

  function initCertificate() {
    const list = $("cert-list");
    list.innerHTML = state.coins.slice(0, 1500)
      .map((c) => `<option value="${c.n} (${c.s.toUpperCase()})"></option>`).join("");
    let shown = null;
    const draw = () => {
      const raw = $("cert-input").value.replace(/\s*\([^)]*\)\s*$/, "");
      const coin = lookupCoin(raw);
      const note = $("cert-note");
      if (!coin) {
        note.textContent = raw ? `No listed coin matches "${raw}".` : "";
        shown = null;
        $("cert-png").disabled = $("cert-share").disabled = true;
        return;
      }
      shown = coin;
      renderCertificate(coin);
      $("cert-png").disabled = $("cert-share").disabled = false;
      note.textContent = `${coin.n} (${coin.s.toUpperCase()}) \u00b7 rank ${coin.r == null ? "unranked" : num(coin.r)} \u00b7 twelve-month ${signed(coin.y, 1)} \u00b7 off its peak ${signed(coin.ad, 1)}`;
    };
    $("cert-draw").addEventListener("click", draw);
    $("cert-input").addEventListener("keydown", (e) => { if (e.key === "Enter") draw(); });
    $("cert-png").addEventListener("click", () => {
      $("cert-canvas").toBlob((blob) => {
        if (!blob) return;
        const a = document.createElement("a");
        a.href = URL.createObjectURL(blob);
        a.download = `requiem-${shown.id}.png`;
        a.click();
        setTimeout(() => URL.revokeObjectURL(a.href), 4000);
      });
    });
    $("cert-share").addEventListener("click", async () => {
      $("cert-canvas").toBlob(async (blob) => {
        if (!blob) return;
        const file = new File([blob], `requiem-${shown.id}.png`, { type: "image/png" });
        if (navigator.canShare && navigator.canShare({ files: [file] })) {
          try { await navigator.share({ files: [file], title: "Requiem certificate", text: `${shown.n} \u00b7 ${signed(shown.y, 1)} twelve-month` }); } catch (e) {}
        } else if (navigator.clipboard && window.ClipboardItem) {
          try {
            await navigator.clipboard.write([new ClipboardItem({ "image/png": blob })]);
            $("cert-note").textContent = "PNG copied to the clipboard.";
          } catch (e) {
            $("cert-note").textContent = "Sharing is not available here - use download PNG.";
          }
        } else {
          $("cert-note").textContent = "Sharing is not available here - use download PNG.";
        }
      });
    });
  }

  function renderCertificate(c) {
    const cv = $("cert-canvas");
    const ctx = cv.getContext("2d");
    const W = cv.width, H = cv.height;
    const survived = (c.y ?? 0) >= 0;
    const ink = "#14120d", soft = "#453f34", faint = "#605a4b", paper = "#f1eee5", dead = "#8a2f24", live = "#2e5c2f";
    ctx.fillStyle = paper;
    ctx.fillRect(0, 0, W, H);
    /* bingkai ganda ala sertifikat koran */
    ctx.strokeStyle = ink;
    ctx.lineWidth = 3;
    ctx.strokeRect(28, 28, W - 56, H - 56);
    ctx.lineWidth = 1;
    ctx.strokeRect(38, 38, W - 76, H - 76);

    ctx.textAlign = "center";
    ctx.fillStyle = faint;
    ctx.font = "600 17px Georgia, 'Times New Roman', serif";
    ctx.fillText("THE REQUIEM LEDGER \u00b7 A SURVIVAL AUDIT OF LISTED COINS", W / 2, 92);
    ctx.font = "italic 16px Georgia, serif";
    ctx.fillText("issued from the CoinGecko listing, twelve-month record", W / 2, 118);

    ctx.fillStyle = ink;
    ctx.font = "400 56px Georgia, 'Times New Roman', serif";
    ctx.fillText(survived ? "Certificate of Survival" : "Certificate of Decline", W / 2, 210);

    ctx.font = "italic 20px Georgia, serif";
    ctx.fillStyle = soft;
    ctx.fillText("awarded to", W / 2, 252);

    ctx.fillStyle = ink;
    ctx.font = "600 64px Georgia, serif";
    ctx.fillText(c.n, W / 2, 330);
    ctx.font = "400 26px Georgia, serif";
    ctx.fillStyle = soft;
    ctx.fillText(`${c.s.toUpperCase()} \u00b7 ${c.r == null ? "unranked" : "rank " + num(c.r)}`, W / 2, 368);

    /* garis pemisah dengan ornamen */
    ctx.strokeStyle = ink;
    ctx.lineWidth = 1;
    ctx.beginPath(); ctx.moveTo(140, 404); ctx.lineTo(W - 140, 404); ctx.stroke();
    ctx.fillStyle = ink;
    ctx.font = "18px Georgia, serif";
    ctx.fillText("\u2756", W / 2, 410);

    /* tiga kolom angka */
    const cols = [
      ["TWELVE-MONTH RETURN", signed(c.y, 1), survived ? live : dead],
      ["OFF ITS ALL-TIME HIGH", c.ad == null ? "n/a" : signed(c.ad, 1), dead],
      ["LISTED VALUE", usd(c.cap), ink],
    ];
    cols.forEach(([label, value, color], i) => {
      const x = W / 2 + (i - 1) * 300;
      ctx.textAlign = "center";
      ctx.fillStyle = faint;
      ctx.font = "600 15px Georgia, serif";
      ctx.fillText(label, x, 468);
      ctx.fillStyle = color;
      ctx.font = "600 44px Georgia, serif";
      ctx.fillText(value, x, 520);
    });

    ctx.fillStyle = soft;
    ctx.font = "italic 19px Georgia, serif";
    ctx.fillText(
      survived
        ? "still listed, and worth more than it was a year ago."
        : "still listed, and worth less than it was a year ago.",
      W / 2, 590);

    ctx.fillStyle = faint;
    ctx.font = "15px Georgia, serif";
    const when = state.data && state.data.built_at_iso ? state.data.built_at_iso.slice(0, 10) : "";
    ctx.fillText(`Record of ${when} \u00b7 sha256 ${state.data ? state.data.digest.slice(0, 12) : ""}\u2026 \u00b7 anchored on Solana devnet`, W / 2, 650);
    ctx.font = "italic 14px Georgia, serif";
    ctx.fillText("A picture of the record, not investment advice. The audit is frozen; the market is not.", W / 2, 676);

    ctx.textAlign = "left";
  }

  /* ============================================================ verifikasi */
  function initVerify() {
    const run = $("verify-run");
    const out = $("verify-result");
    const steps = $("verify-steps");
    const add = (html) => {
      const li = document.createElement("li");
      li.innerHTML = html;
      steps.appendChild(li);
      return li;
    };
    const hexOf = async (text) => {
      const buf = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
      return [...new Uint8Array(buf)].map((b) => b.toString(16).padStart(2, "0")).join("");
    };
    async function memoDigest(signature) {
      const res = await fetch("https://api.devnet.solana.com", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({
          jsonrpc: "2.0", id: 1, method: "getTransaction",
          params: [signature, { encoding: "json", maxSupportedTransactionVersion: 0 }],
        }),
      });
      const payload = await res.json();
      const tx = payload.result;
      if (!tx) return { digest: null, reason: "transaction not found on devnet" };
      if (tx.meta && tx.meta.err) return { digest: null, reason: "transaction failed onchain" };
      const line = ((tx.meta && tx.meta.logMessages) || []).find((l) => /Memo \(len \d+\)/.test(l));
      const m = line && line.match(/sha256:([0-9a-f]{64})/);
      return { digest: m ? m[1] : null, reason: m ? null : "no sha256 memo in that transaction" };
    }
    run.addEventListener("click", async () => {
      run.disabled = true;
      out.className = "verify-result";
      out.textContent = "working\u2026";
      steps.innerHTML = "";
      try {
        const canonical = await fetch("canonical.json", { cache: "no-store" }).then((r) => r.text());
        const recomputed = await hexOf(canonical);
        const pageDigest = state.data.digest;
        add(`Recomputed SHA-256 of the dataset in this browser: <b>${recomputed.slice(0, 16)}\u2026</b>`);
        add(`Digest this page renders: <b>${pageDigest.slice(0, 16)}\u2026</b> \u2014 ${recomputed === pageDigest ? "identical" : "DIFFERENT"}`);
        const anchor = state.data.anchor;
        if (!anchor) {
          add("No onchain anchor is recorded for this edition.");
          out.textContent = recomputed === pageDigest
            ? "The page is internally consistent, but nothing is anchored to compare it with."
            : "MISMATCH inside the page itself.";
          out.classList.add(recomputed === pageDigest ? "" : "bad");
          return;
        }
        add(`Anchored transaction: <b>${anchor.signature.slice(0, 12)}\u2026</b> \u2014 <a href="${anchor.explorer}" target="_blank" rel="noopener">Solana Explorer</a>`);
        add("Reading the memo back from devnet\u2026");
        const memo = await memoDigest(anchor.signature);
        const last = steps.lastElementChild;
        if (!memo.digest) {
          last.innerHTML = `Memo could not be read: <b>${memo.reason}</b>`;
          out.textContent = "Could not verify onchain.";
          out.classList.add("bad");
          return;
        }
        last.innerHTML = `Memo held by the cluster: <b>${memo.digest.slice(0, 16)}\u2026</b>`;
        const pageMatchesAnchor = pageDigest === memo.digest;
        add(`Rendered digest vs onchain memo: <b>${pageMatchesAnchor ? "MATCH" : "MISMATCH"}</b>`);
        if (recomputed === pageDigest && pageMatchesAnchor) {
          out.textContent = "MATCH: this page is the anchored edition, and the dataset recomputes to the same hash.";
          out.classList.add("ok");
        } else if (recomputed === pageDigest && !pageMatchesAnchor) {
          out.textContent = "MISMATCH: the dataset is intact, but this build is newer than the anchored edition.";
          out.classList.add("bad");
        } else {
          out.textContent = "MISMATCH: the dataset does not reproduce the rendered digest.";
          out.classList.add("bad");
        }
      } catch (err) {
        out.textContent = "Verification failed: " + err.message;
        out.classList.add("bad");
      } finally {
        run.disabled = false;
      }
    });
  }

  /* ================================================================ ticker */
  async function initTicker() {
    const strip = $("ticker-strip");
    if (!strip) return;
    const body = strip.querySelector(".ticker-items");
    const stamp = strip.querySelector(".ticker-stamp");
    const snapshotAt = state.data && state.data.built_at_iso
      ? new Date(state.data.built_at_iso) : null;
    const byId = new Map(state.coins.map((c) => [c.id, c]));
    const THRESHOLDS = [25, 50, 75, 90];

    async function tick() {
      try {
        const res = await fetch(
          "https://api.coingecko.com/api/v3/coins/markets?vs_currency=usd&order=market_cap_desc&per_page=50&page=1&price_change_percentage=24h",
          { cache: "no-store" });
        if (!res.ok) throw new Error("HTTP " + res.status);
        const live = await res.json();
        const now = new Date();
        const items = [];
        const crossed = [];
        for (const row of live) {
          const snap = byId.get(row.id);
          if (!snap || snap.p == null || !row.current_price) continue;
          const delta = row.current_price / snap.p - 1;
          items.push(`${row.symbol.toUpperCase()} ${usd(row.current_price)} <em>${signed(delta * 100, 1)} vs the audit</em>`);
          if (snap.y != null) {
            const yearAgo = snap.p / (1 + snap.y / 100);
            const yNow = (row.current_price / yearAgo - 1) * 100;
            for (const th of THRESHOLDS) {
              if (snap.y >= -th && yNow < -th) crossed.push(`${row.symbol.toUpperCase()} past \u2212${th}%`);
            }
          }
        }
        const top = items.slice(0, 6).join(" \u00b7 ");
        body.innerHTML = top +
          (crossed.length ? ` \u00b7 <b>${crossed.slice(0, 3).join(", ")}</b>` : "");
        const snapTxt = snapshotAt
          ? snapshotAt.toLocaleString("en-GB", { dateStyle: "medium", timeStyle: "short", timeZone: "UTC" }) + " UTC"
          : "earlier";
        stamp.textContent = `updated ${now.toLocaleString("en-GB", { timeStyle: "medium", timeZone: "UTC" })} UTC \u00b7 prices CoinGecko now, audit frozen at ${snapTxt}`;
        strip.classList.remove("ticker-down");
      } catch (err) {
        body.textContent = "the live wire is quiet";
        stamp.textContent = `live prices unavailable (${err.message}) \u00b7 the audit below is unaffected`;
        strip.classList.add("ticker-down");
      }
    }
    tick();
    setInterval(tick, 120000);
  }

  boot().catch((err) => {
    console.error(err);
    const hint = document.createElement("p");
    hint.style.cssText = "margin:1rem 0;font-family:Georgia,serif;font-size:0.9rem";
    hint.textContent = "The interactive features need the page served over http(s): "
      + "run `python3 -m http.server` in this folder and open http://localhost:8000. ("
      + "Browsers block local file reads, so file:// cannot load the dataset.)";
    const strip = document.getElementById("ticker-strip");
    if (strip) strip.after(hint); else document.body.prepend(hint);
  });
})();
