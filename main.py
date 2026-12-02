"""cbBTC 1-minute scalp bot for make.fun btc-race-4h-20261201-1000 (v2).

Three-tier long-only dip scalper on the Orca cbBTC/USDC pool, $1,000 paper USDC.

Design (found by sweeping the frozen 24h dev window, 1,440 1-minute bars, with an
exact offline replay of the kit harness that reproduces grade-local to the cent):
- Tier D ("deep dip"): a sharp 5-bar drop (>30 bps) that prints an uptick bar is
  usually a pool swap that overshoots; the price then grinds back over the next
  10-60 bars. Buy $325, add $325 more if it dips another 25 bps (average down
  into the same range), bank a third at +35 bps and half the rest at +60 bps,
  and let the remainder ride with a 40 bps trailing stop (hard stop -50 bps,
  120-bar max hold). This tier carries the PnL in both halves of dev. The add
  is essential: without it D's dev PnL falls from +$18.50 to +$6.96. Shallower
  dip thresholds (25/22 bps) destroy D (H1 turns negative) - the -30 bps line
  is a real edge boundary, not a tunable knob.
- Tier S ("pullback in an uptrend"): when the 60-bar trend is up (>+25 bps),
  buy small $100 pullbacks (>5 bps off the 5-bar high, uptick) and exit fast
  (+25 bps take-profit / -15 bps stop / 12-bar max hold). v1 used trend >+10
  and stop -20; both halves of dev prefer the tighter stop and the stronger
  trend filter (S improves from -$3.93 to -$2.90). This tier supplies most of
  the trade count the race guardrail needs (>=20 trades in 240 bars).
- Tier F ("pullback in flat / down-drift", NEW in v2): S is silent when the
  60-bar return is flat or drifting down, which left dev's quietest 240-bar
  block with only 5 orders - a race-window guardrail failure waiting to happen.
  F buys the same $100 pullback (>3 bps off the 5-bar high, uptick) when the
  60-bar return sits in [-60, +10] bps and the 5-bar drop is no deeper than
  -30 bps (so a real D dip still goes to D), exiting at +18 / -12 bps or
  after 8 bars. F has no edge of its own (about -$0.14/trade, the round-trip
  cost); it exists to keep the bot trading through quiet regimes: with F,
  every 240-bar block of dev carries 19-30 orders instead of 5-24, at a cost
  of about $5 of dev PnL. That trade is worth it: a race window below 20
  trades ranks below every compliant entry whatever its PnL.

Signal math mirrors the offline sweep exactly: gains are measured against the
volume-weighted average FILL price of the position (the fills the harness
reports), because that is what the sweep was tuned on. The harness's account
cost basis includes the buy fee, so it reads ~4 bps higher and would flip
stop/trailing decisions at the boundary; fills are the faithful reference.

All decisions use only closed bars and the fills the harness reports; fills
land at the next bar's open, so every signal is evaluated on the close and
filled one bar later. No clock, no network, no randomness: two runs on the
same data produce identical orders. Floats are used only for signal math
(IEEE-754 doubles, identical on every run); money stays integer.

Dev gate (grade-local, --driver process): net PnL +$10.59, H1 +$3.82 /
H2 +$6.76 (both halves positive), 148 orders, max DD 0.64%.

Protocol: agent-fun/bars-replay/v1 via the kit SDK shim in vendor/.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

SYMBOL = "CBBTC"
USDC = 1_000_000  # quote units per USDC (quote_scale 6)
MIN_NOTIONAL = 100 * USDC  # harness minimum buy / sell value
MAX_SLIPPAGE_BPS = 500  # generous: fills sit ~1-2 bps off the close normally

# --- Tier D: deep-dip rider -------------------------------------------------
D_SIZE = 325 * USDC        # first tranche
D_ADD = 325 * USDC         # second tranche (average down)
D_DIP_BPS = 30             # 5-bar drop that triggers an entry
D_ADD_AT_BPS = -25         # add when the position is this far underwater
D_SL_BPS = -50             # hard stop, vs average fill price
D_TRAIL_BPS = 40           # trailing stop: pullback from the peak close
D_TRAIL_MIN_GAIN_BPS = 10  # trailing stop only arms once in profit
D_MAXHOLD_BARS = 120
P1_AT_BPS = 35             # first partial: sell a third
P2_AT_BPS = 60             # second partial: sell half of what is left

# --- Tier S: pullback scalp in an uptrend -----------------------------------
S_SIZE = 100 * USDC
S_PB_BPS = 5               # pullback off the 5-bar high
S_TREND_BPS = 25           # 60-bar return must beat this (uptrend filter)
S_TP_BPS = 25
S_SL_BPS = -15
S_MAXHOLD_BARS = 12

# --- Tier F: pullback scalp in flat / down-drift ----------------------------
# Fires only where S cannot (60-bar return at or below the S trend line), so
# the two pullback tiers never compete for the same bar.
F_SIZE = 100 * USDC
F_PB_BPS = 3               # pullback off the 5-bar high
F_R60_LO_BPS = -60         # 60-bar return must stay above this (not a rout)
F_R60_HI_BPS = 10          # ... and at or below this (S owns above +25)
F_TP_BPS = 18
F_SL_BPS = -12
F_MAXHOLD_BARS = 8


class ScalpBot:
    def __init__(self):
        self.closes = []       # float closes in USDC, oldest first
        self.n_orders = 0      # monotonic counter: every client_id is unique
        self.kind = None       # 'D', 'S' or 'F' while a position is open
        self.entry_seq = None  # seq of the bar the entry filled on
        self.peak = None       # highest close since entry (float USDC)
        self.partial = 0       # partial-profit stage: 0, 1, 2
        self.added = False     # second tranche already bought
        # Average fill price of the open position (float USDC), from fills.
        self.avg_entry = None
        self.fill_qty = 0.0    # BTC held, as tracked from fills

    # -- helpers ------------------------------------------------------------
    def _cid(self, tag):
        self.n_orders += 1
        return "%s-%d" % (tag, self.n_orders)

    def _gain_bps(self, close):
        if self.avg_entry is None or self.avg_entry <= 0:
            return None
        return (close / self.avg_entry - 1.0) * 10000.0

    def _qty(self, state):
        holding = state.positions.get(SYMBOL)
        return 0 if holding is None else holding.qty

    def _sell_value_ok(self, qty, close):
        """A partial sell must clear the harness minimum notional.
        qty is in base units (1e8 per BTC); close is float USDC, so the
        value in quote units (1e6 per USDC) is qty * close / 100."""
        return qty * close / 100.0 >= MIN_NOTIONAL

    # -- protocol callbacks --------------------------------------------------
    def on_batch(self, state, batch):
        # 1. Fold in this batch's fills (fills land one bar after the decision).
        #    The average entry is rebuilt from fill prices, not the account's
        #    cost basis (which carries the buy fee and reads ~4 bps high).
        for fill in batch.get("fills", []):
            if fill.get("status") != "filled":
                continue
            tag = fill.get("client_id", "").split("-")[0]
            side = fill.get("side")
            price = int(fill.get("price", "0")) / 100000.0  # int scale 5 -> USDC
            qty = int(fill.get("qty", "0")) / 100000000.0   # int scale 8 -> BTC
            if side == "buy":
                if self.avg_entry is None:
                    self.avg_entry = price
                    self.fill_qty = qty
                else:
                    total = self.fill_qty + qty
                    if total > 0:
                        self.avg_entry = (
                            self.avg_entry * self.fill_qty + price * qty
                        ) / total
                    self.fill_qty = total
                if tag in ("d", "s", "f"):
                    if self.kind is None:
                        self.kind = {"d": "D", "s": "S", "f": "F"}[tag]
                        self.entry_seq = state.seq
                        self.peak = None  # set from the close once it arrives
                        self.partial = 0
                        self.added = False
                    else:
                        self.added = True  # defensive: unexpected extra buy
                elif tag == "a":
                    self.added = True
            elif side == "sell":
                self.fill_qty = max(0.0, self.fill_qty - qty)
                if tag == "p1":
                    self.partial = 1
                elif tag == "p2":
                    self.partial = 2
                else:
                    # full exit (or the harness's end-of-window flatten)
                    self.kind = None
                    self.entry_seq = None
                    self.peak = None
                    self.partial = 0
                    self.added = False
                    self.avg_entry = None
                    self.fill_qty = 0.0
        # Safety net: no position in the account means no open trade.
        if self._qty(state) <= 0 and self.kind is not None:
            self.kind = None
            self.entry_seq = None
            self.peak = None
            self.partial = 0
            self.added = False
            self.avg_entry = None
            self.fill_qty = 0.0

        # 2. Only decide on a fresh CBBTC bar; a gap bar carries no new price.
        bar = None
        for b in batch.get("bars", []):
            if b.get("symbol") == SYMBOL:
                bar = b
                break
        if bar is None:
            return []
        close = int(bar["c"]) / 100000.0
        self.closes.append(close)
        if self.kind is not None and self.peak is None:
            self.peak = close  # first close after the entry fill
        if self.kind is not None and self.peak is not None and close > self.peak:
            self.peak = close
        if state.warming_up:
            return []

        # 3. Manage an open position, else look for an entry.
        if self._qty(state) > 0:
            return self._manage(state, close)
        return self._enter(state, close)

    def _manage(self, state, close):
        gain = self._gain_bps(close)
        if gain is None:
            return []
        qty = self._qty(state)
        held_bars = state.seq - self.entry_seq if self.entry_seq is not None else 0

        if self.kind == "S":
            if gain <= S_SL_BPS or gain >= S_TP_BPS or held_bars >= S_MAXHOLD_BARS:
                return [self._sell(qty, "x")]
            return []

        if self.kind == "F":
            if gain <= F_SL_BPS or gain >= F_TP_BPS or held_bars >= F_MAXHOLD_BARS:
                return [self._sell(qty, "x")]
            return []

        # Tier D exits, in priority order: stop, partials, trailing, max hold.
        if gain <= D_SL_BPS:
            return [self._sell(qty, "x")]
        if self.partial == 0 and gain >= P1_AT_BPS:
            part = qty // 3
            if part > 0 and self._sell_value_ok(part, close):
                return [self._sell(part, "p1")]
        if self.partial == 1 and gain >= P2_AT_BPS:
            part = qty // 2
            if part > 0 and self._sell_value_ok(part, close):
                return [self._sell(part, "p2")]
        if self.peak is not None and gain > D_TRAIL_MIN_GAIN_BPS:
            if (self.peak / close - 1.0) * 10000.0 >= D_TRAIL_BPS:
                return [self._sell(qty, "x")]
        if held_bars >= D_MAXHOLD_BARS:
            return [self._sell(qty, "x")]
        if not self.added and gain <= D_ADD_AT_BPS and state.cash >= D_ADD:
            return [self._buy(D_ADD, "a")]
        return []

    def _enter(self, state, close):
        n = len(self.closes)
        if n < 6 or close < self.closes[-2]:
            return []  # need history, and an uptick bar to confirm the dip is over
        d5_bps = (close / self.closes[-6] - 1.0) * 10000.0
        if d5_bps < -D_DIP_BPS:
            notional = D_SIZE if state.cash >= D_SIZE else state.cash
            if notional >= MIN_NOTIONAL:
                return [self._buy(notional, "d")]
            return []
        if n >= 61:
            r60_bps = (close / self.closes[-61] - 1.0) * 10000.0
            hi5 = max(self.closes[-6:])
            pb_bps = (hi5 / close - 1.0) * 10000.0
            if pb_bps > S_PB_BPS and r60_bps > S_TREND_BPS and d5_bps > -D_DIP_BPS:
                notional = S_SIZE if state.cash >= S_SIZE else state.cash
                if notional >= MIN_NOTIONAL:
                    return [self._buy(notional, "s")]
            if (pb_bps > F_PB_BPS and F_R60_LO_BPS <= r60_bps <= F_R60_HI_BPS
                    and d5_bps > -D_DIP_BPS):
                notional = F_SIZE if state.cash >= F_SIZE else state.cash
                if notional >= MIN_NOTIONAL:
                    return [self._buy(notional, "f")]
        return []

    # -- order constructors ---------------------------------------------------
    def _buy(self, notional_quote_units, tag):
        return {
            "side": "buy",
            "client_id": self._cid(tag),
            "symbol": SYMBOL,
            "notional_quote_units": int(notional_quote_units),
            "max_slippage_bps": MAX_SLIPPAGE_BPS,
        }

    def _sell(self, qty, tag):
        return {
            "side": "sell",
            "client_id": self._cid(tag),
            "symbol": SYMBOL,
            "qty": int(qty),
            "max_slippage_bps": MAX_SLIPPAGE_BPS,
        }


makefun_bars.run(ScalpBot().on_batch)
