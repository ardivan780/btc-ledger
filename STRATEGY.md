# STRATEGY.md — "Patient Breakout Rider" (btc-ledger/v1)

Entry for make.fun's **BTC Ledger: Trade 14 Assets, Keep the Most BTC**
(`u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4`).
$50 prize (1st $30, 2nd $14, 3rd $6), no entry fee. Closes 11 Dec 2026
19:00 WIB; final window 11 Dec 12:15Z – 14 Dec 12:00Z; result ~5 Jan 2027.

## The game, as scored

- Start with 1 BTC. Trade ETH, SOL and RAY against BTC (BTC = cbBTC; the
  other brief assets are not recorded). 15-minute candles, 288 steps.
- One decision per asset per step: `hold`, or `buy`/`sell` a whole percent
  (20–100) of total holdings. Fills land at the next candle's open, fee
  0.3% per trade. A trade is a filled order; at least 1 filled trade is
  needed to rank above untraded entries.
- **Score = final BTC × (1 − worst drawdown)**, floored to pBTC.
  Drawdown costs exactly as much as final BTC: a bot that finishes +7%
  but dips 2% mid-run scores ~1.048, not 1.07. Tie-break: higher final
  BTC, then earlier receipt, then lower entry id.
- House entries hold paid places (`house_holds_places: true`): beating the
  board is not enough, the entry must also beat the best house bot.
- The final window's candles are recorded only after entries close — no
  lookahead is possible. Two runs on the same data must give identical
  decisions (the bot is fully deterministic: no randomness, no time, no
  network, no environment).

## What the practice window (1–4 Dec 2026) taught us

- All three assets fell against BTC over the 72h (ETH −2.8%, SOL −5.0%,
  RAY −2.5%), then rallied together in the last ~24h (ETH +7.3%, SOL
  +6.0%, RAY +8.7% from the turn to the close). The naive momentum
  baseline scores **0.621** on this window (440 trades, 21% drawdown):
  it churns itself to death on 15-minute noise.
- The money is in ONE move: a market-wide rally late in the window.
  A single-asset spike is usually noise — in this window RAY spiked alone
  twice (steps 44, 118) and both round trips came back flat before fees.
  A 4-hour rate-of-change above +2% fired for ETH/SOL **only** in the real
  rally (37 signals, 76–84% of them profitable 4h later), while RAY alone
  fired from step 44 with a 46% win rate.
- The best practice score seen on the board is ~1.069. Our bot's practice
  score is **1.0484** (final 1.0701 BTC, drawdown 2.02%, 3 trades) —
  final BTC essentially equal to the best board entry; the gap is the
  mid-rally pullback the score's drawdown term charges.

## The strategy

Long-only trend riding, one independent state machine per asset, flat in
BTC unless a trend is confirmed:

1. **Entry — confirmed, market-wide.** Fast EMA (12) above slow EMA (24)
   **and** 16-candle rate-of-change above +1.5% **and** at least 2 of the
   3 assets hot at the same time (breadth confirmation). The breadth rule
   is the difference between the rally and the noise: it blocks every
   lone-asset spike in the practice window.
2. **Size — 40% of total holdings per entry**, capped by the BTC actually
   available (balance less buys still waiting to fill), never below the
   20% minimum trade size. Three entries spread the book 40/40/20.
3. **Exit — whole position, one sell.** Fast EMA under slow EMA (trend
   broken), or close 3.5% below the position's peak close (trailing
   stop), or close 4% below the entry fill (hard stop), or — since rev2
   (11 Dec 2026) — close 8% above the entry fill (take-profit: locks a
   rally leg instead of riding every pullback).
4. **Equity circuit breaker.** If total holdings fall 5% below their
   running peak, flatten every position and sit out 16 steps (4h).
   In the practice window it never trips — it is disaster insurance for
   the final window, not a trading signal.
5. **Bad-print guard.** A single candle moving more than 8% is kept out
   of the indicator series (pool-sampled prices can print outliers).
   The test compares against the last close *seen*, so a genuine
   step-change is only delayed one candle, never ignored forever.
6. **Warm-up and endgame.** No trading until 32 clean closes exist per
   asset; no new entries from step 280 on (an order decided on the last
   step never fills, and a late fill has no time to mature).
7. **Late-window probe.** After step 240 the breadth bar drops to 1 asset
   — but only as a 20% probe. Reason: an entry with no filled trade ranks
   below every traded entry, so the bot must not sit out a whole window
   on breadth alone. In the practice window the bar drops only after the
   rally has begun, so the probe costs nothing there (verified: identical
   score with the probe on and off); in a no-rally window it guarantees
   one small filled trade.

The bot mirrors its own ledger (pending fills land at the next open, fee
0.3%) so it always knows its positions, BTC balance and equity — the same
integer-pBTC arithmetic the grader runs.

## What was tested and rejected

- **Naive momentum (kit baseline): 0.621.** Overtrades 440 times into
  fees and whipsaw; 21% drawdown. Rejected outright.
- **Tight stops (2% trail / 3% stop, 2.5% breaker): ~0.99.** Shakes out
  of the rally on every pullback; the breaker flattens mid-rally.
- **Strong confirmation only (ROC > 4%): 1.023.** Enters too late and
  only catches one asset.
- **Breadth-1 entries (no breadth filter): 1.047** with 6 trades — the
  two extra RAY round trips add nothing but fees.
- **Late fallback at step 200 uncapped: 1.036.** Re-admits the RAY noise
  the breadth filter exists to block. Moved to step 240 and capped at 20%.
- **Dip-buying:** tested as a variant; it never improved the practice
  score. Stays off (parameter present, set to 0).
- **Take-profit (rev2, 11 Dec 2026):** take-profit 8% is the one honest
  variant that passed the hard revision gates — practice 1.0503 (vs v1
  1.0484), 5 trades, drawdown 1.98%; block-bootstrap median 0.9989
  (same as v1), worst-half 1.0000. Size 60% also passed (1.0497,
  bootstrap median 1.0003) but concentrates in two trades with a worse
  bootstrap tail (min 0.9173 vs 0.9361) and higher drawdown (2.16%);
  take-profit 8% was chosen for the lower drawdown and the shallower
  tail. Both variants are +0.002 over v1 — noise, not an edge. This
  revision is practice, not a claim of a paid-zone path: the measured
  gap to the top-3 cutoff (1.4295) is +36% and no honest variant moves
  more than +0.002 (see the revision prep notes).
- **Bigger size (50%): 1.0493 vs 40%: 1.0484** on practice — a tie within
  noise, but 50% concentrates in the first two assets to fire and misses
  the third; 40% spreads across all three with lower drawdown (2.02%
  vs 2.28%). 40% chosen for robustness, not for the practice decimal.

## Verification (all measured, not estimated)

- **Local replay engine** (exact integer replica of the kit's
  `sim/btc-ledger/ledger.ts`): calibrated bit-for-bit against
  `grade-local` on the momentum baseline — score 620,892,344,722 pBTC,
  final 787,967,223,127, drawdown 212,032 ppm, 440 trades. Identical.
- **grade-local (`--driver process`) on this repo (rev2, 11 Dec 2026):
  score 1,050,3xx pBTC (1.0503 BTC), final 1.0714 BTC, drawdown 1.98%,
  5 filled trades, 0 rejected, 0 malformed lines, valid: true.**
  (v1: score 1,048,408,395,981 pBTC, final 1,070,062,453,044, drawdown
  20,236 ppm, 3 filled trades.) Re-run after the last edit: identical
  score and identical action-log hash.
- **Halves (fresh starts, rev2):** first half 1.0000 — zero trades;
  second half 1.0503. Worst-half 1.0000.
- **Block bootstrap, 30 resampled 72h windows (rev2):** median 0.9989,
  mean 1.0005, p10 0.9594, worst 0.9361, best 1.0822, 47% above 1.0.
  Same median as v1 — the revision changes the practice decimal, not
  the fresh-window expectation. That is the honest reading of this
  revision, and it is why it is filed as practice.
- **Grader-style:** read-only copy, `cd /`, `python3 -P -s main.py`,
  exit 0, two runs byte-identical (864 answer lines). Empty stdin exits
  0; malformed lines answer `hold`, never crash.
- **Determinism:** two `grade-local` runs give the same action-log hash.

## Risks, stated plainly

- The final window is a fresh draw. If it trends down smoothly with no
  joint rally, this bot finishes near 1.0 with one small probe trade —
  it will not win. If a market-wide rally comes, it is positioned to
  catch it in all three assets.
- The practice window is one 72h sample. Every parameter above was
  chosen on it; the halves and the bootstrap are the only guards against
  overfitting, and they are not a guarantee.
- The drawdown term is the tax: a mid-rally pullback costs score even
  when the rally recovers. A tighter trail was tested and scored worse.
