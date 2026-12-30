# STRATEGY.md — BTC Ledger bot

## The game, as the bot sees it

The bot starts with 1 BTC and trades ETH, SOL and RAY against BTC on
15-minute candles. The score is **final BTC × (1 − worst drawdown)**, every
trade pays 0.3%, and every order fills at the *next* candle's open. Two facts
dominate everything else:

1. **Fees and drawdowns punish churn far more than they reward catching
   every wiggle.** The kit's momentum baseline makes 440 trades, pays
   0.232 BTC in fees, suffers a 21.2% drawdown and scores 0.621 — far below
   simply holding. A trade must therefore earn its fee several times over.
2. **The practice window is flat chop for ~2.5 days, then one sharp rally.**
   All three assets end the window +7–10% vs BTC, but almost all of that
   move happens in the last ~12 hours. A bot that whipsaws in the chop
   arrives at the rally late, small, or already nursing losses.

## The strategy: patient breakout regime holder

- **Enter only on a confirmed 12-hour breakout.** For each asset, the bot
  keeps the last 49 closes. It buys 30% of total holdings only when *both*
  hold: the 12-hour return is at least **+1.5%**, and the close is within
  **0.3% of the 12-hour high**. Either condition alone fires constantly in
  chop; together they fire rarely — 3 entries in the whole practice window.
- **Hold through noise.** Once in, the bot ignores 15-minute and 4-hour
  momentum entirely. There is no momentum exit: in testing, exiting on a
  12-hour momentum reversal cost ~1–2% of score in the up regime while
  barely helping in down regimes.
- **Exit only on a wide trailing stop or an equity guard.** A position is
  sold in full when its close falls **6% below its peak since entry**
  (minimum 8 steps held), or when total equity falls **2% below its peak**
  (all positions liquidated, entries paused 24 steps). While flat, the
  equity peak is rebased to current equity, so a past realised loss cannot
  latch the guard and freeze the bot forever.
- **One position per asset, 30% each, at most 90% invested.** Position
  sizes are fixed fractions of total holdings; the bot checks its own BTC
  balance first so a buy can never be rejected for insufficient funds.

## Bookkeeping

The bot mirrors the grader's ledger exactly, in integers: BTC balance,
per-asset quantities, pending orders (a buy's spend / a sell's quantity),
and latest closes. A pending order settles only when the asset's next line
is exactly one step later, at that candle's open — otherwise the engine
rejected it (no candle) and it is dropped. Total holdings E and equity are
recomputed from this ledger on every line, so the bot always knows what a
buy of N% will actually spend. No randomness, no wall clock, no network;
every decision is a pure function of the candles seen so far.

## Measured results (official grade-local, practice window 1–4 Dec)

| Pass | What changed | Score (pBTC) | Final BTC | Drawdown | Trades | Fees (BTC) |
|---|---|---|---|---|---|---|
| Baseline (kit momentum) | — | 0.620892 | 0.788 | 21.20% | 440 | 0.2324 |
| v1: 4h/24h trend, tight exits | first working bot | 0.960712 | 0.983 | 2.29% | 10 | 0.0089 |
| v2: patient regime, 12h momentum | wider exits, no short-term signals | 1.028501 | 1.051 | 2.12% | 9 | 0.0109 |
| v3: + breakout (near-12h-high) filter | entries only at 12h highs | 1.045824 | 1.065 | 1.78% | 3 | 0.0056 |

Rejected along the way, with evidence: pyramiding into strengthening
momentum (score fell to 1.008 — the add fired on a chop spike in RAY and
amplified a whipsaw loss); momentum exits (cost ~1–2% in the up regime);
a 1.5% equity guard (too tight, fired on chop noise, score 0.999);
buy thresholds below +1.5% (extra chop entries, score ~1.005).

## Robustness (same bot, other windows — the final window is unseen data)

| Window | Score | Final BTC | Drawdown | Trades |
|---|---|---|---|---|
| Practice, full | 1.045824 | 1.065 | 1.78% | 3 |
| Practice, first half (flat) | 0.9908 | 1.000 | 0.95% | 1 |
| Practice, second half (rally) | 1.0408 | 1.060 | 1.78% | 3 |
| Time-reversed (crash first) | 0.9758 | 0.994 | 1.82% | 2 |
| Synthetic −11% drift (bear) | 0.9875 | 1.009 | 2.08% | 5 |
| Synthetic −21% drift (bear) | 0.9807 | 1.000 | 1.93% | 3 |
| Synthetic −29% drift (bear) | 0.9594 | 0.985 | 2.55% | 6 |
| Synthetic −8% crash, then flat | 1.0167 | 1.041 | 2.31% | 5 |
| Synthetic +12% drift (bull) | 1.1555 | 1.176 | 1.76% | 3 |

For comparison, buy-and-hold 100% ETH scores 1.069 on practice but 0.722
in the −21% drift window and 0.588 in the −29% one — this bot gives up
~2% in the best case to avoid losing ~25–40% in the bad ones, and it makes
at least one filled trade in every tested window, so it stays prize-eligible.

## Determinism

Two grade-local runs produce byte-identical action logs (same
`action_log_sha256`). The bot is a pure function of its input lines.
