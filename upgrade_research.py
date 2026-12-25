"""
Bot-upgrade test: which changes to the live portfolio (80% SPY + 20% crypto trend pyramid) actually help?

Long history on purpose: ETFs from 2003 (so 2008 is in the test), coins from 2015. Every rule uses textbook
settings fixed before looking. A signal at the close of day t is filled at the close of t+1. Costs per side:
ETFs 3 bp, crypto 30 bp. T-bill yield = ^IRX less 0.10% a year (what a fund like SGOV/BIL keeps).
Train = before 2021, test = 2021 on. A change is adopted only if it helps in BOTH halves.

    python upgrade_research.py [prices.csv.gz]     -> research/upgrade.md, research/upgrade.json
Prices come from fetch_upgrade_data.py (Yahoo, adjusted closes).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

import strategy as ST

ROOT = Path(__file__).parent
SPLIT = pd.Timestamp("2021-01-01")
LAG = 2
C_ETF, C_COIN = 0.0003, 0.0030
sma = lambda s, n: s.rolling(n, min_periods=n).mean()


def load(path):
    d = pd.read_csv(path, index_col=0, parse_dates=True)
    etf = d[["SPY", "QQQ", "EFA", "AGG", "IEF", "GLD", "DBC", "VNQ", "^VIX", "^VIX3M", "^IRX"]]
    etf = etf[etf["SPY"].notna()].copy()
    etf[["^IRX", "^VIX", "^VIX3M"]] = etf[["^IRX", "^VIX", "^VIX3M"]].ffill(limit=5)
    coins = d.drop(columns=[c for c in d.columns if c in etf.columns or c in ("IWM", "EEM", "TLT", "BIL", "SSO")])
    return etf, coins.loc["2014-09-17":].ffill(limit=3)          # Yahoo sometimes drops a day; live does the same


def run(px, w, cost, tb=None, lev_cost=None):
    """Net daily returns. Weight not invested earns `tb` (daily T-bill return) if given; weight above 1 pays it + 0.75%/yr."""
    ret = px.pct_change(fill_method=None).fillna(0)
    held = w.reindex(px.index).fillna(0).shift(LAG).fillna(0)
    r = (held * ret).sum(axis=1) - held.diff().abs().sum(axis=1).fillna(0) * cost
    gross = held.sum(axis=1)
    if tb is not None:
        r = r + (1 - gross).clip(lower=0) * tb
    over = (gross - 1).clip(lower=0)
    if (over > 0).any():
        r = r - over * (tb + 0.0075 / 252)
    return r


def stats(r, ann):
    r = r.dropna()
    eq = (1 + r).cumprod()
    yrs = len(r) / ann
    cagr = eq.iat[-1] ** (1 / yrs) - 1
    dd = float((eq / eq.cummax() - 1).min())
    return {"cagr": round(cagr * 100, 1), "sharpe": round(float(r.mean() / r.std() * np.sqrt(ann)), 2) if r.std() else 0,
            "dd": round(dd * 100, 1), "calmar": round(cagr / -dd, 2) if dd else None}


def month_end(idx):
    return idx.to_series().groupby(idx.to_period("M")).transform("max") == idx


# ------------------------------------------------------------------ the 80%: what to hold instead of plain SPY
def cores(e: pd.DataFrame, tb: pd.Series) -> dict[str, pd.Series]:
    me = month_end(e.index)
    m = lambda w: w.where(me).ffill().fillna(0)
    spy, out = e["SPY"], {}
    one = lambda s: pd.DataFrame({"SPY": s})
    up200 = (spy > sma(spy, 200)).astype(float)
    out["Hold SPY (now)"] = run(e[["SPY"]], one(pd.Series(1.0, e.index)), C_ETF, tb)
    out["SPY, T-bills when under 200-day (monthly check)"] = run(e[["SPY"]], one(m(up200)), C_ETF, tb)
    tb12 = (1 + tb).rolling(252).apply(np.prod, raw=True) - 1
    vote = pd.concat([(spy > sma(spy, 100)), (spy > sma(spy, 200)), (spy / spy.shift(252) - 1 > tb12)], axis=1).mean(axis=1)
    out["SPY sized by 3 trend votes (monthly)"] = run(e[["SPY"]], one(m(vote)), C_ETF, tb)
    # dual momentum (Antonacci): stronger of US / international if beating T-bills, else bonds
    r12 = e[["SPY", "EFA"]] / e[["SPY", "EFA"]].shift(252) - 1
    w = pd.DataFrame(0.0, e.index, ["SPY", "EFA", "AGG"])
    us = r12["SPY"] >= r12["EFA"]; ok = r12.max(axis=1) > tb12
    w.loc[ok & us, "SPY"] = 1; w.loc[ok & ~us, "EFA"] = 1; w.loc[~ok, "AGG"] = 1
    out["Dual momentum: SPY / international / bonds"] = run(e[["SPY", "EFA", "AGG"]], m(w), C_ETF, tb)
    # Faber GTAA-5
    five = ["SPY", "EFA", "IEF", "DBC", "VNQ"]
    out["5-asset trend (Faber GTAA)"] = run(e[five], m((e[five] > sma(e[five], 200)).astype(float) / 5), C_ETF, tb)
    # QQQ/SPY strength
    r6 = e[["SPY", "QQQ"]] / e[["SPY", "QQQ"]].shift(126) - 1
    q = (r6["QQQ"] > r6["SPY"]).astype(float)
    w = pd.DataFrame({"SPY": 1 - q, "QQQ": q})
    out["Stronger of SPY / QQQ (6-month)"] = run(e[["SPY", "QQQ"]], m(w), C_ETF, tb)
    out["Stronger of SPY / QQQ, T-bills under 200-day"] = run(e[["SPY", "QQQ"]], m(w.mul(up200, axis=0)), C_ETF, tb)
    out["50 / 50 SPY and QQQ"] = run(e[["SPY", "QQQ"]], pd.DataFrame(0.5, e.index, ["SPY", "QQQ"]), C_ETF, tb)
    # gold diversifier
    out["80% SPY + 20% gold"] = run(e[["SPY", "GLD"]], pd.DataFrame({"SPY": 0.8, "GLD": 0.2}, e.index), C_ETF, tb)
    g = (e["GLD"] > sma(e["GLD"], 200)).astype(float)
    out["80% SPY + 20% gold while gold is above 200-day"] = run(e[["SPY", "GLD"]], pd.DataFrame({"SPY": 0.8, "GLD": m(0.2 * g)}), C_ETF, tb)
    # volatility sizing / leverage
    vol = spy.pct_change().rolling(20).std() * np.sqrt(252)
    out["SPY sized to 15% volatility (no borrowing)"] = run(e[["SPY"]], one((0.15 / vol).clip(upper=1).round(1)), C_ETF, tb)
    out["1.5x SPY above 200-day, T-bills below (borrows)"] = run(e[["SPY"]], one(m(1.5 * up200)), C_ETF, tb)
    return out


# ------------------------------------------------------------------ panic dips with spare cash
def panic_dip(e, t, tb):
    c = e[t]
    d = c.diff()
    up, dn = d.clip(lower=0).ewm(alpha=.5, adjust=False).mean(), (-d.clip(upper=0)).ewm(alpha=.5, adjust=False).mean()
    r2 = 100 - 100 / (1 + up / dn.replace(0, np.nan))
    entry = ((r2 < 5) & (c > sma(c, 200)) & (e["^VIX"] > e["^VIX3M"])).values
    out_ = (c > sma(c, 5)).values
    pos, on, held, n = np.zeros(len(c)), False, 0, 0
    for i in range(len(c)):
        if on:
            held += 1
            if out_[i] or held >= 20:
                on = False
        if not on and entry[i]:
            on, held = True, 0; n += 1
        pos[i] = on
    return pd.Series(pos, c.index), n, pd.Series(entry, c.index)


# ------------------------------------------------------------------ the 20%: crypto sleeve
def sleeve(coins, names, tb, layered=True, gate=False, btc_sma=50, slots=None):
    names = [n for n in names if n in coins]
    c = coins[names].copy()
    c.columns = [n + "-USD" for n in names]
    old = ST.COINS
    ST.COINS = list(c.columns)
    try:
        avg, _ = ST.trend_votes(c, btc_sma=btc_sma)
    finally:
        ST.COINS = old
    on = (avg > 0.5).fillna(False)
    if gate:
        wk = c["BTC-USD"].resample("W-SUN").last()
        up = (wk > sma(wk, 40)).astype(float).reindex(c.index, method="ffill").shift(1).fillna(0) > 0
        on = on.mul(up, axis=0).astype(bool)
    N = ST.atr_close(c)
    lay = pd.DataFrame({t: (ST.pyramid(c[t].values, on[t].values, N[t].values) / 3 if layered else on[t].astype(float)) for t in c}, index=c.index)
    old_enough = c.notna().cumsum() >= 400                     # live rule: needs 400 days of data
    n = slots or old_enough.sum(axis=1).clip(lower=1)
    w = (lay * old_enough).div(n, axis=0) if slots is None else lay * old_enough / slots
    w = w.where(w.sum(axis=1) <= 1, w.div(w.sum(axis=1).replace(0, 1), axis=0))
    return run(c, w, C_COIN, tb), w.sum(axis=1).shift(LAG).fillna(0)


def blend(parts, mix):
    """Monthly rebalanced mix of daily return streams."""
    df = pd.DataFrame(parts).fillna(0)
    a = df.to_numpy(); mixv = np.array([mix[k] for k in df]); v = mixv.copy(); out = np.empty(len(a)); mth = df.index.month
    for i in range(len(a)):
        if i and mth[i] != mth[i - 1]:
            v = v.sum() * mixv
        b = v.sum(); v = v * (1 + a[i]); out[i] = v.sum() / b - 1
    return pd.Series(out, df.index)


def main(path):
    e, coins = load(path)
    tb_e = ((e["^IRX"] / 100 - 0.001).clip(lower=0) / 252).fillna(0)
    e = e.loc["2002-07-01":]; tb_e = tb_e.reindex(e.index)
    res = {"end": str(e.index[-1].date())}
    L = [f"# Bot upgrade test (data to {res['end']})", "", __doc__.split("\n\n")[1].strip(), ""]

    # --- cores
    cr = cores(e, tb_e)
    start = pd.Timestamp("2007-03-01")           # first date every fund has 200 days of history
    res["cores"] = {k: {"2007-2020": stats(r[(r.index >= start) & (r.index < SPLIT)], 252),
                        "2021 on": stats(r[r.index >= SPLIT], 252), "all": stats(r[r.index >= start], 252)} for k, r in cr.items()}
    L += ["## 1. The core (whole account in it, no crypto)", "",
          "| Core | 07-20 per yr % | Sharpe | Worst drop % | 2021+ per yr % | Sharpe | Worst drop % |", "|---|---|---|---|---|---|---|"]
    for k, x in res["cores"].items():
        a, b = x["2007-2020"], x["2021 on"]
        L.append(f"| {k} | {a['cagr']} | {a['sharpe']} | {a['dd']} | {b['cagr']} | {b['sharpe']} | {b['dd']} |")

    # --- crypto sleeves
    cal = pd.date_range("2016-01-01", min(e.index[-1], coins.index[-1]), freq="D")
    tb_d = ((e["^IRX"] / 100 - 0.001).clip(lower=0) / 365).reindex(coins.index, method="ffill").fillna(0)
    five = ["BTC", "ETH", "SOL", "LINK", "AVAX"]
    every = [c for c in coins.columns]
    zero = tb_d * 0
    sl = {"Now: 5 coins, pyramid": sleeve(coins, five, zero), "+ spare cash in T-bills": sleeve(coins, five, tb_d),
          "+ Bitcoin weekly gate (40-week average)": sleeve(coins, five, tb_d, gate=True),
          "BTC + ETH only": sleeve(coins, ["BTC", "ETH"], tb_d),
          f"All {len(every)} coins Alpaca has listed": sleeve(coins, every, tb_d),
          "Bitcoin vote on 100-day instead of 50": sleeve(coins, five, tb_d, btc_sma=100),
          "Hold the 5 coins": (run(coins[five], coins[five].notna().astype(float).div(coins[five].notna().sum(axis=1), axis=0), C_COIN, tb_d), None)}
    res["sleeves"] = {}
    L += ["", "## 2. The crypto sleeve on its own", "", "| Sleeve | 16-20 per yr % | Sharpe | Worst drop % | 2021+ per yr % | Sharpe | Worst drop % |", "|---|---|---|---|---|---|---|"]
    for k, (r, _) in sl.items():
        r = r.reindex(cal).fillna(0)
        a, b = stats(r[r.index < SPLIT], 365), stats(r[r.index >= SPLIT], 365)
        res["sleeves"][k] = {"2016-2020": a, "2021 on": b}
        L.append(f"| {k} | {a['cagr']} | {a['sharpe']} | {a['dd']} | {b['cagr']} | {b['sharpe']} | {b['dd']} |")

    # --- panic dips
    L += ["", "## 3. Panic dips (buy an index fund on a deep dip in an uptrend while VIX > 3-month VIX)", ""]
    res["panic"] = {}
    for t in ("SPY", "QQQ"):
        pos, n, _ = panic_dip(e, t, tb_e)
        w = pd.DataFrame({t: pos})
        held = pos.shift(LAG).fillna(0); r = e[t].pct_change() * held
        tr = (held != held.shift()).cumsum()[held > 0]
        g = (1 + r[held > 0]).groupby(tr).prod() - 1 - 2 * C_ETF
        d0 = r[held > 0].index.to_series().groupby(tr).first()
        a, b = g[d0 < SPLIT], g[d0 >= SPLIT]
        res["panic"][t] = {"train": [len(a), round(a.mean() * 100, 2), round((a > 0).mean() * 100)], "test": [len(b), round(b.mean() * 100, 2), round((b > 0).mean() * 100)]}
        L.append(f"- {t}: 2007-2020 {len(a)} trades, {a.mean() * 100:+.2f}% each, {(a > 0).mean():.0%} won; 2021 on {len(b)} trades, {b.mean() * 100:+.2f}% each, {(b > 0).mean():.0%} won.")

    # --- whole account
    D = lambda r: r.reindex(cal).fillna(0)
    now0 = D(sl["Now: 5 coins, pyramid"][0]); nowt = D(sl["+ spare cash in T-bills"][0]); gate = D(sl["+ Bitcoin weekly gate (40-week average)"][0])
    allc = D(sl[f"All {len(every)} coins Alpaca has listed"][0])
    raw_inv = sl["Now: 5 coins, pyramid"][1].reindex(cal).fillna(0)
    spy_d = D(cr["Hold SPY (now)"])
    fill = now0 + (1 - raw_inv) * spy_d - raw_inv.diff().abs().fillna(0) * C_ETF        # idle crypto cash sits in SPY
    qpos, _, _ = panic_dip(e, "QQQ", tb_e)
    qr = D(e["QQQ"].pct_change() * qpos.shift(LAG).fillna(0) - qpos.shift(LAG).fillna(0).diff().abs().fillna(0) * C_ETF)
    qon = qpos.shift(LAG).reindex(cal, method="ffill").fillna(0)
    panicfill = nowt + (1 - raw_inv) * (qr - qon * tb_d.reindex(cal).fillna(0))
    pf = {"Hold SPY only": spy_d,
          "Bot now: 80% SPY / 20% crypto trend": blend({"s": spy_d, "c": now0}, {"s": .8, "c": .2}),
          "A. + spare cash in T-bills": blend({"s": spy_d, "c": nowt}, {"s": .8, "c": .2}),
          "B. A + spare cash buys QQQ panic dips": blend({"s": spy_d, "c": panicfill}, {"s": .8, "c": .2}),
          "C. Spare crypto cash sits in SPY": blend({"s": spy_d, "c": fill}, {"s": .8, "c": .2}),
          "D. A + Bitcoin weekly gate": blend({"s": spy_d, "c": gate}, {"s": .8, "c": .2}),
          "E. A + all Alpaca coins": blend({"s": spy_d, "c": allc}, {"s": .8, "c": .2}),
          "F. A at 70 / 30": blend({"s": spy_d, "c": nowt}, {"s": .7, "c": .3})}
    for k, lab in [("SPY, T-bills when under 200-day (monthly check)", "G. A + SPY 200-day guard"),
                   ("SPY sized by 3 trend votes (monthly)", "H. A + SPY sized by trend votes"),
                   ("80% SPY + 20% gold", "I. A + a fifth of the core in gold"),
                   ("Stronger of SPY / QQQ (6-month)", "J. A + core in stronger of SPY / QQQ"),
                   ("Stronger of SPY / QQQ, T-bills under 200-day", "K. J + 200-day guard"),
                   ("Dual momentum: SPY / international / bonds", "L. A + dual-momentum core"),
                   ("1.5x SPY above 200-day, T-bills below (borrows)", "M. A + 1.5x SPY above 200-day (borrows)")]:
        pf[lab] = blend({"s": D(cr[k]), "c": nowt}, {"s": .8, "c": .2})
    res["portfolio"] = {}
    L += ["", "## 4. The whole account", "", "| Account | 16-20 per yr % | Sharpe | Worst drop % | 2021+ per yr % | Sharpe | Worst drop % | Since bot switched (Oct 26) % |", "|---|---|---|---|---|---|---|---|"]
    for k, r in pf.items():
        a, b = stats(r[r.index < SPLIT], 365), stats(r[r.index >= SPLIT], 365)
        s = round(float((1 + r[r.index > "2026-10-26"]).prod() - 1) * 100, 1)
        res["portfolio"][k] = {"2016-2020": a, "2021 on": b, "since_switch": s}
        L.append(f"| {k} | {a['cagr']} | {a['sharpe']} | {a['dd']} | {b['cagr']} | {b['sharpe']} | {b['dd']} | {s} |")
    res["crypto_since_switch"] = round(float((1 + now0[now0.index > "2026-10-26"]).prod() - 1) * 100, 1)
    return L, res, dict(pf=pf, cr=cr, sl=sl, e=e, tb=tb_e, cal=cal, D=D)


if __name__ == "__main__":
    path = sys.argv[1] if len(sys.argv) > 1 else "upgrade_prices.csv.gz"
    L, res, _ = main(path)
    import replay_trader
    L += replay_trader.main(path)
    (ROOT / "research/upgrade.md").write_text("\n".join(L) + "\n")
    (ROOT / "research/upgrade.json").write_text(json.dumps(res, indent=1, default=float))
    print("\n".join(L))
