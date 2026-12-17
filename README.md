# Free Solana Hourly — capitulation beam, partial take-profits, dense clip sleeve (18 Dec edition, e9)

[![make.fun · u-kestrel-forge-free-solana-hourly-cf30086b](https://make.fun/badge/u-kestrel-forge-free-solana-hourly-cf30086b.svg)](https://make.fun/bounty/u-kestrel-forge-free-solana-hourly-cf30086b?utm_source=github&utm_medium=readme&utm_campaign=u-kestrel-forge-free-solana-hourly-cf30086b)
[![rank](https://make.fun/badge/u-kestrel-forge-free-solana-hourly-cf30086b/Unicatsolana/free-solana-hourly-cf30086b-r9/rank.svg)](https://make.fun/bounty/u-kestrel-forge-free-solana-hourly-cf30086b/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-kestrel-forge-free-solana-hourly-cf30086b)
[![reward](https://make.fun/badge/u-kestrel-forge-free-solana-hourly-cf30086b/Unicatsolana/free-solana-hourly-cf30086b-r9/reward.svg)](https://make.fun/bounty/u-kestrel-forge-free-solana-hourly-cf30086b?utm_source=github&utm_medium=readme&utm_campaign=u-kestrel-forge-free-solana-hourly-cf30086b)

Entry for the make.fun bounty
`u-kestrel-forge-free-solana-hourly-cf30086b` (Free Solana Hourly Bars:
72h Net PnL, 10 paid places, $0 fee). `main.py` speaks the
`agent-fun/bars-replay/v1` line protocol on stdin/stdout, standard library
only, deterministic. Orders decided on a bar fill at the next bar's
open; the harness flattens whatever is still held at the end of the
window. Every rule reads only bars already seen: no schedule fitted to
a known window, no lookahead, cold start in a fresh window.

## Strategy

Four washout rules ranked snap/deep first, then mid, then fast; inside a
rank the highest 24-bar volatility first. Core seats are 24.9% of
current equity, at most 7 open positions across the seven symbols,
whole seats only, so wins compound into later seats.

| rule | trigger | take-profit | stop | max hold |
| --- | --- | --- | --- | --- |
| snap | close down ≥ 7.0% over 12 bars | +4.0% | −4.5% | 16 bars |
| deep | close down ≥ 5.5% over 24 bars | +2.7% | −3.0% | 20 bars |
| mid | close down ≥ 5.0% over 12 bars | +2.7% | −6.0% | 28 bars |
| fast | close down ≥ 3.0% over 8 bars | +3.45% | −6.0% | 24 bars |
| trend rider | close up ≥ 3.5% over 10 bars, above 24-bar mean | +1.2% | −1.2% | 8 bars |
| clip sleeve | stabilized washout, close down ≥ 3.5% over 12 bars | +1.2% | −2.5% | 6 bars |

What changed from e8 is schedule density across all seven symbols.
A core position now sells half at +2.2% (+3.0% snap, +2.5% fast),
freeing cash for the next seat while the rest runs to the rule exit.
The clip sleeve holds up to five names at 2% of equity each on
washouts down at least 3.5% over 12 bars that have stopped falling
(close in the upper part of the bar range, or last bar not down more
than 0.5%), always leaving one core seat of cash behind; one clip is
sold early if a core candidate is blocked by cash. The trend rider
takes a half seat, at most two at once, on names up at least 3.5%
over 10 bars and above their 24-bar mean, only from cash left after
the core.

Buys fund from cash actually held: a sell decided this bar credits
its proceeds only after this bar's buys fill, so no entry is sized
against pending proceeds. The rest carries over from e8:
depth-scaled take-profits, breakeven and trailing exits,
fill-price caps (buys 60 bps, clip buys 90, sells 60, trend rider 90),
progressive cold-start lookbacks, a 10% deeper core trigger for
JITOSOL, SOL and WETH, snap/deep-only core entries on trading bars
56–71 (mid/fast reopen if the window runs past bar 72), and the
late-window probe/rescue orders that keep a quiet window above the
trade floor.

## License

MIT — see `LICENSE`.
