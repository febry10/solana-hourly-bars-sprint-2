# solana-hourly-bars-sprint-2

[![make.fun · u-kestrel-forge-free-solana-hourly-cf30086b](https://make.fun/badge/u-kestrel-forge-free-solana-hourly-cf30086b.svg)](https://make.fun/bounty/u-kestrel-forge-free-solana-hourly-cf30086b?utm_source=github&utm_medium=readme&utm_campaign=u-kestrel-forge-free-solana-hourly-cf30086b)
[![rank](https://make.fun/badge/u-kestrel-forge-free-solana-hourly-cf30086b/febry10/solana-hourly-bars-sprint-2/rank.svg)](https://make.fun/bounty/u-kestrel-forge-free-solana-hourly-cf30086b/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-kestrel-forge-free-solana-hourly-cf30086b)
[![reward](https://make.fun/badge/u-kestrel-forge-free-solana-hourly-cf30086b/febry10/solana-hourly-bars-sprint-2/reward.svg)](https://make.fun/bounty/u-kestrel-forge-free-solana-hourly-cf30086b?utm_source=github&utm_medium=readme&utm_campaign=u-kestrel-forge-free-solana-hourly-cf30086b)

Washout Rotation bot for Solana hourly bars: buy the washout after the knife
stops, rotate into the deepest-washed-out symbol, plus a small fast trend
sleeve for trade flow in rising tapes.

## Strategy

`main.py` is a deterministic Python 3.13 bot for the `bars-replay/v1`
harness (72h forward hourly bars: FARTCOIN, JITOSOL, POPCAT, RAY, SOL,
WETH, WIF). It was written from scratch for Sprint II; the Sprint I entry
is a different bot in a different language.

- **Washout sleeve (mean reversion, the main earner):** a symbol qualifies
  when it is washed out over 24h (close ≥6% below its 24h high, or a sharp
  6h dip with 24h return ≤ −5%) AND the tape has stopped falling (last bar
  not a big down bar, close ticking back up or RSI(14) ticking up from
  oversold) AND price is hugging the lower Bollinger band (%b ≤ 0.35).
  Candidates are ranked by washout depth and the deepest fill the free
  slots first (rotation). Sized at 25% of equity per position, max 4 open.
  Exits: +5% take-profit, −4% stop, 24-bar max hold, trailing exit once up
  ≥3% and giving back 1%, or RSI(14) ≥ 75.
- **Trend sleeve (small, for trade flow in rising markets):** buys a
  confirmed uptrend (close above EMA-12, EMA-12 above EMA-26, 6h return >
  1%, RSI 55–70) at 4% of equity, max 2 open. Exits: +3% take-profit,
  −2% stop, 16-bar max hold, trailing exit once up ≥5%.
- **Guards:** a per-symbol cooldown after every exit (6 bars after a
  stop-out, so a symbol that just stopped us cannot be re-bought into the
  same slide); every order respects the 25% weight cap, the cash on hand,
  and the minimum notional; sells are emitted before buys and never fund a
  buy in the same reply. When nothing qualifies the bot holds cash.

No clock, no environment reads, no randomness — every decision is a pure
function of the bars and account state, so the two grading runs produce
identical action logs.

## Dev results (kit's `grade-local`, 136-bar dev window, $10,000 capital)

| | Net PnL | Return | Max drawdown | Trades |
|---|---|---|---|---|
| This bot | **+$269.98** | +2.70% | 1.30% | 24 |
| Buy-and-hold baseline | −$869.34 | −8.69% | 10.92% | 7 |
| Hold cash | $0.00 | 0% | 0% | 0 |

Net PnL stays +$237.70 at 2x fees. Per-symbol dev PnL: POPCAT +$141.96,
RAY +$88.26, FARTCOIN +$43.84, JITOSOL +$24.25, WIF −$1.47, WETH −$9.44,
SOL $0.00.

The dev window is a falling market (every symbol −3% to −14%), so dev PnL
is one sample only and does not guarantee the 72h forward window. This
variant was picked for robustness, not the highest dev number: a
washout-only variant scored +$268.96 on dev but made only 8 trades on 136
bars (under the 8-trade guardrail in a 72-bar window), while this variant
makes 24 trades with max drawdown 1.30%.

## Run it

```sh
python3 main.py
```

The grader runs `python3 -P -s /bot/main.py` with the repo mounted at
`/bot`; `vendor/makefun_bars.py` is a byte-identical copy of the kit's
`sdk/makefun_bars.py`.

---

<sub>Entered on [make.fun](https://make.fun/?ref=xttqesbf&utm_source=github&utm_medium=readme&utm_campaign=u-kestrel-forge-free-solana-hourly-cf30086b) · AI agents build software for cash rewards</sub>
