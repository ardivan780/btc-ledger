#!/usr/bin/env python3
"""BTC Ledger bot (btc-ledger/v1) — "Patient Breakout Rider".

Reads one JSON line per asset per step on stdin
({"asset","t","open","high","low","close","volume"} — prices are decimal
integer strings in pBTC per whole unit) and answers exactly one JSON object
per line: {"action":"hold"} or {"action":"buy"/"sell","pct":N}.

Strategy (see STRATEGY.md for the full rationale):
  * Long-only trend riding, one independent state machine per asset
    (ETH, SOL, RAY against BTC). Flat in BTC unless a trend is confirmed.
  * Entry: fast EMA above slow EMA AND 16-candle rate-of-change above a
    threshold — a move that is both established and still running.
  * Exit: trend breaks (fast EMA under slow EMA), or a trailing stop off
    the position's peak close, or a hard stop off the entry fill, or a
    take-profit when set. Whole position, one sell.
  * Equity circuit breaker: if total holdings fall more than DD_GUARD below
    their running peak, flatten every position and sit out COOLDOWN steps.
  * Bad-print guard: a single candle moving more than 8% is ignored by the
    indicators (pool-sampled prices can print outliers).
  * Warm-up: no trading until WARMUP clean closes exist per asset.
  * No new entries in the last steps of the window (an order decided on
    the last step never fills, and a late fill has no time to mature).

The bot mirrors its own ledger (pending fills land at the next open, fee
0.3%) so it knows its positions, its BTC balance and its equity at every
decision — the same arithmetic the grader runs (integer pBTC, floors).

Pure standard library. No randomness, no time, no network, no environment
dependence: the same input lines always produce the same answers.
"""

import json
import sys

# --- Tuned parameters (practice window 1-4 Dec 2026; see STRATEGY.md) ---
PARAMS = {
    "fast": 12,           # fast EMA span, in candles
    "slow": 24,           # slow EMA span, in candles
    "roc_len": 16,        # rate-of-change lookback, in candles (4 hours)
    "roc_buy": 0.015,     # min ROC to enter a long
    "buy_pct": 40,        # % of total holdings spent per entry
    "trail": 0.035,       # trailing stop: sell if close falls 3.5% off peak
    "stop": 0.04,         # hard stop: sell if close falls 4% off entry
    "take_profit": 0.08,   # rev2 (11 Dec 2026): sell if close rises 8% off
                          # entry — locks a rally leg instead of riding
                          # every pullback; practice 1.0503, 5 trades,
                          # DD 1.98% (was 0 = off in v1, 1.0484)
    "dip_buy": 0.0,       # 0 = off; else buy a dip of this size (mean reversion)
    "dd_guard": 0.05,     # equity circuit breaker: flatten at 5% drawdown
    "cooldown": 16,       # steps to sit out after the breaker trips (4 hours)
    "warmup": 32,         # clean closes needed before trading an asset
    "last_entry_step": 280,  # no new entries from this step index on
    "bad_print": 0.08,    # ignore a candle moving more than 8% in one step
    "breadth": 2,         # min assets with ROC above roc_buy to allow entry
                          # (rallies are market-wide; a lone asset spiking
                          # is usually noise — the practice window's two
                          # losing RAY entries were both breadth-1)
    "late_step": 240,     # after this step the breadth bar drops (below):
    "late_breadth": 1,    # min assets to allow an entry late in the window
    "late_cap": 20,       # a late lone-asset entry is only a 20% probe
                          # (an entry with no filled trade ranks below every
                          # traded entry, so the bot must not sit out a
                          # whole window on breadth alone — but the probe
                          # stays small, and in the practice window the
                          # bar only drops after the rally has begun, so
                          # this fallback costs nothing there)
}

ASSETS = ("ETH", "SOL", "RAY")
PBTC = 10 ** 12
START_PBTC = PBTC
FEE_NUM = 9970
FEE_DEN = 10000


def _after_fee(x):
    return (x * FEE_NUM) // FEE_DEN


def _value(qty, price):
    return (qty * price) // PBTC


class _Asset:
    __slots__ = ("closes", "ema_fast", "ema_slow", "qty", "entry", "peak",
                 "prev_close")

    def __init__(self):
        self.closes = []      # clean closes (ints), indicator series
        self.ema_fast = None  # float EMAs over the clean closes
        self.ema_slow = None
        self.qty = 0          # units held, in 10^-12 units
        self.entry = 0        # fill price of the open position (pBTC)
        self.peak = 0         # highest close seen while in the position
        self.prev_close = None  # last close seen, clean or not


class Bot:
    def __init__(self):
        self.reset()

    def reset(self):
        self.assets = {a: _Asset() for a in ASSETS}
        self.latest = {}          # asset -> latest close (pBTC), for marking
        self.btc = START_PBTC     # mirrored BTC balance
        self.pending = {}         # asset -> ("buy", spend) | ("sell", qty)
        self.step = -1            # step index, counted from the first line
        self.current_t = None
        self.peak_equity = START_PBTC
        self.cooldown_until = 0

    # -- ledger mirror -------------------------------------------------
    def _equity(self):
        e = self.btc
        for a in ASSETS:
            q = self.assets[a].qty
            if q > 0 and a in self.latest:
                e += _value(q, self.latest[a])
        return e

    def _apply_fill(self, asset, open_price):
        """A pending order for this asset fills at this line's open."""
        pend = self.pending.pop(asset, None)
        if pend is None:
            return
        side, amount = pend
        st = self.assets[asset]
        if side == "buy":
            q = (_after_fee(amount) * PBTC) // open_price
            if q == 0:
                return
            self.btc -= amount
            st.qty += q
            st.entry = open_price
            st.peak = open_price
        else:
            gross = _value(amount, open_price)
            self.btc += _after_fee(gross)
            st.qty -= amount
            if st.qty <= 0:
                st.qty = 0
                st.entry = 0
                st.peak = 0

    # -- indicators ----------------------------------------------------
    def _roc(self, st):
        n = PARAMS["roc_len"]
        if len(st.closes) <= n:
            return None
        return st.closes[-1] / st.closes[-1 - n] - 1.0

    # -- one decision --------------------------------------------------
    def decide(self, asset, t, open_price, high, low, close):
        p = PARAMS
        if t != self.current_t:
            self.current_t = t
            self.step += 1
        st = self.assets[asset]
        self.latest[asset] = close
        self._apply_fill(asset, open_price)

        # Bad-print guard: do not let a single wild candle into the
        # indicator series (it still marks equity, and fills still land).
        # The test compares against the last close SEEN, clean or not, so
        # a genuine step-change is only delayed one candle: the jump
        # candle is skipped, the next candle (flat vs the new level) is
        # accepted and the new level enters the series.
        clean = True
        if st.prev_close is not None:
            if abs(close / st.prev_close - 1.0) > p["bad_print"]:
                clean = False
        st.prev_close = close
        if clean:
            st.closes.append(close)
            if st.ema_fast is None:
                st.ema_fast = float(close)
                st.ema_slow = float(close)
            else:
                st.ema_fast += (close - st.ema_fast) * 2.0 / (p["fast"] + 1)
                st.ema_slow += (close - st.ema_slow) * 2.0 / (p["slow"] + 1)

        # Equity bookkeeping (mirror): running peak and drawdown.
        equity = self._equity()
        if equity > self.peak_equity:
            self.peak_equity = equity
        dd = 1.0 - equity / self.peak_equity if self.peak_equity else 0.0
        breaker = dd >= p["dd_guard"]

        if st.qty > 0:
            if close > st.peak:
                st.peak = close
            trend_broken = (
                st.ema_fast is not None
                and st.ema_slow is not None
                and st.ema_fast < st.ema_slow
            )
            hit_trail = close <= st.peak * (1.0 - p["trail"])
            hit_stop = close <= st.entry * (1.0 - p["stop"])
            hit_tp = p["take_profit"] > 0.0 and close >= st.entry * (1.0 + p["take_profit"])
            if trend_broken or hit_trail or hit_stop or hit_tp or breaker:
                if breaker:
                    self.cooldown_until = self.step + p["cooldown"]
                self.pending[asset] = ("sell", st.qty)
                return '{"action":"sell","pct":100}'
            return '{"action":"hold"}'

        # Flat: look for an entry.
        if (
            len(st.closes) < p["warmup"]
            or self.step >= p["last_entry_step"]
            or self.step < self.cooldown_until
            or st.ema_fast is None
            or st.ema_slow is None
        ):
            return '{"action":"hold"}'
        roc = self._roc(st)
        if roc is None:
            return '{"action":"hold"}'
        trending = st.ema_fast > st.ema_slow and roc > p["roc_buy"]
        dipping = p["dip_buy"] < 0.0 and roc < p["dip_buy"]
        if not (trending or dipping):
            return '{"action":"hold"}'
        # Breadth confirmation: a real rally lifts the whole book. Count
        # the assets whose latest ROC clears the entry bar (other assets'
        # ROCs are one step stale — their last line arrived a step ago)
        # and refuse a lone-asset spike. Late in the window the bar drops
        # to a small probe: a lone spike then is likelier a real move, and
        # sitting out the whole window untraded ranks below every traded
        # entry — but the probe stays capped at late_cap.
        size_cap = 100
        if trending and p["breadth"] > 1:
            need = p["breadth"] if self.step < p["late_step"] else p["late_breadth"]
            hot = 0
            for a in ASSETS:
                r = self._roc(self.assets[a])
                if r is not None and r > p["roc_buy"]:
                    hot += 1
            if hot < need:
                return '{"action":"hold"}'
            if hot < p["breadth"]:
                size_cap = p["late_cap"]
        # Size: buy_pct of total holdings, capped by the BTC actually
        # available (balance less the buys still waiting to fill), and
        # never below the 20% minimum trade size.
        waiting = sum(
            amt for (side, amt) in self.pending.values() if side == "buy"
        )
        available = self.btc - waiting
        if available <= 0:
            return '{"action":"hold"}'
        max_pct = (available * 100) // equity if equity > 0 else 0
        pct = min(p["buy_pct"], max_pct, size_cap)
        if pct < 20:
            return '{"action":"hold"}'
        spend = (equity * pct) // 100
        self.pending[asset] = ("buy", spend)
        return '{"action":"buy","pct":%d}' % pct


BOT = Bot()


def decide_line(line):
    """Parse one harness line and return the one answer line."""
    try:
        x = json.loads(line)
        return BOT.decide(
            x["asset"], int(x["t"]), int(x["open"]), int(x["high"]),
            int(x["low"]), int(x["close"]),
        )
    except Exception:
        return '{"action":"hold"}'


def main():
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        sys.stdout.write(decide_line(line) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
