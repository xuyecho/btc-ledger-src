# BTC Ledger bot: patient breakout regime holder (Python 3.13, stdlib only).
#
# Idea (see STRATEGY.md): the score is final BTC x (1 - worst drawdown), so
# fees and drawdowns punish churn far more than they reward catching every
# wiggle. This bot therefore trades rarely: it buys an asset only when the
# asset is making a genuine 12-hour breakout (12h return clearly positive AND
# the close near its 12h high), holds through ordinary noise, and exits only
# on a wide trailing stop or an equity drawdown guard. It never trades on
# 15-minute noise, never uses randomness or the wall clock, and every amount
# is an exact Python integer, mirroring the grader's ledger arithmetic.
#
# Protocol (agent-fun/btc-ledger/v1): one JSON candle per stdin line, one JSON
# decision per stdout line, flushed before the next line is read:
#   in:  {"asset":"ETH","t":<close ms>,"open":"...","high":"...","low":"...","close":"...","volume":"0"}
#        prices are decimal integer strings in pBTC per whole unit.
#   out: {"action":"hold"} | {"action":"buy","pct":N} | {"action":"sell","pct":N}, N whole 20..100.
# An order decided on a line fills at the open of that asset's next candle.
# The bot therefore tracks its own ledger (BTC balance, quantities, pending
# orders) exactly as the engine does, so it knows its total holdings E, its
# equity, and whether a buy would be rejected for insufficient BTC.
#
# Steps are 15-minute closes; a step index is t // STEP_MS (t is always a
# multiple of 15 minutes), which stays correct even if an asset skips a step:
# a pending order settles only when that asset's next line is exactly one
# step later, otherwise the engine rejected it (no candle) and it is dropped.

import json
import sys

STEP_MS = 15 * 60_000
PBTC = 10 ** 12            # pBTC per BTC; also 10^-12 units per whole unit
START_PBTC = PBTC
FEE_NUM = 9970             # keep 99.7% after the 0.3% fee
FEE_DEN = 10000
UNIVERSE = ("ETH", "SOL", "RAY")

# --- strategy parameters (tuned on the practice window, then checked for
# --- robustness on the window's halves, on the time-reversed window, and on
# --- synthetic bear/crash windows; see STRATEGY.md for the numbers).
LOOKBACK = 48              # steps (12h) for the momentum / breakout window
BUY_MOMENTUM_PM = 15       # enter only when the 12h return is >= +1.5%
NEAR_HIGH_PM = 3           # ... and the close is within 0.3% of the 12h high
BUY_PCT = 30               # % of total holdings per entry (one asset)
TRAIL_PM = 60              # exit when the close falls 6% below the position peak
MIN_HOLD = 8               # steps a position must be held before an exit
COOLDOWN = 16              # steps to wait after a sell before re-entering
DD_GUARD_PM = 20           # equity drawdown (2% from peak) -> liquidate all
DD_PAUSE = 24              # steps to pause entries after a guard trigger

HOLD = {"action": "hold"}


def after_fee(x):
    return (x * FEE_NUM) // FEE_DEN


class Bot:
    def __init__(self):
        self.closes = {a: [] for a in UNIVERSE}
        self.held = {a: False for a in UNIVERSE}
        # asset -> (side, step decided, amount) or None; amount is the spend
        # (buy) or the quantity (sell) the engine will use at the fill.
        self.pend = {a: None for a in UNIVERSE}
        self.pos_peak = {a: None for a in UNIVERSE}
        self.entry_step = {a: -10 ** 9 for a in UNIVERSE}
        self.last_sell = {a: -10 ** 9 for a in UNIVERSE}
        self.btc = START_PBTC
        self.qty = {a: 0 for a in UNIVERSE}
        self.latest = {}
        self.equity_peak = START_PBTC
        self.pause_until = -1
        self.pending_buys = 0      # pBTC committed to buys waiting to fill

    # -- internal ledger: settle a pending order for this asset -----------
    def _settle(self, k, cd):
        a = cd["asset"]
        p = self.pend[a]
        if p is None:
            return
        side, k0, amt = p
        if k == k0 + 1:
            # Filled at this candle's open, exactly as the engine fills it.
            if side == "buy":
                self.pending_buys -= amt
                q = (after_fee(amt) * PBTC) // cd["o"]
                if q > 0:
                    self.btc -= amt
                    self.qty[a] += q
                    self.held[a] = True
                    self.pos_peak[a] = cd["c"]
                    self.entry_step[a] = k
            else:
                gross = (amt * cd["o"]) // PBTC
                self.btc += after_fee(gross)
                self.qty[a] -= amt
                if self.qty[a] <= 0:
                    self.held[a] = False
                    self.pos_peak[a] = None
        # Any other step means the engine rejected the order (no candle at
        # the next step); nothing changed, just drop it.
        self.pend[a] = None

    def _equity(self):
        e = self.btc
        for a, q in self.qty.items():
            if q > 0:
                e += (q * self.latest[a]) // PBTC
        return e

    def _try_buy(self, k, cd, size):
        a = cd["asset"]
        if self.pend[a] is not None:
            return HOLD
        busy = sum(self.held.values()) + sum(
            1 for x in self.pend.values() if x is not None and x[0] == "buy")
        if busy >= len(UNIVERSE):
            return HOLD
        eq = self._equity()
        avail = self.btc - self.pending_buys
        if avail <= 0:
            return HOLD
        spend = eq * size // 100
        if spend > avail:
            size = avail * 100 // eq
            if size < 20:
                return HOLD
            spend = eq * size // 100
        self.pending_buys += spend
        self.pend[a] = ("buy", k, spend)
        return {"action": "buy", "pct": size}

    def _sell_all(self, k, cd):
        a = cd["asset"]
        self.last_sell[a] = k
        self.pend[a] = ("sell", k, self.qty[a])
        return {"action": "sell", "pct": 100}

    # -- one decision ------------------------------------------------------
    def decide(self, k, cd):
        a = cd["asset"]
        self.latest[a] = cd["c"]
        self._settle(k, cd)
        hist = self.closes[a]
        hist.append(cd["c"])

        eq = self._equity()
        if eq > self.equity_peak:
            self.equity_peak = eq
        # Flat (no positions, nothing pending): rebase the peak to current
        # equity, so a past realised loss cannot latch the guard forever.
        if not any(self.held.values()) and not any(self.pend.values()):
            self.equity_peak = eq
        guard = eq * 1000 < self.equity_peak * (1000 - DD_GUARD_PM)
        if guard and any(self.held.values()):
            if self.held[a] and self.pend[a] is None:
                return self._sell_all(k, cd)
            return HOLD
        if guard:
            self.pause_until = k + DD_PAUSE
        if k < self.pause_until:
            return HOLD

        n = len(hist)

        def ret(lb):
            if n <= lb:
                return None
            return (hist[-1] * 1000 // hist[-1 - lb]) - 1000

        rm = ret(LOOKBACK)
        if self.held[a]:
            if self.pos_peak[a] is not None and cd["c"] > self.pos_peak[a]:
                self.pos_peak[a] = cd["c"]
            if k - self.entry_step[a] < MIN_HOLD:
                return HOLD
            trail_hit = (self.pos_peak[a] is not None and
                         cd["c"] * 1000 < self.pos_peak[a] * (1000 - TRAIL_PM))
            if trail_hit and self.pend[a] is None:
                return self._sell_all(k, cd)
            return HOLD

        # Not holding: enter only on a confirmed 12h breakout.
        if k - self.last_sell[a] < COOLDOWN:
            return HOLD
        if rm is None or rm < BUY_MOMENTUM_PM:
            return HOLD
        hi = max(hist[-(LOOKBACK + 1):])
        if cd["c"] * 1000 < hi * (1000 - NEAR_HIGH_PM):
            return HOLD
        return self._try_buy(k, cd, BUY_PCT)


def parse(line):
    """One candle line -> (step, asset, open, close), or None if unreadable."""
    try:
        c = json.loads(line)
    except (ValueError, RecursionError):
        return None
    if not isinstance(c, dict):
        return None
    asset, t, o, cl = c.get("asset"), c.get("t"), c.get("open"), c.get("close")
    if asset not in UNIVERSE or type(t) is not int:
        return None
    if not (isinstance(o, str) and o.isascii() and o.isdigit() and
            isinstance(cl, str) and cl.isascii() and cl.isdigit()):
        return None
    if len(o) > 20 or len(cl) > 20:      # a U64 has at most 20 digits
        return None
    return t // STEP_MS, asset, int(o), int(cl)


def main():
    bot = Bot()
    out = sys.stdout
    src = sys.stdin.buffer
    while True:
        raw = src.readline()
        if not raw:
            return
        line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
        parsed = parse(line)
        if parsed is None:
            dec = HOLD
        else:
            k, asset, o, cl = parsed
            dec = bot.decide(k, {"asset": asset, "o": o, "c": cl})
        out.write(json.dumps(dec, separators=(",", ":")) + "\n")
        out.flush()


main()
