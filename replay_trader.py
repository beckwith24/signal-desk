"""Replay the live order planner (trader.plan, strategy.py) day by day and compare it with research/upgrade.md.
Decisions use closes up to yesterday and fill at today's close, crypto 30 bp and funds 3 bp per side.

    python replay_trader.py upgrade_prices.csv.gz"""
import sys

import numpy as np
import pandas as pd

import strategy as ST
import trader as T
import upgrade_research as U


def replay(path, start="2016-01-01", core=None, btc_sma=ST.BTC_SMA, fund="SGOV", crypto=None):
    """core / btc_sma / fund / crypto override the live rules, to compare with older versions."""
    saved = ST.CORE, ST.CRYPTO_WEIGHT
    ST.CORE, ST.CRYPTO_WEIGHT = core or ST.CORE, crypto or ST.CRYPTO_WEIGHT
    try:
        return _replay(path, start, btc_sma, fund)
    finally:
        ST.CORE, ST.CRYPTO_WEIGHT = saved


def _replay(path, start, btc_sma, fund):
    e, coins = U.load(path)
    c = coins[["BTC", "ETH", "SOL", "LINK", "AVAX"]].copy(); c.columns = ST.COINS
    avg, _ = ST.trend_votes(c, btc_sma=btc_sma); on = (avg > 0.5).fillna(False); N = ST.atr_close(c)
    lay = pd.DataFrame({t: ST.pyramid(c[t].values, on[t].values, N[t].values) for t in c}, index=c.index)
    ok = c.notna().cumsum() >= ST.MIN_BARS
    tb = ((e["^IRX"] / 100 - .001).clip(lower=0) / 365).reindex(c.index, method="ffill").fillna(0)
    etf = e[["SPY", "GLD"]].reindex(c.index)
    days = c.loc[start:e.index[-1]].index
    pos, cash, eq, trades, low = {}, 100_000.0, [], 0, 1e9
    last_eq = cash
    for d in days:
        i = c.index.get_loc(d); y = c.index[i - 1]
        px = {"SPY": etf["SPY"].asof(d), "GLD": etf["GLD"].asof(d), "SGOV": 1.0,
              **{T.position_key(T.alpaca_symbol(t)): c[t].iat[i] for t in c if pd.notna(c[t].iat[i])}}
        if "SGOV" in pos:
            pos["SGOV"] *= 1 + tb.iat[i]
        value = cash + sum(q * px[s] for s, q in pos.items())
        targets = {t: {"layers": int(lay.at[y, t]) if ok.at[y, t] else 0, "on": bool(on.at[y, t]), "enough_data": bool(ok.at[y, t]),
                       "bars": 0, "close": c.at[y, t]} for t in c}
        P = {s: {"qty": q, "market_value": q * px[s], "price": px[s]} for s, q in pos.items() if q * px[s] > 1e-6}
        window = pd.notna(etf["SPY"].iat[i])
        orders = T.plan(value, P, targets, window, set(), (value / last_eq - 1) * 100, fund)
        for o in orders:
            if "note" in o:
                continue
            s = T.position_key(o["symbol"]); fee = U.C_COIN if o["asset"] == "crypto" else (0 if s == "SGOV" else U.C_ETF)
            if o["side"] == "sell":
                q = pos[s] if o["kind"] == "close" else o["amount"]
                pos[s] -= q; cash += q * px[s] * (1 - fee)
            else:
                keep = T.CASH_BUFFER * value + (ST.cash_reserve(value, targets) if s == "SGOV" else 0)
                amt = min(o["amount"], cash - keep)
                if amt < T.MIN_ORDER:
                    continue
                pos[s] = pos.get(s, 0) + amt * (1 - fee) / px[s]; cash -= amt
            trades += 1
        last_eq = cash + sum(q * px[s] for s, q in pos.items())
        eq.append(last_eq); low = min(low, cash)
    return pd.Series(eq, index=days).pct_change().fillna(0), trades, low


def main(path):
    old = dict(core={"SPY": 0.80}, btc_sma=50, fund=None)
    runs = {"Old bot (80% SPY, 20% crypto, 50-day Bitcoin vote)": old, "New bot": {},
            "New, no gold": dict(core={"SPY": 0.80}), "New, 50-day Bitcoin vote": dict(btc_sma=50), "New, spare cash idle": dict(fund=None),
            "New at 70% core / 30% crypto": dict(core={"SPY": 0.56, "GLD": 0.14}, crypto=0.30)}
    e, _ = U.load(path)
    spy = e["SPY"].loc["2016-01-01":].pct_change().fillna(0)
    out = {k: replay(path, **kw) for k, kw in runs.items()}
    L = ["", "## 5. The live trading code, replayed day by day", "",
         "`replay_trader.py` runs the real order planner over history: each coin's fixed 4% slot, the rebalancing bands, the "
         "cash reserve and the no-buys-after-a-bad-day rule. These are the numbers to compare the live account with. They are "
         "lower than section 4 because the live bot keeps a slot empty until its coin has 400 days of history.", "",
         "| Version | 16-20 per yr % | Sharpe | Worst drop % | 2021+ per yr % | Sharpe | Worst drop % | 2022 % | Since Oct 26 % | Orders/yr |", "|---|---|---|---|---|---|---|---|---|---|"]
    x = {"Hold SPY": (spy, 0, 0), **out}
    for k, (r, n, _) in x.items():
        ann = 252 if k == "Hold SPY" else 365
        a, b = U.stats(r[r.index < U.SPLIT], ann), U.stats(r[r.index >= U.SPLIT], ann)
        g = lambda q: round(float((1 + q).prod() - 1) * 100, 1)
        L.append(f"| {k} | {a['cagr']} | {a['sharpe']} | {a['dd']} | {b['cagr']} | {b['sharpe']} | {b['dd']} | {g(r.loc['2022'])} | "
                 f"{g(r[r.index > '2026-10-26'])} | {round(n / (len(r) / ann))} |")
    return L


if __name__ == "__main__":
    print("\n".join(main(sys.argv[1])))
