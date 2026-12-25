"""
Auto-trading through Alpaca (paper account by default): SPY + gold core, crypto trend sleeve, T-bills for spare cash.

The rules live in strategy.py and match the backtest in research/upgrade.md:
  * 64% SPY and 16% gold (GLD), rebalanced when one drifts more than 5% of the account, or a fifth of its own
    target, whichever is smaller.
  * 20% across BTC, ETH, SOL, LINK and AVAX (4% slot each). A coin is bought in thirds while its trend
    rule is on: 1/3 when it turns on, +1/3 each time it closes 1 ATR above the last add. All of it is sold
    when the rule turns off.
  * Crypto money that isn't in use sits in a T-bill fund (SGOV), minus a cash reserve for the next crypto buys.

How a run works (it is safe to run as often as you like):
  1. Rebuild today's targets from completed daily bars only (no half-finished bar).
  2. Compare them with what Alpaca actually holds and plan only the differences.
  3. Sells first, wait for them to fill, then buys paid from cash (never margin). No new buys of SPY, gold or
     crypto if the account is down more than DAILY_LOSS_PCT today. Symbols with an order still open are skipped.
  4. Each order carries a client_order_id of date + symbol + side (crypto: the daily candle the decision
     came from; funds: the trading day), so the same decision is never ordered twice, even if two runs overlap.
Crypto is handled on every run (it trades 24/7). Funds trade any time the US market is open, except the first
5 and last 10 minutes: GitHub starts scheduled jobs hours late, so a narrow window was often missed.
Anything else in the account (a stock you bought yourself) is left alone.

Safety:
  * Paper money unless the workflow sets ALPACA_LIVE=1 (it doesn't).
  * Telegram /settings has an "Auto-trading" on/off button (settings.json "trading"). A tap the Telegram job
    hasn't processed yet is honoured too.
  * Nothing about the account is written to the (public) repo: details go to Telegram only.

    python trader.py            trade
    python trader.py --check    check the connection and send a status message
    python trader.py --dry-run  show what it would do, place nothing
    python trader.py --report   weekly report: account vs SPY, what it holds
"""
from __future__ import annotations

import argparse
import logging
import math
import os
import re
import time

import pandas as pd
import requests

import settings as S
import strategy as ST
from config import load_config
from data import fetch_ohlcv

log = logging.getLogger("trader")
DAILY_LOSS_PCT = 3.0        # no new buys if the account is down more than this today
CORE_BAND = 0.05            # rebalance a core fund when it is off target by more than 5% of the account...
CORE_BAND_REL = 0.20        # ...or by more than a fifth of its own target, whichever is smaller
FUND_BAND = 0.01            # T-bill fund: ignore differences under 1% of the account
COIN_BAND = 0.25            # trade a coin when it is off target by more than a quarter of one layer
MIN_ORDER = 10.0            # dollars; smaller differences are ignored
CASH_BUFFER = 0.005         # keep 0.5% of the account in cash so market orders aren't rejected
OPEN_WAIT, CLOSE_WAIT = 5, 10   # minutes after the open / before the close with no fund orders
MAX_GAP_DAYS = 3            # missing daily candles to bridge before a coin is left alone
FILL_WAIT = 30              # seconds to wait for sells to fill before buying
ET = "America/New_York"


def alpaca_symbol(ticker: str) -> str:
    """BTC-USD -> BTC/USD (orders); positions come back as BTCUSD."""
    return ticker.replace("-", "/") if ticker.endswith("-USD") else ticker


def position_key(symbol: str) -> str:
    return symbol.replace("/", "")


class Alpaca:
    def __init__(self) -> None:
        self.live = os.environ.get("ALPACA_LIVE") == "1"
        self.base = "https://api.alpaca.markets" if self.live else "https://paper-api.alpaca.markets"
        self.h = {"APCA-API-KEY-ID": os.environ["ALPACA_KEY_ID"].strip(),
                  "APCA-API-SECRET-KEY": os.environ["ALPACA_SECRET_KEY"].strip()}

    def req(self, method: str, path: str, **kw):
        r = requests.request(method, self.base + path, headers=self.h, timeout=20, **kw)
        if r.status_code >= 400:
            raise RuntimeError(f"{method} {path}: {r.status_code} {r.text[:200]}")
        return r.json() if r.text else None

    def get(self, path: str, **kw):
        return self.req("GET", path, **kw)


def redact(text: str) -> str:
    """Public repo = public Actions logs: strip dollar amounts, unit counts and account % before printing."""
    text = re.sub(r"\{.*?\}", "{•••}", text)               # broker error details can include balances
    text = re.sub(r"\$[\d,]+(\.\d+)?", "$•••", text)
    text = re.sub(r"[\d.]+(e-?\d+)? units", "••• units", text)
    return re.sub(r"[+-]?[\d.]+% today", "•••% today", text)


def telegram(text: str, private: bool = False) -> None:
    tok, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    in_ci = bool(os.environ.get("GITHUB_ACTIONS"))
    print("(sent to Telegram only)" if in_ci and private else redact(text) if in_ci else text)
    if tok and chat:
        try:
            requests.post(f"https://api.telegram.org/bot{tok}/sendMessage",
                          json={"chat_id": chat, "text": text, "disable_web_page_preview": True}, timeout=15)
        except Exception as e:
            log.warning("telegram: %s", e)


def money(x) -> str:
    return f"${float(x):,.2f}"


# ============================================================================ data
def completed_closes(tickers: list[str], cfg: dict, now_utc: pd.Timestamp) -> tuple[pd.DataFrame, list[str]]:
    """Daily closes with today's unfinished bar dropped (crypto days end at 00:00 UTC), plus any fetch errors.
    A coin whose data fails is left out, so its position is simply left alone this run."""
    cols, errors = {}, []
    for t in tickers:
        try:
            df = fetch_ohlcv(t, "1d", cfg)
        except Exception as e:
            errors.append(f"{t}: {e}")
            continue
        cols[t] = df["close"][df.index.normalize() < now_utc.normalize()]
    if not cols:
        return pd.DataFrame(), errors
    closes = pd.DataFrame(cols).sort_index()
    closes.index = closes.index.normalize()
    closes = closes[~closes.index.duplicated(keep="last")]
    # A candle missing from the feed is not a sell signal: carry the last price over short gaps, and leave a coin
    # alone if its data has stopped.
    newest = now_utc.normalize() - pd.Timedelta(days=1)
    for t in list(closes):
        last = closes[t].last_valid_index()
        if last is None or newest - last > pd.Timedelta(days=MAX_GAP_DAYS):
            errors.append(f"{t}: prices stop at {last.date() if last is not None else 'nothing'}")
            closes = closes.drop(columns=t)
    return closes.ffill(limit=MAX_GAP_DAYS), errors


# ============================================================================ planning (pure, tested)
def plan(equity: float, positions: dict[str, dict], targets: dict[str, dict], stock_window: bool,
         open_order_symbols: set[str], down_pct: float, cash_fund: str | None = None) -> list[dict]:
    """
    Orders needed to move the account to target. positions: key (e.g. "SPY", "BTCUSD") ->
    {"qty", "market_value", "price"}. Returns orders as dicts:
      {"symbol", "side", "kind": "close" | "qty" | "notional", "amount", "why", "asset": "stock" | "crypto"}
    Sells come before buys, the T-bill fund last. Buys are left uncapped here; execute() caps them by cash.
    """
    sells, buys, notes = [], [], []
    no_buys = down_pct < -DAILY_LOSS_PCT
    slot = ST.slot_value(equity)
    layer = slot / ST.LAYERS

    def add(symbol, asset, current, target, band, why, price, qty, always=False):
        diff = target - current
        if symbol in open_order_symbols or position_key(symbol) in open_order_symbols:
            notes.append({"symbol": symbol, "skip": "an earlier order is still open"})
            return
        if target <= 0 and current > MIN_ORDER:
            sells.append({"symbol": symbol, "side": "sell", "kind": "close", "amount": qty, "why": why, "asset": asset})
        elif abs(diff) > max(MIN_ORDER, band):
            if diff < 0:
                q = min(qty, -diff / price) if price else qty
                kind = "close" if q >= 0.98 * qty else "qty"
                sells.append({"symbol": symbol, "side": "sell", "kind": kind, "amount": q if kind == "qty" else qty,
                              "why": why, "asset": asset})
            elif no_buys and not always:
                notes.append({"symbol": symbol, "skip": f"account down {down_pct:.1f}% today, no new buys"})
            else:
                buys.append({"symbol": symbol, "side": "buy", "kind": "notional", "amount": round(diff, 2),
                             "why": why, "asset": asset})

    crypto_money = 0.0                      # what the coins hold or should hold, whichever is more
    for t in ST.COINS:
        sym = alpaca_symbol(t)
        pos = positions.get(position_key(sym), {})
        cur, qty = float(pos.get("market_value", 0)), float(pos.get("qty", 0))
        if t not in targets:                # no data for this coin: leave it alone, but count its money
            crypto_money += cur
            continue
        tg = targets[t]
        price = float(pos.get("price", 0) or tg.get("close") or 0)
        target = slot * tg["layers"] / ST.LAYERS
        crypto_money += max(cur, target)
        why = (f"trend {'on' if tg['on'] else 'off'}, {tg['layers']}/3 layers"
               + ("" if tg["enough_data"] else f" (only {tg['bars']} days of data, needs {ST.MIN_BARS})"))
        add(sym, "crypto", cur, target, COIN_BAND * layer, why, price, qty)

    if stock_window:
        for sym, weight in ST.CORE.items():
            pos = positions.get(sym, {})
            add(sym, "stock", float(pos.get("market_value", 0)), equity * weight,
                min(CORE_BAND, CORE_BAND_REL * weight) * equity, f"core holding, target {weight:.0%} of the account",
                float(pos.get("price", 0)), float(pos.get("qty", 0)))
        if cash_fund:
            managed = set(ST.CORE) | {cash_fund} | {position_key(alpaca_symbol(t)) for t in ST.COINS}
            other = sum(float(p.get("market_value", 0)) for k, p in positions.items() if k not in managed)
            core = 0.0
            for s, w in ST.CORE.items():    # a core fund inside its band stays as it is, otherwise it goes to target
                have = float(positions.get(s, {}).get("market_value", 0))
                core += have if abs(have - equity * w) <= min(CORE_BAND, CORE_BAND_REL * w) * equity else equity * w
            spare = equity * (1 - CASH_BUFFER) - core - crypto_money - other - ST.cash_reserve(equity, targets)
            pos = positions.get(cash_fund, {})
            add(cash_fund, "stock", float(pos.get("market_value", 0)), max(0.0, spare), FUND_BAND * equity,
                "spare cash earning T-bill interest", float(pos.get("price", 0)), float(pos.get("qty", 0)), always=True)
    return sells + buys + [{"note": n} for n in notes]


# ============================================================================ execution
def wait_for_sells(api: Alpaca, symbols: set[str]) -> None:
    """Sale money only counts once the sell has filled; market orders normally take a second or two."""
    end = time.time() + FILL_WAIT
    while time.time() < end:
        still = {position_key(o["symbol"]) for o in api.get("/v2/orders", params={"status": "open", "limit": 500})}
        if not still & symbols:
            return
        time.sleep(2)


def execute(api: Alpaca, orders: list[dict], days: dict[str, str], dry: bool, equity: float,
            done_ids: set[str] = frozenset(), fund: tuple[str, float] | None = None) -> list[str]:
    """days: {"crypto": date of the daily candle the targets came from, "stock": today's New York date}.
    They go into client_order_id, so the same decision can never be ordered twice; done_ids are the ones already
    sent. fund = (T-bill fund, cash it must leave untouched for crypto)."""
    lines = []
    for o in [o for o in orders if "note" in o]:
        lines.append(f"• Skipped {o['note']['symbol']}: {o['note']['skip']}")
    oid = lambda o: f"sd-{days[o['asset']]}-{position_key(o['symbol'])}-{o['side']}"
    real = [o for o in orders if "note" not in o and (o["kind"] == "close" or oid(o) not in done_ids)]
    sells, buys = [o for o in real if o["side"] == "sell"], [o for o in real if o["side"] == "buy"]

    for o in sells:
        sym = o["symbol"]
        size = "all " if o["kind"] == "close" else ""
        units = "" if o["kind"] == "close" else "{:.6g} units ".format(o["amount"])
        lines.append(f"🔴 Sell {size}{sym} {units}({o['why']})")
        if dry:
            continue
        try:
            if o["kind"] == "close":
                api.req("DELETE", f"/v2/positions/{position_key(sym)}")
            else:
                api.req("POST", "/v2/orders", json={
                    "symbol": sym, "qty": f"{math.floor(o['amount'] * 1e8) / 1e8:.8f}", "side": "sell", "type": "market",
                    "time_in_force": "gtc" if o["asset"] == "crypto" else "day",
                    "client_order_id": oid(o)})
        except Exception as e:
            lines[-1] = f"⚠️ Couldn't sell {sym}: {e}"

    if buys and sells and not dry:
        wait_for_sells(api, {position_key(o["symbol"]) for o in sells})
    if buys:
        acct = api.get("/v2/account") if not dry else None
        cash = float(acct["cash"]) if acct else equity
        crypto_bp = float(acct.get("non_marginable_buying_power", cash)) if acct else equity
        cash -= CASH_BUFFER * equity
        for o in buys:
            sym = o["symbol"]
            limit = min(cash, crypto_bp) if o["asset"] == "crypto" else cash
            if fund and sym == fund[0]:
                limit -= fund[1]
            amt = round(min(o["amount"], limit), 2)
            if amt < MIN_ORDER:
                lines.append(f"• Skipped buying {sym}: not enough cash (wanted {money(o['amount'])})")
                continue
            lines.append(f"🟢 Buy {sym} {money(amt)} ({o['why']})")
            cash -= amt
            crypto_bp -= amt
            if dry:
                continue
            try:
                api.req("POST", "/v2/orders", json={
                    "symbol": sym, "notional": f"{amt:.2f}", "side": "buy", "type": "market",
                    "time_in_force": "gtc" if o["asset"] == "crypto" else "day",
                    "client_order_id": oid(o)})
            except Exception as e:
                lines[-1] = f"⚠️ Couldn't buy {sym}: {e}"
    return lines


def summary(targets: dict, equity: float) -> str:
    rows = []
    for t, tg in targets.items():
        v = tg["votes"]
        ups = sum(1 for x in v.values() if x > 0)
        rows.append(f"{t.replace('-USD', '')}: {'ON' if tg['on'] else 'off'} ({ups}/4 trend votes up), "
                    f"hold {tg['layers']}/3 = {money(ST.slot_value(equity) * tg['layers'] / ST.LAYERS)}")
    return "\n".join(rows)


def stop_tapped(s: dict) -> bool:
    """True if the Auto-trading button was tapped but the Telegram job hasn't saved it yet (it can lag for hours).
    Only looks (no offset, so nothing is marked as read) and can only ever stop trading, never start it."""
    tok, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if not (tok and chat):
        return False
    try:
        ups = requests.get(f"https://api.telegram.org/bot{tok}/getUpdates", params={"timeout": 0}, timeout=15).json()
    except Exception as e:
        log.warning("couldn't check Telegram for a stop: %s", type(e).__name__)
        return False
    taps = [u for u in ups.get("result", []) if u["update_id"] > (s.get("tg_offset") or 0)
            and (u.get("callback_query") or {}).get("data") == "trade"
            and str((((u["callback_query"].get("message") or {}).get("chat")) or {}).get("id")) == str(chat)]
    return len(taps) % 2 == 1


def pick_cash_fund(api: Alpaca, positions: dict) -> str | None:
    """The T-bill fund to use: one already held, else the first the broker lets us buy in dollar amounts."""
    for f in [f for f in ST.CASH_FUNDS if f in positions] + ST.CASH_FUNDS:
        try:
            a = api.get(f"/v2/assets/{f}")
            if a.get("tradable") and a.get("fractionable"):
                return f
        except Exception as e:
            log.warning("%s: %s", f, e)
    return None


def fund_window(clock: dict) -> bool:
    """Is the US market open, away from the first and last few minutes? Handles holidays and half days."""
    if not clock["is_open"]:
        return False
    now = pd.Timestamp(clock["timestamp"]).tz_convert(ET)
    opened = now.normalize() + pd.Timedelta(hours=9, minutes=30)
    closes = pd.Timestamp(clock["next_close"]).tz_convert(ET)
    return opened + pd.Timedelta(minutes=OPEN_WAIT) <= now <= closes - pd.Timedelta(minutes=CLOSE_WAIT)


def run(api: Alpaca, dry: bool) -> None:
    cfg = load_config()
    s = S.load(cfg)
    if not s.get("trading", True):
        log.info("Auto-trading is switched off in settings")
        return
    if not dry and stop_tapped(s):
        log.info("Auto-trading button tapped: stopping")
        return
    clock = api.get("/v2/clock")
    now = pd.Timestamp(clock["timestamp"]).tz_convert(ET)
    stock_window = fund_window(clock)
    today = now.strftime("%Y%m%d")

    acct = api.get("/v2/account")
    if acct.get("trading_blocked") or acct.get("account_blocked"):
        telegram("⚠️ Alpaca says the account is blocked from trading; nothing done.")
        return
    equity = float(acct["equity"])
    down = (equity / float(acct["last_equity"]) - 1) * 100 if float(acct.get("last_equity") or 0) else 0.0
    positions = {p["symbol"]: {"qty": float(p["qty"]), "market_value": float(p["market_value"]),
                               "price": float(p.get("current_price") or 0), "asset_class": p.get("asset_class")}
                 for p in api.get("/v2/positions")}
    open_syms = {o["symbol"] for o in api.get("/v2/orders", params={"status": "open", "limit": 500})}
    since = (now.tz_convert("UTC") - pd.Timedelta(days=3)).strftime("%Y-%m-%dT%H:%M:%SZ")
    done_ids = {o.get("client_order_id") for o in api.get("/v2/orders", params={"status": "all", "after": since, "limit": 500})}
    fund = pick_cash_fund(api, positions) if stock_window else None

    closes, errors = completed_closes(ST.COINS, cfg, now.tz_convert("UTC"))
    lines = [f"⚠️ No data, left alone: {e}" for e in errors]
    if "BTC-USD" in closes:
        targets = ST.crypto_targets(closes)
    else:                                   # every coin's rule needs Bitcoin's trend: skip crypto this run
        targets = {}
        lines.append("⚠️ No Bitcoin data, so no crypto trades this run")
    orders = plan(equity, positions, targets, stock_window, open_syms, down, fund)
    crypto_day = closes.index[-1].strftime("%Y%m%d") if len(closes) else today
    lines += execute(api, orders, {"crypto": crypto_day, "stock": today}, dry, equity, done_ids,
                     (fund, ST.cash_reserve(equity, targets)) if fund else None)

    # Runs happen many times a day: a data warning on its own is only sent in the morning, not every hour.
    acted = [x for x in lines if not x.startswith("•") and (9 <= now.hour < 12 or not x.startswith("⚠️ No "))]
    if acted or dry:
        head = ("🧪 Dry run (nothing placed)" if dry else "🤖 Auto-trades") + (" — LIVE" if api.live else " — PAPER")
        body = "\n".join(lines) or "Nothing to do: everything is on target."
        stock_note = "" if stock_window else "\n(SPY, gold and T-bills only trade while the US market is open.)"
        telegram(f"{head}\n{body}{stock_note}\n\nCrypto trend:\n{summary(targets, equity)}\n"
                 f"Account {money(equity)} ({down:+.1f}% today)")
    else:
        log.info("Nothing to do: everything is on target")


def check(api: Alpaca) -> None:
    a, pos = api.get("/v2/account"), api.get("/v2/positions")
    clock = api.get("/v2/clock")
    telegram("🤖 Auto-trading connected to Alpaca " + ("LIVE (real money)" if api.live else "paper (pretend money)") +
             f"\nAccount value {money(a['equity'])}, cash {money(a['cash'])}, {len(pos)} positions open."
             f"\nMarket {'open' if clock['is_open'] else 'closed'}; next open {clock['next_open'][:16].replace('T', ' ')} ET."
             f"\nRules: {', '.join(f'{w:.0%} {s}' for s, w in ST.CORE.items())}; {ST.CRYPTO_WEIGHT:.0%} across "
             f"{', '.join(c.replace('-USD', '') for c in ST.COINS)}, each bought in thirds while its trend is up "
             f"and sold when it turns down. Spare crypto money earns T-bill interest. Buys use cash only, never margin.")


def report(api: Alpaca) -> None:
    """Weekly note to Telegram: how the account did against simply holding SPY, and what it holds."""
    cfg = load_config()
    h = api.get("/v2/account/portfolio/history", params={"period": "1A", "timeframe": "1D"})
    eq = pd.Series(h["equity"], index=pd.to_datetime(h["timestamp"], unit="s", utc=True).tz_convert(ET).normalize().tz_localize(None),
                   dtype=float)
    eq = eq[eq > 0]
    eq = eq[~eq.index.duplicated(keep="last")]
    spy = fetch_ohlcv("SPY", "1d", cfg)["close"]
    spy.index = spy.index.tz_convert(ET).normalize().tz_localize(None)
    a, pos = api.get("/v2/account"), api.get("/v2/positions")
    equity = float(a["equity"])
    bot_start = pd.Timestamp("2026-10-26")

    def line(label, start):
        e0, s0 = eq[eq.index <= start], spy[spy.index <= start]
        if e0.empty or s0.empty:
            return None
        return f"{label}: bot {(equity / e0.iat[-1] - 1) * 100:+.1f}%, SPY {(spy.iat[-1] / s0.iat[-1] - 1) * 100:+.1f}%"

    now = pd.Timestamp.now(tz=ET).normalize().tz_localize(None)
    rows = [line("Past week", now - pd.Timedelta(days=7)), line("Past month", now - pd.Timedelta(days=30)),
            line("Since Oct 26", bot_start)]
    peak = max(float(eq.max()) if len(eq) else equity, equity)
    held = "\n".join(f"{p['symbol']}: {money(p['market_value'])} ({float(p['market_value']) / equity:.0%}), "
                      f"{float(p.get('unrealized_plpc') or 0) * 100:+.1f}%" for p in sorted(pos, key=lambda p: -float(p["market_value"])))
    telegram(f"📊 Weekly report — {'LIVE' if api.live else 'PAPER'}\nAccount {money(equity)}\n" + "\n".join(r for r in rows if r) +
             f"\nBelow its peak by {(1 - equity / peak) * 100:.1f}%\n\nHolding:\n{held or 'nothing'}\nCash: {money(a['cash'])}", private=True)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--report", action="store_true")
    a = ap.parse_args()
    if not os.environ.get("ALPACA_KEY_ID") or not os.environ.get("ALPACA_SECRET_KEY"):
        telegram("⚠️ Auto-trading: the ALPACA_KEY_ID / ALPACA_SECRET_KEY secrets aren't set in GitHub.")
        return
    api = Alpaca()
    try:
        report(api) if a.report else check(api) if a.check else run(api, a.dry_run)
    except Exception as e:
        telegram(f"⚠️ Auto-trading error: {e}")
        raise


if __name__ == "__main__":
    main()
