"""Three-leg tokenized-stock bot for make.fun stocks-race-24h-20261202-0400.

Speaks agent-fun/bars-replay/v1 through the vendored SDK shim (vendor/makefun_bars.py,
a byte-for-byte copy of the kit's SDK). Standard library only, fully deterministic:
every decision is a pure function of the bars seen so far; no randomness, no clock,
no environment, no network.

Idea, in one paragraph: one-minute xStock prices barely move (a full round trip
costs ~42 bps in fees, slippage and impact), so the only trades worth taking are
the rare sharp multi-horizon surges, the snap-backs after sharp short drops, and
small frequent dip scalps that keep the bot active across the whole window. Three
legs, one position per symbol at a time:

  RIDE  -- momentum ride. Enter when the price is up at least 100 bps on the
           15-, 30- and 60-bar horizons at once (a surge that is sharp on every
           timescale, not a slow drift). Size is half of equity, the position
           cap. Bank half the position the first time it is up 100 bps from
           entry; let the rest ride behind a 60 bps trailing stop off its peak
           close, or at most 480 bars. The multi-horizon entry is deliberately
           strict: a slow grind never qualifies, and a one-minute spike alone
           never does either.
  DIP   -- deep-dip snap-back. Enter after a 15-bar drop of at least 70 bps,
           but only while the 120-bar return is above -150 bps, so the bot never
           buys into a steep slide. Size 10% of equity. Exit at +80 bps, at
           -100 bps, or after 45 bars.
  SCALP -- shallow-dip scalp. Same shape as DIP but a 55 bps trigger, 4% of
           equity, a 70 bps target, a 70 bps stop and a 20-bar hold. Small on
           purpose: these are activity trades that keep the bot trading steadily
           through quiet stretches, and at 4% a losing scalp costs cents.

Every exit is decided on closes only; fills land at the next bar's open, one bar
after the decision, exactly as the replay does it.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

# --- parameters (basis points unless noted) ---
RIDE_ENTRY = ((15, 100), (30, 100), (60, 100))
RIDE_SIZE_BPS = 5000          # half of equity: the per-position cap
RIDE_PART_BPS = 100           # bank half the position once up this much
RIDE_TRAIL_BPS = 60           # exit the rest this far below its peak close
RIDE_MAX_HOLD = 480           # bars

DIP_DROP_BPS = 70             # 15-bar drop that triggers the deep-dip leg
DIP_SIZE_BPS = 1000           # 10% of equity
DIP_TARGET_BPS = 80
DIP_STOP_BPS = 100
DIP_MAX_HOLD = 45

SCALP_DROP_BPS = 55           # 15-bar drop that triggers the shallow scalp
SCALP_SIZE_BPS = 400          # 4% of equity
SCALP_TARGET_BPS = 70
SCALP_STOP_BPS = 70
SCALP_MAX_HOLD = 20

DIP_TREND_FLOOR_BPS = -150    # 120-bar return must be above this (no falling knives)
SCALP_MOMENTUM_FLOOR_BPS = -120  # 60-bar return floor for the shallow leg

MAX_SLIPPAGE_BPS = 300
MIN_HISTORY = 241             # closes needed before any signal (covers the 240-bar lookback)
MIN_NOTIONAL = 1_000_000      # 1 USDC in quote units


def _bps(numer, denom):
    """(numer / denom) in basis points, integer division, deterministic."""
    return numer * 10_000 // denom


class _Book:
    """Per-symbol state: the closes seen and any open position's facts."""

    def __init__(self):
        self.closes = {}      # symbol -> [close, ...] in bar order
        self.pos = {}         # symbol -> {"entry": px, "peak": px, "leg": str, "seq": int}
        self.pending = {}     # client_id -> (symbol, leg) for buys awaiting their fill

    def ret_bps(self, symbol, bars):
        """Return over the last `bars` bars in bps, or None without the history."""
        c = self.closes.get(symbol)
        if c is None or len(c) <= bars:
            return None
        return _bps(c[-1] - c[-1 - bars], c[-1 - bars])

    def apply_fills(self, state, batch):
        """Fold this batch's fills into the position book."""
        for fill in batch.get("fills", []):
            cid = fill.get("client_id")
            if fill.get("status") == "filled" and fill.get("side") == "buy":
                leg = self.pending.pop(cid, (None, None))[1]
                if leg is None:
                    continue
                sym = fill["symbol"]
                px = int(fill["price"])
                self.pos[sym] = {"entry": px, "peak": px, "leg": leg, "seq": state.seq}
            else:
                self.pending.pop(cid, None)
        # The harness account is authoritative: drop records for closed positions.
        held = set(state.positions)
        for sym in [s for s in self.pos if s not in held]:
            del self.pos[sym]
        # Track each open position's peak close.
        for sym, rec in self.pos.items():
            c = self.closes.get(sym)
            if c and c[-1] > rec["peak"]:
                rec["peak"] = c[-1]


BOOK = _Book()


def _buy(state, orders, cash_left, symbol, size_bps, leg):
    """Append a buy sized at size_bps of equity, honouring cash and the weight cap."""
    amt = state.equity * size_bps // 10_000
    amt = min(amt, cash_left, state.weight_room(symbol))
    if amt < MIN_NOTIONAL:
        return cash_left
    cid = state.client_id()
    BOOK.pending[cid] = (symbol, leg)
    orders.append({
        "side": "buy",
        "client_id": cid,
        "symbol": symbol,
        "notional_quote_units": amt,
        "max_slippage_bps": MAX_SLIPPAGE_BPS,
    })
    return cash_left - amt


def _sell_all(state, orders, symbol):
    """Append a sell of the whole position."""
    held = state.positions.get(symbol)
    if held is None or held.qty <= 0:
        return
    orders.append({
        "side": "sell",
        "client_id": state.client_id(),
        "symbol": symbol,
        "qty": held.qty,
        "max_slippage_bps": MAX_SLIPPAGE_BPS,
    })


def _sell_half(state, orders, symbol):
    """Append a sell of half the position (the ride leg's profit-taking)."""
    held = state.positions.get(symbol)
    if held is None:
        return
    qty = held.qty // 2
    if qty <= 0:
        return
    orders.append({
        "side": "sell",
        "client_id": state.client_id(),
        "symbol": symbol,
        "qty": qty,
        "max_slippage_bps": MAX_SLIPPAGE_BPS,
    })

def on_batch(state, batch):
    """Decide this batch's orders: one reply per batch, echoing its seq."""
    for bar in batch.get("bars", []):
        BOOK.closes.setdefault(bar["symbol"], []).append(int(bar["c"]))
    BOOK.apply_fills(state, batch)
    if state.warming_up:
        return []

    orders = []
    cash_left = state.cash
    for symbol in state.symbols:
        closes = BOOK.closes.get(symbol)
        if closes is None or len(closes) < MIN_HISTORY:
            continue
        px = closes[-1]
        rec = BOOK.pos.get(symbol)
        held = symbol in state.positions

        if not held:
            # No position: check the legs in priority order (ride, dip, scalp).
            r15 = BOOK.ret_bps(symbol, 15)
            r30 = BOOK.ret_bps(symbol, 30)
            r60 = BOOK.ret_bps(symbol, 60)
            r120 = BOOK.ret_bps(symbol, 120)
            if r15 is None or r30 is None or r60 is None or r120 is None:
                continue
            ride = all(
                BOOK.ret_bps(symbol, k) is not None
                and BOOK.ret_bps(symbol, k) >= th
                for k, th in RIDE_ENTRY
            )
            if ride:
                cash_left = _buy(state, orders, cash_left, symbol, RIDE_SIZE_BPS, "RIDE")
            elif r15 <= -DIP_DROP_BPS and r120 >= DIP_TREND_FLOOR_BPS:
                cash_left = _buy(state, orders, cash_left, symbol, DIP_SIZE_BPS, "DIP")
            elif (
                r15 <= -SCALP_DROP_BPS
                and r120 >= DIP_TREND_FLOOR_BPS
                and r60 >= SCALP_MOMENTUM_FLOOR_BPS
            ):
                cash_left = _buy(state, orders, cash_left, symbol, SCALP_SIZE_BPS, "SCALP")
            continue

        # Holding: exit per the leg that opened the position.
        if rec is None:
            # Position exists but no fill was seen for it (should not happen):
            # rebuild the entry from the account's cost basis and ride it out.
            held_pos = state.positions[symbol]
            entry = held_pos.cost // held_pos.qty if held_pos.qty else px
            rec = BOOK.pos[symbol] = {
                "entry": entry,
                "peak": px,
                "leg": "RIDE",
                "seq": state.seq,
            }
        entry = rec["entry"]
        ret = _bps(px - entry, entry)
        trail = _bps(px - rec["peak"], rec["peak"])
        age = state.seq - rec["seq"]
        leg = rec["leg"]
        if leg == "RIDE":
            prev = closes[-2] if len(closes) >= 2 else px
            prev_ret = _bps(prev - entry, entry)
            if ret >= RIDE_PART_BPS and prev_ret < RIDE_PART_BPS:
                _sell_half(state, orders, symbol)
            elif trail <= -RIDE_TRAIL_BPS or age >= RIDE_MAX_HOLD:
                _sell_all(state, orders, symbol)
        elif leg == "DIP":
            if ret >= DIP_TARGET_BPS or ret <= -DIP_STOP_BPS or age >= DIP_MAX_HOLD:
                _sell_all(state, orders, symbol)
        else:  # SCALP
            if ret >= SCALP_TARGET_BPS or ret <= -SCALP_STOP_BPS or age >= SCALP_MAX_HOLD:
                _sell_all(state, orders, symbol)
    return orders


def on_hello(state):
    BOOK.closes.clear()
    BOOK.pos.clear()
    BOOK.pending.clear()


makefun_bars.run(on_batch, on_hello=on_hello)
