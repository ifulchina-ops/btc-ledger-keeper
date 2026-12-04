# Strategy: Gated Basket Trend Keeper

## The problem in one line

The bot starts with 1 BTC, trades ETH, SOL and RAY quoted in BTC on 15-minute
candles for 288 steps (3 days), pays 0.3% on every fill, and is scored on
`final BTC x (1 - worst drawdown)`. That second factor is the whole game: a bot
that finishes at 1.08 BTC after a 8% peak-to-trough fall scores the same as one
that finishes at 0.994 BTC without ever dipping. Drawdown is a second fee, and
unlike the trading fee it is charged on the worst moment, not the average one.

So the default state of this bot is **holding BTC**. Altcoin exposure is rented
only while the evidence says alts are beating BTC as a basket, and it is handed
back as soon as that evidence breaks.

## What the bot watches

Prices are quoted in BTC, so every signal is a relative-strength signal: an asset
rising here means it is outperforming BTC, whatever either did in dollars.

- **6-hour momentum (24 steps)** per asset, and its equal-weight basket average.
- **30-hour basket momentum (120 steps)** as a regime gate. The practice window
  showed why two horizons matter: 15-minute and 1-hour moves are mostly noise
  (sign-hit rates below 50% at 1–12 hour horizons in the practice data), while
  the moves that pay are day-scale regime moves. The gate keeps the bot out of
  bear-market rallies that look strong for six hours inside a falling month.

## How it decides

**Entries are staged, because the minimum trade is 20% of holdings.**

1. **Probe (20%).** When basket 6-hour momentum passes +0.2% with at least two
   assets above +0.3%, the single strongest asset may be bought even before the
   30-hour gate opens. One small position, bounded loss, early information.
2. **Main (35%).** When basket 6-hour momentum passes +1.3%, at least two assets
   are strong, the asset itself is positive, and the 30-hour gate is open
   (basket 30-hour momentum above zero), the asset is bought at 35% of holdings.
3. **Pyramid (20% twice).** A held asset whose 6-hour momentum passes +2.5%
   (then +4.5%) while the basket stays above +1.3% gets one more 20% add, up to
   70% of holdings in a single asset. Strength is paid for only after it has
   shown itself twice.

**Exits are faster than entries, on purpose.**

- Sell everything when the asset's 6-hour momentum falls below −1.2% or the
  basket's below −2.0%: the regime that justified the position is gone.
- A 5% hard stop below the average entry price caps any single mistake.
- A 2.5% trailing stop, armed once a position has been up 1.5%, converts paper
  gains into kept BTC and directly shrinks the worst-drawdown factor.

**Risk guards bound the damage of being wrong repeatedly.**

- At most **3 fresh entries per asset** in the whole run: churn is capped.
- A **24-step cooldown** after every exit stops immediate re-entry into chop.
- An **equity circuit breaker**: after a 3% fall from the equity peak, entry
  thresholds rise 1.6× for 48 steps. A bot that is bleeding must demand stronger
  evidence before it trades again.
- **No new buys after step 264** (the last 6 hours): a fresh position there pays
  two fees for at most a few hours of exposure. Open positions are left for the
  closing sale at the last close.
- **Eligibility fallback:** the rules require at least one filled trade. If the
  bot has never traded by step 192 it buys 20% of a mildly rising asset; by
  step 240 it buys 20% of the strongest asset unconditionally. In practice the
  trend entries always fire first; the fallback is insurance, not a signal.

## Accounting without a balance feed

The harness sends candles only — no balances, no fill reports. The bot therefore
mirrors the ledger itself: it records each order it sends, fills it at the next
candle's open with the 0.3% fee when that candle arrives (an order whose asset
has no candle at the next step is treated as rejected, exactly as the replay
treats it), tracks quantities and the BTC balance, and values positions at the
latest closes. Buys are sized with a 2%-of-holdings cash margin so the bot never
spends BTC the replay might not have. Candle history is keyed by step index
derived from each line's close time, so a missing candle never silently
stretches a momentum window.

## Why these parameters

They were chosen on the practice window (1–4 Dec 2026) and then required to
survive hostile replays of it, because the final window (11–14 Dec) is unseen
and its regime is unknown:

- On the practice window the bot scores **1.0435** (final 1.0654 BTC, worst
  drawdown 2.05%, 13 trades), against 1.0000 for holding BTC (ineligible: no
  trade), 0.6209 for the kit's one-candle momentum baseline (440 trades — fee
  bleed and whipsaw), and 1.0544 for a blind 33/33/33 buy-and-hold basket.
- On a **mirrored** practice window (every return inverted, so alts fall against
  BTC instead of rising) the blind basket collapses to 0.8231 while this bot
  scores **0.9601** (final 0.9801, drawdown 2.04%): the gate and the exits keep
  it mostly in BTC through a hostile regime.
- On the time-reversed window it scores 0.9816; across 6-hour block-bootstrap
  resamples of the practice returns its median score is about 1.00 with a
  10th percentile near 0.97; dropping 10% of candles at random leaves the
  practice score between 1.0407 and 1.0450.
- Parameter sensitivity is flat: moving entry, exit, stop, gate or sizing
  thresholds by roughly ±30% changes the combined practice-plus-hostile
  objective by only a few thousandths. The strategy is a plateau, not a spike
  fitted to one path.

The honest trade-off: in a final window where alts rise against BTC from the
first hour, a blind basket beats this bot, because the gate spends some hours
confirming the regime. In every other regime — alts falling, chopping, or rising
late — confirmation is what keeps the drawdown factor near 1, and that is where
places are won.

## Determinism and limits

No randomness, no wall clock, no network, no files: the same candles always
produce byte-identical answers, which the harness requires (it runs every entry
twice and compares the action logs). Unreadable lines are answered with a hold,
so the bot can never fall out of lockstep. It uses only the Python standard
library and trivial memory (a few hundred floats per asset).
