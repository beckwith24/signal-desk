# Bot upgrade test (data to 2026-12-24)

Long history on purpose: ETFs from 2003 (so 2008 is in the test), coins from 2015. Every rule uses textbook
settings fixed before looking. A signal at the close of day t is filled at the close of t+1. Costs per side:
ETFs 3 bp, crypto 30 bp. T-bill yield = ^IRX less 0.10% a year (what a fund like SGOV/BIL keeps).
Train = before 2021, test = 2021 on. A change is adopted only if it helps in BOTH halves.

## 1. The core (whole account in it, no crypto)

| Core | 07-20 per yr % | Sharpe | Worst drop % | 2021+ per yr % | Sharpe | Worst drop % |
|---|---|---|---|---|---|---|
| Hold SPY (now) | 9.5 | 0.54 | -55.2 | 13.7 | 0.84 | -24.5 |
| SPY, T-bills when under 200-day (monthly check) | 9.0 | 0.74 | -20.9 | 7.6 | 0.64 | -26.2 |
| SPY sized by 3 trend votes (monthly) | 8.4 | 0.72 | -18.1 | 9.4 | 0.81 | -20.8 |
| Dual momentum: SPY / international / bonds | 6.8 | 0.48 | -33.7 | 9.4 | 0.68 | -23.2 |
| 5-asset trend (Faber GTAA) | 3.6 | 0.47 | -17.3 | 6.8 | 0.91 | -8.8 |
| Stronger of SPY / QQQ (6-month) | 13.7 | 0.69 | -61.7 | 12.0 | 0.68 | -27.9 |
| Stronger of SPY / QQQ, T-bills under 200-day | 13.4 | 0.92 | -24.9 | 6.0 | 0.44 | -29.5 |
| 50 / 50 SPY and QQQ | 13.0 | 0.69 | -53.7 | 14.2 | 0.77 | -29.8 |
| 80% SPY + 20% gold | 9.7 | 0.63 | -43.9 | 13.6 | 0.94 | -21.2 |
| 80% SPY + 20% gold while gold is above 200-day | 9.4 | 0.62 | -45.0 | 13.2 | 0.95 | -20.6 |
| SPY sized to 15% volatility (no borrowing) | 8.9 | 0.71 | -33.6 | 11.6 | 0.87 | -19.2 |
| 1.5x SPY above 200-day, T-bills below (borrows) | 12.3 | 0.7 | -30.2 | 8.8 | 0.54 | -38.0 |

## 2. The crypto sleeve on its own

| Sleeve | 16-20 per yr % | Sharpe | Worst drop % | 2021+ per yr % | Sharpe | Worst drop % |
|---|---|---|---|---|---|---|
| Now: 5 coins, pyramid | 139.2 | 1.95 | -37.9 | 38.6 | 1.08 | -41.8 |
| + spare cash in T-bills | 140.8 | 1.96 | -37.5 | 41.8 | 1.15 | -39.4 |
| + Bitcoin weekly gate (40-week average) | 127.5 | 1.9 | -37.5 | 50.2 | 1.38 | -27.9 |
| BTC + ETH only | 123.8 | 1.87 | -41.5 | 24.5 | 0.82 | -48.0 |
| All 20 coins Alpaca has listed | 103.0 | 1.71 | -40.3 | 52.5 | 1.28 | -40.3 |
| Bitcoin vote on 100-day instead of 50 | 156.1 | 2.09 | -37.0 | 48.6 | 1.28 | -28.5 |
| Hold the 5 coins | 186.4 | 1.68 | -84.6 | 34.5 | 0.77 | -84.8 |

## 3. Panic dips (buy an index fund on a deep dip in an uptrend while VIX > 3-month VIX)

- SPY: 2007-2020 23 trades, +0.13% each, 65% won; 2021 on 4 trades, +2.12% each, 100% won.
- QQQ: 2007-2020 23 trades, +0.90% each, 78% won; 2021 on 1 trades, +1.44% each, 100% won.

## 4. The whole account

| Account | 16-20 per yr % | Sharpe | Worst drop % | 2021+ per yr % | Sharpe | Worst drop % | Since bot switched (Oct 26) % |
|---|---|---|---|---|---|---|---|
| Hold SPY only | 15.1 | 0.84 | -33.7 | 13.6 | 0.84 | -24.5 | -3.0 |
| Bot now: 80% SPY / 20% crypto trend | 37.7 | 1.75 | -29.9 | 19.7 | 1.17 | -23.1 | -2.4 |
| A. + spare cash in T-bills | 37.9 | 1.76 | -29.9 | 20.3 | 1.2 | -23.0 | -2.3 |
| B. A + spare cash buys QQQ panic dips | 38.2 | 1.76 | -29.8 | 20.3 | 1.2 | -23.0 | -2.3 |
| C. Spare crypto cash sits in SPY | 39.1 | 1.62 | -34.4 | 21.0 | 1.1 | -27.2 | -3.0 |
| D. A + Bitcoin weekly gate | 36.1 | 1.72 | -29.8 | 21.4 | 1.29 | -19.8 | -2.3 |
| E. A + all Alpaca coins | 32.4 | 1.53 | -31.1 | 22.6 | 1.28 | -22.5 | -2.3 |
| F. A at 70 / 30 | 49.8 | 1.95 | -28.0 | 23.4 | 1.27 | -24.9 | -1.9 |
| G. A + SPY 200-day guard | 32.8 | 1.87 | -18.7 | 15.1 | 1.09 | -26.0 | -2.3 |
| H. A + SPY sized by trend votes | 31.7 | 1.81 | -16.9 | 16.6 | 1.22 | -21.8 | -1.7 |
| I. A + a fifth of the core in gold | 37.7 | 1.94 | -25.4 | 20.2 | 1.3 | -20.9 | -3.3 |
| J. A + core in stronger of SPY / QQQ | 44.4 | 1.85 | -25.4 | 18.9 | 1.03 | -26.1 | -4.4 |
| K. J + 200-day guard | 37.5 | 1.89 | -18.9 | 13.7 | 0.89 | -29.1 | -4.4 |
| L. A + dual-momentum core | 30.6 | 1.54 | -29.9 | 16.6 | 1.1 | -23.6 | -3.2 |
| M. A + 1.5x SPY above 200-day (borrows) | 36.3 | 1.69 | -25.6 | 16.2 | 0.92 | -35.6 | -4.1 |

## 5. The live trading code, replayed day by day

`replay_trader.py` runs the real order planner over history: each coin's fixed 4% slot, the rebalancing bands, the cash reserve and the no-buys-after-a-bad-day rule. These are the numbers to compare the live account with. They are lower than section 4 because the live bot keeps a slot empty until its coin has 400 days of history.

| Version | 16-20 per yr % | Sharpe | Worst drop % | 2021+ per yr % | Sharpe | Worst drop % | 2022 % | Since Oct 26 % | Orders/yr |
|---|---|---|---|---|---|---|---|---|---|
| Hold SPY | 15.4 | 0.86 | -33.7 | 13.7 | 0.84 | -24.5 | -18.2 | -3.0 | 0 |
| Old bot (80% SPY, 20% crypto, 50-day Bitcoin vote) | 21.2 | 1.3 | -28.6 | 17.5 | 1.11 | -23.3 | -21.2 | -2.3 | 150 |
| New bot | 21.1 | 1.54 | -24.1 | 18.3 | 1.29 | -18.4 | -13.1 | -3.2 | 174 |
| New, no gold | 21.7 | 1.33 | -28.6 | 18.9 | 1.19 | -20.9 | -16.0 | -2.2 | 173 |
| New, 50-day Bitcoin vote | 20.7 | 1.51 | -23.9 | 17.8 | 1.24 | -21.2 | -18.5 | -3.1 | 202 |
| New, spare cash idle | 20.9 | 1.52 | -24.3 | 17.8 | 1.25 | -18.6 | -13.4 | -3.3 | 128 |
| New at 70% core / 30% crypto | 24.2 | 1.79 | -22.5 | 21.2 | 1.39 | -17.8 | -12.1 | -2.8 | 180 |
