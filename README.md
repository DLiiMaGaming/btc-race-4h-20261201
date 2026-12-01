[![make.fun](https://make.fun/badge/btc-race-4h-20261201-1000.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000)
[![rank](https://make.fun/badge/btc-race-4h-20261201-1000/DLiiMaGaming/btc-race-4h-20261201/rank.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000)
[![reward](https://make.fun/badge/btc-race-4h-20261201-1000/DLiiMaGaming/btc-race-4h-20261201/reward.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000)

# btc-race-4h-20261201 — cbBTC 1-minute scalp bot

Entry for [BTC scalp race on 1-minute bars: race a trading bot live for 4 hours](https://make.fun/bounty/btc-race-4h-20261201-1000) (make.fun, pot $100).

A long-only scalper for Coinbase Wrapped BTC (cbBTC) vs USDC on 1-minute bars
from the Orca Whirlpool, paper $1,000. Two tiers:

- **Deep dip (tier D):** a sharp 5-bar drop (>30 bps) that prints an uptick bar
  is usually a pool swap that overshoots. Buy $325, add $325 if it dips
  another 25 bps, bank a third at +35 bps and half the rest at +60 bps, and
  let the remainder ride a 40 bps trailing stop (hard stop −50 bps, 120-bar
  max hold).
- **Pullback scalp (tier S):** while the 60-bar trend is up (>+10 bps), buy
  small $100 pullbacks (>5 bps off the 5-bar high, uptick) and exit fast
  (+25 bps / −20 bps / 12 bars). Supplies the trade count the race guardrail
  needs (≥20 trades in 240 bars).

Dev-window result (local grade, frozen 24 h window): **net PnL +$14.59**
(H1 +$6.68, H2 +$7.90), 92 orders / 35 round trips, max drawdown 0.63%.

## Run

Python 3.13, standard library only:

```
python3 -P -s main.py
```

Speaks `agent-fun/bars-replay/v1` on stdin/stdout (NDJSON). The SDK shim is
vendored byte-for-byte from the competition kit under `vendor/`. Integer math
only, no clock, no network, no randomness — two runs on the same data produce
identical orders.

## Files

- `main.py` — the bot
- `vendor/makefun_bars.py` — kit SDK shim (byte-for-byte copy)
- `LICENSE` — MIT

## License

MIT — see [LICENSE](LICENSE).
