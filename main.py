# Gated Basket Trend Keeper: a BTC-ledger bot for make.fun's btc-ledger/v1 harness.
#
# The bot starts with 1 BTC of paper money and trades ETH, SOL and RAY quoted in BTC on
# 15-minute candles. The score is the final BTC times one minus the worst drawdown, so
# the bot treats drawdown as a second fee: it only holds altcoin exposure while the
# whole basket is trending up against BTC, sizes in stages, and leaves quickly when
# the trend breaks. Sitting in BTC is the default state.
#
# Decision outline (per candle line, for that line's asset):
#   - Signals: 6-hour momentum (24 steps) per asset and for the equal-weight basket,
#     plus a 30-hour basket gate (120 steps) that must be positive for full entries.
#   - Entry: a 35%-of-holdings main buy when the basket's 6-hour momentum is above
#     +1.3%, at least two assets are above +0.3%, the asset itself is positive and
#     the 30-hour gate is open. A smaller 20% probe buy of the strongest asset is
#     allowed on a weaker basket signal (+0.2%) even before the gate opens.
#   - Pyramid: up to two 20% adds into strength (6-hour momentum above +2.5%, then
#     +4.5%), capped at 70% of holdings in one asset.
#   - Exit: sell everything when the asset's 6-hour momentum falls below -1.2% or
#     the basket's below -2.0%, on a 5% stop from the entry price, or on a 2.5%
#     trailing stop once the position has been up 1.5%.
#   - Risk guards: at most 3 fresh entries per asset, a 24-step cooldown after any
#     exit, and an equity circuit breaker (after a 3% peak-to-trough fall, entry
#     thresholds rise 1.6x for 48 steps). No new buys after step 264 of 288.
#   - Eligibility: if the bot has somehow never traded by step 192 it takes a 20%
#     position in a mildly rising asset, and by step 240 in the strongest asset
#     regardless, so the one-filled-trade bar is always met.
#
# Accounting: the harness never reports balances, so the bot mirrors the ledger
# itself in floats: it remembers each pending order, fills it at the next candle's
# open with the 0.3% fee when that candle arrives (an order whose asset has no
# candle at the next step is treated as rejected, exactly as the replay does), and
# values positions at the latest closes. A 2%-of-holdings cash margin is kept so a
# buy is never sized against BTC the replay might not have. Candle history is keyed
# by step index (derived from each line's close time), so a missing candle never
# silently stretches a momentum window.
#
# Protocol: one JSON candle per line on stdin, one JSON decision per line on stdout,
# flushed immediately. Anything unreadable is answered with a hold so the bot stays
# in lockstep. No randomness, no clock, no I/O beyond stdin/stdout: two runs on the
# same candles give byte-identical answers.
#
# Runs as `python3 -P -s /bot/main.py` (Python 3.13, standard library only).

import json
import sys

STEP_MS = 15 * 60_000
FEE_KEEP = 0.997  # 0.3% fee: fills keep 9970/10000
ASSETS = ("ETH", "SOL", "RAY")

# Signal windows, in 15-minute steps.
MOM_K = 24        # 6-hour momentum
GATE_K = 120      # 30-hour regime gate

# Entry thresholds.
ENTRY_BASKET = 0.013    # basket 6h momentum for a main entry
PROBE_BASKET = 0.002    # basket 6h momentum for a probe entry
ENTRY_ASSET_MIN = 0.003  # an asset counts as "strong" above this
ENTRY_MIN_ASSETS = 2     # strong assets required for any entry
GATE_MIN = 0.0           # 30h basket momentum must exceed this for main entries

# Sizing, in percent of total holdings (the harness minimum trade is 20).
MAIN_PCT = 35
PROBE_PCT = 20
ADD_PCT = 20
ADD_MOM = 0.025     # first pyramid add above this 6h momentum
ADD2_MOM = 0.045    # second pyramid add above this
MAX_POS_FRAC = 0.70
CASH_MARGIN = 0.02  # keep this fraction of holdings in BTC when sizing buys

# Exit thresholds.
EXIT_ASSET_MOM = -0.012
EXIT_BASKET = -0.020
STOP = 0.05         # hard stop below the average entry price
TRAIL = 0.025       # trailing stop below the position's peak price
TRAIL_ARM = 0.015   # trailing stop arms once the position has been up this much

# Risk guards.
COOLDOWN = 24           # steps an asset waits after an exit before re-entry
MAX_ENTRIES = 3         # fresh entries per asset over the whole run
BREAKER_DD = 0.03       # equity drawdown that trips the circuit breaker
BREAKER_STEPS = 48      # steps the breaker stays on
BREAKER_MULT = 1.6      # entry thresholds are multiplied by this while it is on
LAST_BUY_STEP = 264     # no new buys in the final 24 steps (6 hours)
FALLBACK_STEP = 192     # mild-trend eligibility entry from here
HARD_FALLBACK_STEP = 240  # unconditional eligibility entry from here

HOLD = {"action": "hold"}


class Keeper:
    """The bot's state: candle history plus a float mirror of the ledger."""

    def __init__(self):
        self.hist = {a: [] for a in ASSETS}       # closes in BTC, oldest first
        self.latest = {}                           # asset -> latest close
        self.qty = {a: 0.0 for a in ASSETS}       # units held
        self.btc = 1.0                             # BTC balance
        self.pending = {}                          # asset -> (side, amount, t)
        self.entry_px = {}                         # asset -> average fill price
        self.peak_px = {}                          # asset -> highest close since entry
        self.cool_until = {a: -1 for a in ASSETS}
        self.entries = {a: 0 for a in ASSETS}
        self.adds = {a: 0 for a in ASSETS}
        self.peak_eq = 1.0
        self.breaker_until = -1
        self.ever_traded = False
        self.t0 = None

    def equity(self):
        e = self.btc
        for a in ASSETS:
            if self.qty[a] > 0 and a in self.latest:
                e += self.qty[a] * self.latest[a]
        return e

    def mom(self, asset, k, step):
        """Return over the last k steps: the latest close over the close k steps
        ago. History is keyed by step, so a missing candle stretches nothing: the
        reference is the most recent close at or before step - k, and it must be
        no more than 6 steps older than that, or the signal is not ready."""
        h = self.hist[asset]
        if not h:
            return None
        ref_step, ref_close = None, None
        for s, c in reversed(h):
            if s <= step - k:
                ref_step, ref_close = s, c
                break
        if ref_close is None or ref_step < step - k - 6:
            return None
        return h[-1][1] / ref_close - 1.0

    def apply_fill(self, asset, open_px, t):
        """Fill the pending order for this asset at this candle's open, if it is the
        very next step after the decision; otherwise the replay rejected it."""
        p = self.pending.pop(asset, None)
        if p is None:
            return
        side, amount, decided_t = p
        if t != decided_t + STEP_MS:
            return
        if side == "buy":
            q = amount * FEE_KEEP / open_px
            if q <= 0:
                return
            self.btc -= amount
            old = self.qty[asset]
            if old > 0:
                self.entry_px[asset] = (self.entry_px[asset] * old + open_px * q) / (old + q)
            else:
                self.entry_px[asset] = open_px
            self.qty[asset] += q
            self.peak_px[asset] = max(self.peak_px.get(asset, open_px), open_px)
            self.ever_traded = True
        else:
            q = min(amount, self.qty[asset])
            if q <= 0:
                return
            self.btc += q * open_px * FEE_KEEP
            self.qty[asset] -= q
            if self.qty[asset] <= 1e-15:
                self.qty[asset] = 0.0
                self.entry_px.pop(asset, None)
                self.peak_px.pop(asset, None)
            self.ever_traded = True

    def buy(self, asset, pct, t, eq, fresh):
        spend = eq * pct / 100.0
        waiting = sum(p[1] for p in self.pending.values() if p[0] == "buy")
        if spend > self.btc - waiting - CASH_MARGIN * eq:
            if pct > 20 and eq * 20 / 100.0 <= self.btc - waiting - CASH_MARGIN * eq:
                pct = 20
                spend = eq * pct / 100.0
            else:
                return HOLD
        self.pending[asset] = ("buy", spend, t)
        if fresh:
            self.entries[asset] += 1
        return {"action": "buy", "pct": pct}

    def sell_all(self, asset, t):
        eq = self.equity()
        q = eq / self.latest[asset]  # 100% of holdings at the latest close
        self.pending[asset] = ("sell", min(q, self.qty[asset]), t)
        self.adds[asset] = 0
        return {"action": "sell", "pct": 100}

    def decide(self, asset, t, open_px, close_px):
        if self.t0 is None:
            self.t0 = t
        k = (t - self.t0) // STEP_MS
        self.apply_fill(asset, open_px, t)
        self.latest[asset] = close_px
        self.hist[asset].append((k, close_px))
        eq = self.equity()
        if eq > self.peak_eq:
            self.peak_eq = eq
        if eq < self.peak_eq * (1.0 - BREAKER_DD):
            self.breaker_until = max(self.breaker_until, k + BREAKER_STEPS)
        moms = {a: self.mom(a, MOM_K, k) for a in ASSETS}
        if moms[asset] is None:
            return HOLD
        known = [m for m in moms.values() if m is not None]
        basket = sum(known) / len(known)
        gmoms = [self.mom(a, GATE_K, k) for a in ASSETS]
        gknown = [m for m in gmoms if m is not None]
        gbasket = sum(gknown) / len(gknown) if gknown else None
        gate_ok = gbasket is not None and gbasket > GATE_MIN
        n_strong = sum(1 for m in known if m > ENTRY_ASSET_MIN)
        candidates = [a for a in ASSETS if moms[a] is not None]
        strongest = max(candidates, key=lambda a: moms[a]) if candidates else None

        if self.qty[asset] > 0:
            self.peak_px[asset] = max(self.peak_px.get(asset, close_px), close_px)
            ep = self.entry_px.get(asset, close_px)
            pk = self.peak_px[asset]
            if basket < EXIT_BASKET or moms[asset] < EXIT_ASSET_MOM:
                self.cool_until[asset] = k + COOLDOWN
                return self.sell_all(asset, t)
            if close_px < ep * (1.0 - STOP):
                self.cool_until[asset] = k + COOLDOWN
                return self.sell_all(asset, t)
            if pk > ep * (1.0 + TRAIL_ARM) and close_px < pk * (1.0 - TRAIL):
                self.cool_until[asset] = k + COOLDOWN
                return self.sell_all(asset, t)
            pos_frac = self.qty[asset] * close_px / eq if eq > 0 else 0.0
            thresh = ADD_MOM if self.adds[asset] == 0 else ADD2_MOM
            if (self.adds[asset] < 2 and moms[asset] > thresh and basket > ENTRY_BASKET
                    and pos_frac < MAX_POS_FRAC and k <= LAST_BUY_STEP):
                decision = self.buy(asset, ADD_PCT, t, eq, fresh=False)
                if decision["action"] == "buy":
                    self.adds[asset] += 1
                return decision
            return HOLD

        # Flat in this asset: consider an entry.
        if k > LAST_BUY_STEP or k < self.cool_until[asset]:
            return HOLD
        if self.entries[asset] >= MAX_ENTRIES:
            return HOLD
        mult = BREAKER_MULT if k < self.breaker_until else 1.0
        if (gate_ok and basket > ENTRY_BASKET * mult and n_strong >= ENTRY_MIN_ASSETS
                and moms[asset] > 0):
            return self.buy(asset, MAIN_PCT, t, eq, fresh=True)
        if (basket > PROBE_BASKET * mult and moms[asset] > ENTRY_ASSET_MIN
                and n_strong >= ENTRY_MIN_ASSETS
                and (gate_ok or asset == strongest)):
            return self.buy(asset, PROBE_PCT, t, eq, fresh=True)
        if not self.ever_traded and k >= FALLBACK_STEP and moms[asset] > 0 and basket > 0:
            return self.buy(asset, 20, t, eq, fresh=True)
        if not self.ever_traded and k >= HARD_FALLBACK_STEP and asset == strongest:
            return self.buy(asset, 20, t, eq, fresh=True)
        return HOLD


def parse_line(line):
    """(asset, t, open, close) in BTC floats, or None for a line the replay never
    sends (not JSON, wrong shapes, a price that is not a short decimal string)."""
    try:
        c = json.loads(line)
    except (ValueError, RecursionError):
        return None
    if not isinstance(c, dict):
        return None
    asset, t = c.get("asset"), c.get("t")
    open_s, close_s = c.get("open"), c.get("close")
    if asset not in ASSETS or type(t) is not int:
        return None
    for s in (open_s, close_s):
        if not (isinstance(s, str) and s.isascii() and s.isdigit() and 0 < len(s) <= 20):
            return None
    open_px, close_px = int(open_s) / 1e12, int(close_s) / 1e12
    if open_px <= 0 or close_px <= 0:
        return None
    return asset, t, open_px, close_px


def main():
    keeper = Keeper()
    src = sys.stdin.buffer
    out = sys.stdout
    while True:
        raw = src.readline()
        if not raw:
            return
        line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
        parsed = parse_line(line)
        if parsed is None:
            decision = HOLD
        else:
            decision = keeper.decide(*parsed)
        out.write(json.dumps(decision, separators=(",", ":")) + "\n")
        out.flush()


main()
