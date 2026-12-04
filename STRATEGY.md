# Strategy: Regime-Confirmed Trend Keeper (R2)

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

## What changed against R1, and why

R1 (the Gated Basket Trend Keeper) scored 1.043538 on the practice window with a
30-hour regime gate and 35% main entries. Auditing it against the practice
leaderboard showed the cost of that caution: the gate spent the first 30 hours
unable to take a main position at all, and 35% sizing left most of a confirmed
trend's move uncollected. R2 keeps R1's shape — staged entries, fast momentum
exits, a trailing stop, an equity circuit breaker — and changes the confirmation
speed and the sizing:

- **Regime gate 120 steps (30h) -> 48 steps (12h).** A 3-day window cannot spend
  30 hours confirming a regime before investing in it. Twelve hours of basket
  momentum still filters out bear-market rallies that look strong for six hours,
  which is the failure the gate exists to prevent.
- **Main entry 35% -> 75%, probe 20% -> 40%.** Once the 12-hour regime and the
  6-hour basket agree, the position is sized to matter. The drawdown factor is
  protected by the exits, not by under-sizing: the practice drawdown fell from
  2.048% to 1.727% while the final BTC rose.
- **Asset-level 12-hour filter (new).** A bought asset's own 12-hour momentum
  must be above -0.2%. A basket entry no longer drags in the one asset that is
  still falling on the regime horizon.
- **Entry thresholds eased where confirmation is now faster:** main basket
  6-hour threshold +1.3% -> +0.9%, probe threshold +0.2% -> -0.2%, pyramid adds
  at +3.5%/+4.0% (25% each, cap 85% in one asset), cooldown 24 -> 12 steps,
  up to 8 fresh entries per asset, last buy at step 280.
- **Exits widened slightly, same order:** asset 6-hour momentum below -1.2% or
  basket below -3.0% sells everything; a 7% catastrophe stop sits behind the
  momentum exits; a 2.5% trailing stop arms once a position has been up 3.0%.
- **Gap safety (new):** if a held asset's candles gap out longer than the
  momentum signal's tolerance, the price-based exits (stop and trailing stop)
  still fire instead of the position freezing until the signal returns.

## What the bot watches

Prices are quoted in BTC, so every signal is a relative-strength signal: an asset
rising here means it is outperforming BTC, whatever either did in dollars.

- **6-hour momentum (24 steps)** per asset, and its equal-weight basket average.
- **12-hour momentum (48 steps)** per asset and for the basket: the basket's is
  the regime gate, the asset's is the entry filter. In the practice window,
  15-minute and 1-hour moves are mostly noise, while the moves that pay are
  half-day regime moves; two horizons keep the bot out of six-hour rallies
  inside a falling half-day.

## How it decides

**Entries are staged, because the minimum trade is 20% of holdings.**

1. **Probe (40%).** When basket 6-hour momentum passes -0.2% with at least two
   assets above +0.3%, the single strongest asset may be bought even before the
   12-hour gate opens. One bounded position, early information.
2. **Main (75%).** When basket 6-hour momentum passes +0.9%, at least two assets
   are strong, the asset itself is positive on 6 hours and above -0.2% on
   12 hours, and the 12-hour gate is open (basket 12-hour momentum above zero),
   the asset is bought at 75% of holdings (downsized to 20% when cash is short).
3. **Pyramid (25% twice).** A held asset whose 6-hour momentum passes +3.5%
   (then +4.0%) while the basket stays above +0.9% gets one more 25% add, up to
   85% of holdings in a single asset.

**Exits are faster than entries, on purpose.**

- Sell everything when the asset's 6-hour momentum falls below -1.2% or the
  basket's below -3.0%: the regime that justified the position is gone.
- A 7% catastrophe stop below the average entry price caps a gap or a crash
  the momentum exits somehow miss.
- A 2.5% trailing stop, armed once a position has been up 3.0%, converts paper
  gains into kept BTC and directly shrinks the worst-drawdown factor.

**Risk guards bound the damage of being wrong repeatedly.**

- At most **8 fresh entries per asset** in the whole run: churn is capped.
- A **12-step cooldown** after every exit stops immediate re-entry into chop.
- An **equity circuit breaker**: after a 3% fall from the equity peak, entry
  thresholds rise 1.6x for 48 steps. A bot that is bleeding must demand stronger
  evidence before it trades again.
- **No new buys after step 280** (the last 2 hours): a fresh position there pays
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
and its regime is unknown. Practice scores do not count toward the places; the
final window does, so a parameter set that only wins the practice path is a
liability, not an edge:

- On the practice window R2 scores **1.058156** (final 1.076752 BTC, worst
  drawdown 1.727%, 6 trades), against R1's 1.043538 (final 1.065357, drawdown
  2.048%, 13 trades), 1.0000 for holding BTC (ineligible: no trade), 0.6209 for
  the kit's one-candle momentum baseline, and 1.0544 for a blind 33/33/33
  buy-and-hold basket. The practice path is roughly 240 steps of chop followed
  by a sharp alt rally in the last 48 steps; R2's six trades are an early
  full-size trend entry held through the rally, one stopped-out leg, one rally
  leg in a second asset, and one pyramid add.
- On a **mirrored** practice window (every return inverted, so alts fall
  against BTC instead of rising) R2 scores **0.9641** against R1's 0.9612: the
  faster gate does not turn into faster bleeding, because the momentum exits
  and the breaker still hand exposure back.
- On the **time-reversed** window R2 scores 0.9821 (R1: 0.9816). Across
  24-step block-bootstrap resamples of the practice returns (12 seeds), R2's
  median score is 1.0463 with a 10th percentile of 0.9815 (R1: median 1.0144,
  10th percentile 0.9859). Split in halves, R2 scores 0.9767 on the choppy
  first half and 1.0541 on the rallying second half (R1: 0.9817 / 1.0362).
- Parameter sensitivity is flat around the chosen point: moving the main size,
  trailing stop, entry threshold, stop or cooldown by one step changes the
  practice score by at most a few thousandths and never below R1's, because
  most neighbouring settings produce the same six trades. The two settings
  that matter are the 12-hour gate (a 18-hour gate drops the practice score
  to 1.0367) and the 6-hour signal horizon.

The honest trade-off: the practice leaderboard's top band (scores above 1.17)
is built on concentrated trough-timed legs and high-frequency systems fitted
to this one path. R2 deliberately does not chase that band: on an unseen final
window, trough timing fitted to the practice path is as likely to buy the
final window's peaks as its troughs (the mirrored replay shows exactly that
failure for washout-style entries). R2 instead takes the part of the winners'
method that generalises — full-size exposure once a half-day regime confirms,
fast exits when it breaks — and accepts a practice score below the fitted
band in exchange for hostile-replay scores at or above R1's.

## Determinism and limits

No randomness, no wall clock, no network, no files: the same candles always
produce byte-identical answers, which the harness requires (it runs every entry
twice and compares the action logs). Unreadable lines are answered with a hold,
so the bot can never fall out of lockstep. It uses only the Python standard
library and trivial memory (a few hundred floats per asset).
