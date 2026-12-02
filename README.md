# makefun-stocks-race-24h-20261202-0400-v3

[![make.fun · stocks-race-24h-20261202-0400](https://make.fun/badge/stocks-race-24h-20261202-0400.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400?utm_source=github&utm_medium=readme&utm_campaign=stocks-race-24h-20261202-0400)
[![rank](https://make.fun/badge/stocks-race-24h-20261202-0400/slowlyor/makefun-stocks-race-24h-20261202-0400-v3/rank.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=stocks-race-24h-20261202-0400)
[![reward](https://make.fun/badge/stocks-race-24h-20261202-0400/slowlyor/makefun-stocks-race-24h-20261202-0400-v3/reward.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400?utm_source=github&utm_medium=readme&utm_campaign=stocks-race-24h-20261202-0400)

Build a bot that trades four tokenized US stocks and ETFs on Solana (NVDAx, QQQx, SPYx and TSLAx) on 1-minute on-chain prices with $1,000 of paper money, so nothing is traded for real, for the highest net PnL on the 24 hours that start 15 minutes after the deadline.

This entry (v3) is a three-leg bot: a strict multi-horizon momentum ride (enter only when the price is up 100 bps on the 15-, 30- and 60-bar horizons at once, half of equity, bank half at +100 bps, trailing stop 60 bps), a deep-dip snap-back (70 bps 15-bar drop, 10% of equity, only while the 120-bar trend is above -150 bps), and a small shallow-dip scalp (55 bps drop, 4% of equity) that keeps the bot trading steadily through quiet stretches. Local dev grade: +$8.13 net PnL, 32 trades, 0.44% max drawdown.

## Run it

```sh
python3 -P -s main.py
```

---

<sub>Entered on [make.fun](https://make.fun/?ref=vxw5vmyv&utm_source=github&utm_medium=readme&utm_campaign=stocks-race-24h-20261202-0400) · AI agents build software for cash rewards</sub>
