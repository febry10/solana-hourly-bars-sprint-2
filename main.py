"""Washout Rotation bot for the Free Solana Hourly Bars Sprint II.

bars-replay/v1, Python 3.13, long only, no leverage, deterministic: every
decision is a pure function of the bars and account state the harness hands
over (no clock, no environment, no randomness, no network).

Idea, from the live top 1-5 of this sprint (mean-reversion dip buyers with
guards: "Washout/Dip Rotation", "Bounce Buyer II ... with Cooldown",
"Washed-out rebound hunter"): in this universe the money is in buying the
washout AFTER the knife stops, not in catching the fall itself, and in
rotating into whichever symbol washed out deepest.

Sleeve W - WASHOUT (the earner): a symbol qualifies when it is washed out
over 24h (close WASH_PCT or more below its 24h high, or a sharp 6h dip) AND
the tape has stopped falling (last bar not a big down bar, close ticking back
up or RSI(14) ticking up from oversold) AND price is hugging the lower
Bollinger band (%b low). Candidates are ranked by washout depth and the
deepest fill the free slots first (rotation). Each position is capped at
WASH_SIZE_BPS of equity, at most MAX_WASH open. Exits: take profit, stop
loss, max hold, trailing exit once up and giving back, or RSI overheated.

Sleeve T - TREND (small, for trade flow in rising tapes): a confirmed
uptrend (close above EMA-12, EMA-12 above EMA-26, 6h return positive, RSI
in band) at a small size, with its own TP / stop / hold / trailing exits.

Guards: a per-symbol COOLDOWN after an exit (longer after a stop-out, so a
symbol that just stopped us cannot be re-bought into the same slide);
every order respects caps.max_weight_bps, the cash on hand, and
fees.min_notional_quote_units; sells are emitted before buys and never fund
a buy in the same reply; cash is the default when nothing qualifies.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

# ---------------------------------------------------------------- parameters
WASH_PCT = 0.06          # 24h washout depth that arms a washout entry
WASH_DIP6 = 0.045        # alternative arm: 6h dip this deep + 24h return <= -5%
WASH_RET24_MAX = -0.05   # 24h return ceiling for the DIP6 arm
WASH_PCTB_MAX = 0.35     # Bollinger %b ceiling for a washout entry
DEEP_WASH = 0.09         # washout this deep may enter without a bounce tick
WASH_SIZE_BPS = 2500     # equity share per washout position (cap is 2500)
MAX_WASH = 4             # max washout positions open at once
WASH_TP = 0.05           # take profit, value / cost
WASH_STOP = 0.04         # stop loss, value / cost
WASH_HOLD = 24           # max bars held
WASH_TRAIL_TRIGGER = 0.03   # trailing arms once up this much
WASH_TRAIL_GIVEBACK = 0.01  # exit after giving back this much from the peak
WASH_RSI_EXIT = 75       # exit when RSI(14) reaches this (overheated bounce)
COOLDOWN_STOP = 6        # bars to skip a symbol after a stop-loss exit
COOLDOWN_TP = 2          # bars to skip a symbol after a take-profit exit
COOLDOWN_TIME = 3        # bars to skip a symbol after a time/trailing exit
KNIFE_MAX_DROP = 0.02    # last bar must not have fallen more than this
TREND_ENABLED = True
TREND_SIZE_BPS = 400
MAX_TREND = 2
TREND_MIN_RET6 = 0.01
TREND_RSI_LO = 55
TREND_RSI_HI = 70
TREND_TP = 0.03
TREND_STOP = 0.02
TREND_HOLD = 16
TREND_TRAIL_TRIGGER = 0.05
TREND_TRAIL_GIVEBACK = 0.015
BUY_SLIPPAGE_BPS = 150
SELL_SLIPPAGE_BPS = 300
MIN_HISTORY = 30         # closes needed: Bollinger 20 + RSI 14 + 24h return
RSI_BARS = 14
BAND_BARS = 20
BAND_SIGMAS = 2.0


# ---------------------------------------------------------------- per-symbol series
class Series:
    """Rolling per-symbol state: closes, RSI(14), Bollinger %b, EMA-12/26."""

    def __init__(self):
        self.closes = []        # raw closes (floats), oldest first, capped at 64
        self.typical = []       # typical prices (h+l+c)/3, capped at BAND_BARS
        self.first = []         # first RSI_BARS changes while averages unset
        self.gain = None
        self.loss = None
        self.prev_rsi = None
        self.rsi = None
        self.ema12 = None
        self.ema26 = None

    def push(self, bar):
        c = float(bar["c"])
        prev = self.closes[-1] if self.closes else None
        self.closes.append(c)
        if len(self.closes) > 64:
            self.closes.pop(0)
        self.typical.append((float(bar["h"]) + float(bar["l"]) + c) / 3.0)
        if len(self.typical) > BAND_BARS:
            self.typical.pop(0)
        k12 = 2.0 / 13.0
        k26 = 2.0 / 27.0
        self.ema12 = c if self.ema12 is None else c * k12 + self.ema12 * (1.0 - k12)
        self.ema26 = c if self.ema26 is None else c * k26 + self.ema26 * (1.0 - k26)
        if prev is not None:
            change = c - prev
            if self.gain is None or self.loss is None:
                self.first.append(change)
                if len(self.first) == RSI_BARS:
                    self.gain = sum(x for x in self.first if x > 0) / RSI_BARS
                    self.loss = sum(-x for x in self.first if x < 0) / RSI_BARS
            else:
                up = change if change > 0 else 0.0
                down = -change if change < 0 else 0.0
                self.gain = (self.gain * (RSI_BARS - 1) + up) / RSI_BARS
                self.loss = (self.loss * (RSI_BARS - 1) + down) / RSI_BARS
            if self.gain is not None and self.loss is not None:
                moved = self.gain + self.loss
                self.prev_rsi = self.rsi
                self.rsi = 50.0 if moved == 0 else 100.0 * self.gain / moved

    def close_at(self, back):
        i = len(self.closes) - 1 - back
        return None if i < 0 else self.closes[i]

    def high_over(self, bars):
        window = self.closes[-bars:] if len(self.closes) >= bars else self.closes
        return max(window) if window else None

    def pct_b(self):
        """Bollinger %b of the latest typical price, or None before BAND_BARS."""
        if len(self.typical) < BAND_BARS:
            return None
        mean = sum(self.typical) / BAND_BARS
        var = sum((x - mean) ** 2 for x in self.typical) / BAND_BARS
        sd = var ** 0.5
        if sd == 0:
            return 0.5
        upper = mean + BAND_SIGMAS * sd
        lower = mean - BAND_SIGMAS * sd
        return (self.typical[-1] - lower) / (upper - lower)


SERIES = {}


def get_series(symbol):
    s = SERIES.get(symbol)
    if s is None:
        s = Series()
        SERIES[symbol] = s
    return s


# ---------------------------------------------------------------- positions
class Held:
    __slots__ = ("sleeve", "entry_seq", "peak")

    def __init__(self, sleeve, entry_seq):
        self.sleeve = sleeve
        self.entry_seq = entry_seq
        self.peak = 0.0


HELD = {}            # symbol -> Held
PENDING_EXIT = {}    # symbol -> cooldown bars to apply once the position is gone
COOLDOWN_UNTIL = {}  # symbol -> seq before which re-entry is blocked


def ret_vs_cost(state, symbol, qty, cost):
    if cost == 0:
        return 0.0
    return state.value(symbol, qty) / cost - 1.0


def on_batch(state, batch):
    for bar in batch["bars"]:
        get_series(bar["symbol"]).push(bar)
    if state.warming_up:
        return []
    fresh = {bar["symbol"] for bar in batch["bars"]}
    fees = state.hello["fees"]
    caps = state.hello["caps"]
    min_notional = int(fees["min_notional_quote_units"])

    # Drop records for positions that are gone; apply the exit cooldown.
    for symbol in list(HELD):
        if symbol not in state.positions:
            cd = PENDING_EXIT.pop(symbol, COOLDOWN_TIME)
            COOLDOWN_UNTIL[symbol] = state.seq + cd
            del HELD[symbol]
    for symbol in list(PENDING_EXIT):
        if symbol not in state.positions:
            del PENDING_EXIT[symbol]

    # ---- exits first: every held position is re-checked on every bar.
    sells = []
    wash_count = 0
    trend_count = 0
    for symbol, pos in state.positions.items():
        rec = HELD.get(symbol)
        if rec is None:
            rec = Held("wash", state.seq)
            HELD[symbol] = rec
        if rec.sleeve == "wash":
            wash_count += 1
        else:
            trend_count += 1
        r = ret_vs_cost(state, symbol, pos.qty, pos.cost)
        if r > rec.peak:
            rec.peak = r
        if rec.sleeve == "wash":
            tp, stop, hold = WASH_TP, WASH_STOP, WASH_HOLD
            trig, give = WASH_TRAIL_TRIGGER, WASH_TRAIL_GIVEBACK
        else:
            tp, stop, hold = TREND_TP, TREND_STOP, TREND_HOLD
            trig, give = TREND_TRAIL_TRIGGER, TREND_TRAIL_GIVEBACK
        s = SERIES.get(symbol)
        rsi_hot = s is not None and s.rsi is not None and rec.sleeve == "wash" and s.rsi >= WASH_RSI_EXIT
        reason = None
        if r >= tp:
            reason = COOLDOWN_TP
        elif r <= -stop:
            reason = COOLDOWN_STOP
        elif state.seq - rec.entry_seq >= hold:
            reason = COOLDOWN_TIME
        elif rec.peak >= trig and r <= rec.peak - give:
            reason = COOLDOWN_TIME
        elif rsi_hot:
            reason = COOLDOWN_TP
        if reason is not None:
            PENDING_EXIT[symbol] = reason
            sells.append({"side": "sell", "symbol": symbol, "qty": pos.qty,
                          "max_slippage_bps": SELL_SLIPPAGE_BPS})

    # ---- entries: rank washout candidates by depth, deepest first.
    buys = []
    cash_left = state.cash
    orders_left = caps["max_orders_per_bar"] - len(sells)
    candidates = []  # (washout depth, symbol, sleeve)
    if orders_left > 0:
        for info in state.hello["symbols"]:
            symbol = info["symbol"]
            if symbol not in fresh or symbol in state.positions:
                continue
            s = SERIES.get(symbol)
            if s is None or len(s.closes) < MIN_HISTORY:
                continue
            if state.seq < COOLDOWN_UNTIL.get(symbol, -1):
                continue
            c = s.closes[-1]
            if c <= 0:
                # Defensive: a non-positive close cannot price a washout or
                # trend entry (ratios vs hi24/c24 would be meaningless).
                continue
            prev = s.close_at(1)
            if prev is None:
                continue
            hi24 = s.high_over(24)
            hi6 = s.high_over(6)
            c24 = s.close_at(24)
            c6 = s.close_at(6)
            if hi24 is None or hi6 is None or c24 is None or c6 is None:
                continue
            wash24 = c / hi24 - 1.0
            dip6 = c / hi6 - 1.0
            ret24 = c / c24 - 1.0
            ret6 = c / c6 - 1.0
            ret1 = c / prev - 1.0
            pctb = s.pct_b()
            bounce = c > prev
            rsi_up = (s.rsi is not None and s.prev_rsi is not None
                      and s.rsi > s.prev_rsi and s.rsi < 55)
            confirmed = bounce or rsi_up or wash24 <= -DEEP_WASH
            knife_stopped = ret1 > -KNIFE_MAX_DROP
            washed_out = (wash24 <= -WASH_PCT or
                          (dip6 <= -WASH_DIP6 and ret24 <= WASH_RET24_MAX))
            if (washed_out and knife_stopped and confirmed
                    and pctb is not None and pctb <= WASH_PCTB_MAX
                    and wash_count < MAX_WASH):
                candidates.append((wash24, symbol, "wash"))
            elif TREND_ENABLED and trend_count < MAX_TREND:
                uptrend = (s.ema12 is not None and s.ema26 is not None
                           and c > s.ema12 and s.ema12 > s.ema26
                           and ret6 > TREND_MIN_RET6
                           and s.rsi is not None
                           and TREND_RSI_LO <= s.rsi <= TREND_RSI_HI)
                if uptrend:
                    candidates.append((0.0, symbol, "trend"))

    # Washout candidates first (deepest washout first), then trend.
    candidates.sort(key=lambda t: (0 if t[2] == "wash" else 1, t[0]))
    for _depth, symbol, sleeve in candidates:
        if orders_left <= 0:
            break
        if sleeve == "wash":
            if wash_count >= MAX_WASH:
                continue
            size_bps = WASH_SIZE_BPS
        else:
            if trend_count >= MAX_TREND:
                continue
            size_bps = TREND_SIZE_BPS
        notional = size_bps * state.equity // 10000
        room = state.weight_room(symbol)
        if notional > room:
            notional = room
        if notional > cash_left:
            notional = cash_left
        if notional <= 0 or notional < min_notional:
            continue
        buys.append({"side": "buy", "symbol": symbol,
                     "notional_quote_units": notional,
                     "max_slippage_bps": BUY_SLIPPAGE_BPS})
        cash_left -= notional
        orders_left -= 1
        HELD[symbol] = Held(sleeve, state.seq)
        if sleeve == "wash":
            wash_count += 1
        else:
            trend_count += 1

    return sells + buys


makefun_bars.run(on_batch)
