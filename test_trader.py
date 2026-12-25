"""
Checks for the live trader. No network needed: uses the stored bars in backtest/bars.csv.gz and a fake Alpaca.

    python -m pytest test_trader.py -q      (or: python test_trader.py)
"""
from __future__ import annotations

import numpy as np
import pandas as pd

import active_research as A
import portfolio_research as P
import strategy as ST
import trader as T

STOCKS, COINS = P.load()


# ---------------------------------------------------------------------------- live rules == backtest
def test_votes_and_pyramid_match_backtest():
    bt_votes = A.crypto_votes(COINS, btc_sma=ST.BTC_SMA)
    live_votes, _ = ST.trend_votes(COINS)
    pd.testing.assert_frame_equal(bt_votes[ST.COINS], live_votes[ST.COINS], check_names=False)
    on = bt_votes > 0.5
    N = COINS.diff().abs().rolling(20, min_periods=20).mean()
    for t in ST.COINS:
        bt = A.ladder(COINS[t].values, on[t].values, N[t].values, "pyramid")
        live = ST.pyramid(COINS[t].values, on[t].fillna(False).values, ST.atr_close(COINS)[t].values) / 3
        assert np.allclose(bt, live), t


def test_500_day_window_gives_the_same_answer_as_full_history():
    """The live feed returns ~500 daily bars. Today's layers must match what 10 years of history says."""
    full = {}
    on = A.crypto_votes(COINS, btc_sma=ST.BTC_SMA) > 0.5
    N = ST.atr_close(COINS)
    for t in ST.COINS:
        full[t] = pd.Series(ST.pyramid(COINS[t].values, on[t].fillna(False).values, N[t].values), index=COINS.index)
    ends = COINS.index[-365:][::5]                      # every 5th day of the last year
    mismatches, checked = [], 0
    for end in ends:
        window = COINS.loc[:end].iloc[-500:]
        got = ST.crypto_targets(window)
        for t in ST.COINS:
            if not got[t]["enough_data"]:
                continue
            checked += 1
            if got[t]["layers"] != full[t].loc[end]:
                mismatches.append((end.date(), t, got[t]["layers"], int(full[t].loc[end])))
    assert checked > 300
    assert len(mismatches) / checked < 0.02, mismatches[:10]


# ---------------------------------------------------------------------------- planning
def tg(layers, on=True, close=100.0):
    return {"layers": layers, "on": on, "score": 0.75, "votes": {}, "close": close, "atr": 2.0,
            "enough_data": True, "bars": 500}


def targets(**layers):
    return {t: tg(layers.get(t.split("-")[0], 0), layers.get(t.split("-")[0], 0) > 0) for t in ST.COINS}


def amounts(orders, side):
    return {o["symbol"]: o["amount"] for o in orders if o.get("side") == side}


ON_TARGET = {"SPY": {"qty": 10, "market_value": 6400, "price": 640}, "GLD": {"qty": 4, "market_value": 1600, "price": 400}}


def test_fresh_account_builds_core_first_layers_and_parks_the_rest():
    orders = T.plan(10_000, {}, targets(BTC=1, ETH=3), True, set(), 0.0, "SGOV")
    buys = amounts(orders, "buy")
    layer = 10_000 * 0.04 / 3
    # left over: 20% crypto money - 4 layers held - 4 coins that can still add a layer - 0.5% buffer
    assert buys == {"BTC/USD": round(layer, 2), "ETH/USD": 400.0, "SPY": 6400.0, "GLD": 1600.0,
                    "SGOV": round(2000 - 4 * layer - 4 * layer - 50, 2)}
    assert [o["symbol"] for o in orders][-1] == "SGOV" and not amounts(orders, "sell")


def test_switching_from_the_old_portfolio():
    """What the paper account looks like today: 80% SPY, the rest in cash, every coin's trend off."""
    pos = {"SPY": {"qty": 10, "market_value": 7950, "price": 795}}
    orders = T.plan(9_800, pos, targets(), True, set(), 0.0, "SGOV")
    (s,) = [o for o in orders if o["side"] == "sell"]
    assert s["symbol"] == "SPY" and s["kind"] == "qty" and abs(s["amount"] * 795 - (7950 - 0.64 * 9_800)) < 0.01
    b = amounts(orders, "buy")
    assert set(b) == {"GLD", "SGOV"} and b["GLD"] == round(0.16 * 9_800, 2)
    assert abs(b["SGOV"] - 9_800 * (0.20 - 0.20 / 3 - 0.005)) < 0.02


def test_on_target_does_nothing():
    layer = 10_000 * 0.04 / 3
    pos = {**ON_TARGET, "BTCUSD": {"qty": 0.002, "market_value": 270, "price": 135000},
           "SGOV": {"qty": 10, "market_value": 2000 - 270 - 5 * layer - 50, "price": 100}}
    assert T.plan(10_000, pos, targets(BTC=2), True, set(), 0.0, "SGOV") == []


def test_trend_turning_on_sells_t_bills_to_refill_the_reserve():
    pos = {**ON_TARGET, "SGOV": {"qty": 12.8, "market_value": 1283, "price": 100}}
    orders = T.plan(10_000, pos, targets(BTC=3, ETH=3, SOL=3), True, set(), 0.0, "SGOV")
    assert set(amounts(orders, "sell")) == {"SGOV"} and set(amounts(orders, "buy")) == {"BTC/USD", "ETH/USD", "SOL/USD"}


def test_trend_off_sells_everything_and_loss_guard_blocks_buys_only():
    pos = {"SOLUSD": {"qty": 2, "market_value": 400, "price": 200}}
    orders = T.plan(10_000, pos, targets(ETH=1), True, set(), -4.0)
    assert {"symbol": "SOL/USD", "side": "sell", "kind": "close"}.items() <= orders[0].items()
    assert not [o for o in orders if o.get("side") == "buy"]
    assert any(o.get("note", {}).get("symbol") == "ETH/USD" for o in orders)


def test_layer_removed_sells_part():
    pos = {"BTCUSD": {"qty": 0.003, "market_value": 400, "price": 400 / 0.003}}
    orders = T.plan(10_000, pos, targets(BTC=1), False, set(), 0.0)
    (o,) = orders
    assert o["side"] == "sell" and o["kind"] == "qty"
    assert abs(o["amount"] * pos["BTCUSD"]["price"] - (400 - 400 / 3)) < 0.01


def test_market_closed_funds_untouched_and_open_orders_skipped():
    orders = T.plan(10_000, {}, targets(BTC=3), False, {"BTC/USD"}, 0.0)
    assert [o["note"]["symbol"] for o in orders] == ["BTC/USD"]


def test_small_drift_ignored():
    pos = {**ON_TARGET, "SPY": {"qty": 10, "market_value": 6000, "price": 600}}      # 4% under target: inside the band
    assert T.plan(10_000, pos, targets(), True, set(), 0.0) == []


def test_missing_coin_data_and_your_own_stocks_are_left_alone():
    own = {**ON_TARGET, "NVDA": {"qty": 5, "market_value": 500, "price": 100}, "BTCUSD": {"qty": 1, "market_value": 400, "price": 400}}
    orders = T.plan(10_000, own, {}, True, set(), 0.0, "SGOV")                       # no crypto data at all
    assert set(amounts(orders, "buy")) == {"SGOV"} and not amounts(orders, "sell")
    assert abs(amounts(orders, "buy")["SGOV"] - (2000 - 400 - 500 - 2000 / 3 - 50)) < 0.02


def test_a_missing_candle_is_not_a_sell_signal(monkeypatch):
    now = pd.Timestamp("2026-10-13T06:00", tz="UTC")
    def fetch(gap_ends):
        def f(t, tf, cfg):
            d = fake_fetch(t, tf, cfg)
            return d if t != "BTC-USD" else d.drop(d.index[(d.index > pd.Timestamp(gap_ends, tz="UTC"))]) if gap_ends else d.drop(d.index[-40])
        return f
    base, _ = (monkeypatch.setattr(T, "fetch_ohlcv", fake_fetch), T.completed_closes(ST.COINS, {}, now))[1]
    want = ST.crypto_targets(base)["BTC-USD"]["layers"]
    assert want > 0
    for gap in (None, "2026-10-11"):                                 # a hole in the middle, and a late last candle
        monkeypatch.setattr(T, "fetch_ohlcv", fetch(gap))
        closes, errors = T.completed_closes(ST.COINS, {}, now)
        assert ST.crypto_targets(closes)["BTC-USD"]["layers"] == want and not errors
    monkeypatch.setattr(T, "fetch_ohlcv", fetch("2026-10-01"))       # feed dead for days: no Bitcoin, so no trades
    closes, errors = T.completed_closes(ST.COINS, {}, now)
    assert "BTC-USD" not in closes and errors


def test_fund_window():
    ck = lambda now, close, is_open=True: {"timestamp": f"2026-12-23T{now}:00-05:00", "is_open": is_open, "next_close": f"2026-12-23T{close}:00-05:00"}
    assert T.fund_window(ck("14:42", "16:00"))            # the hours GitHub really runs at
    assert not T.fund_window(ck("09:32", "16:00")) and not T.fund_window(ck("15:55", "16:00"))
    assert not T.fund_window(ck("12:55", "13:00"))        # half day
    assert not T.fund_window(ck("20:00", "16:00", False))


def test_untouched_stop_button_is_honoured(monkeypatch):
    tap = lambda i, chat="7", data="trade": {"update_id": i, "callback_query": {"data": data, "message": {"chat": {"id": int(chat)}}}}
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "x"); monkeypatch.setenv("TELEGRAM_CHAT_ID", "7")
    def reply(ups):
        monkeypatch.setattr(T.requests, "get", lambda *a, **k: type("R", (), {"json": lambda self: {"result": ups}})())
        return T.stop_tapped({"tg_offset": 10})
    assert reply([tap(11)]) and not reply([tap(11), tap(12)])       # on -> off, and off -> on again
    assert not reply([tap(9)]) and not reply([tap(11, chat="8")]) and not reply([tap(11, data="pause")])


# ---------------------------------------------------------------------------- end to end with a fake broker
class FakeAlpaca:
    live = False

    def __init__(self, cash=10_000.0, prices=None, is_open=True):
        self.cash, self.prices, self.is_open = cash, prices, is_open
        self.pos: dict[str, float] = {}
        self.orders: list[dict] = []
        self.ids: set[str] = set()

    def value(self):
        return self.cash + sum(q * self.prices[s] for s, q in self.pos.items())

    def get(self, path, **kw):
        if path == "/v2/clock":
            ts = "2026-10-13T14:40:00-04:00" if self.is_open else "2026-10-13T20:35:00-04:00"
            return {"timestamp": ts, "is_open": self.is_open, "next_open": "2026-10-14T09:30:00-04:00",
                    "next_close": "2026-10-13T16:00:00-04:00"}
        if path.startswith("/v2/assets/"):
            return {"tradable": True, "fractionable": path.endswith("/SGOV")}
        if path == "/v2/account":
            v = self.value()
            return {"equity": str(v), "last_equity": str(v), "cash": str(self.cash),
                    "non_marginable_buying_power": str(self.cash)}
        if path == "/v2/positions":
            return [{"symbol": s, "qty": str(q), "market_value": str(q * self.prices[s]),
                     "current_price": str(self.prices[s]), "asset_class": "crypto" if s.endswith("USD") else "us_equity"}
                    for s, q in self.pos.items() if q > 0]
        if path == "/v2/orders":
            return [{"client_order_id": i, "symbol": "x"} for i in self.ids] if kw["params"]["status"] == "all" else []
        raise AssertionError(path)

    def req(self, method, path, json=None, **kw):
        if method == "DELETE":
            s = path.rsplit("/", 1)[1]
            self.cash += self.pos.pop(s) * self.prices[s]
            return {}
        assert json["client_order_id"] not in self.ids, "duplicate order id"
        self.ids.add(json["client_order_id"])
        s = json["symbol"].replace("/", "")
        if json["side"] == "buy":
            amt = float(json["notional"])
            assert amt <= self.cash + 1e-6, "spent money it didn't have"
            self.pos[s] = self.pos.get(s, 0) + amt / self.prices[s]
            self.cash -= amt
        else:
            q = float(json["qty"])
            self.pos[s] -= q
            self.cash += q * self.prices[s]
        self.orders.append(json)
        return {}


def fake_fetch(ticker, tf, cfg):
    c = COINS[ticker].dropna() if ticker in COINS else STOCKS[ticker].dropna()
    c = c.loc[:"2026-10-12"].iloc[-500:]
    df = pd.DataFrame({"open": c, "high": c, "low": c, "close": c, "volume": 1.0})
    df.index = df.index.tz_localize("UTC")
    return df


def test_two_runs_in_a_row_do_not_double_buy(monkeypatch):
    monkeypatch.setattr(T, "fetch_ohlcv", fake_fetch)
    monkeypatch.setattr(T, "telegram", lambda text: None)
    prices = {"SPY": float(STOCKS["SPY"].dropna().iat[-1]), "GLD": 370.0, "SGOV": 100.5,
              **{T.position_key(T.alpaca_symbol(t)): float(COINS[t].dropna().iat[-1]) for t in ST.COINS}}
    api = FakeAlpaca(prices=prices)
    T.run(api, dry=False)
    first = list(api.orders)
    assert any(o["symbol"] == "SPY" for o in first)
    assert api.cash >= 0
    share = lambda s: api.pos[s] * prices[s] / api.value()
    assert abs(share("SPY") - 0.64) < 0.01 and abs(share("GLD") - 0.16) < 0.01
    reserve = ST.cash_reserve(api.value(), ST.crypto_targets(COINS.loc[:"2026-10-12"].iloc[-500:]))
    assert api.cash >= reserve > 0                                     # the crypto reserve is still there
    T.run(api, dry=False)                               # same day, same data: nothing more to do
    assert api.orders == first


def test_moving_the_live_account_to_the_new_mix(monkeypatch):
    """Start from today's real shape (80% SPY, 20% cash), run repeatedly: ends on target, never overspends."""
    monkeypatch.setattr(T, "fetch_ohlcv", fake_fetch)
    monkeypatch.setattr(T, "telegram", lambda text: None)
    prices = {"SPY": 740.0, "GLD": 332.0, "SGOV": 100.5,
              **{T.position_key(T.alpaca_symbol(t)): float(COINS[t].dropna().iat[-1]) for t in ST.COINS}}
    api = FakeAlpaca(cash=2_000.0, prices=prices)
    api.pos = {"SPY": 8_000 / 740.0}
    for _ in range(4):
        T.run(api, dry=False)
    share = lambda s: api.pos.get(s, 0) * prices[s] / api.value()
    assert abs(share("SPY") - 0.64) < 0.01 and abs(share("GLD") - 0.16) < 0.01 and share("SGOV") > 0.01
    assert len({o["client_order_id"] for o in api.orders}) == len(api.orders) and api.cash > 0


def test_dry_run_places_nothing(monkeypatch):
    monkeypatch.setattr(T, "fetch_ohlcv", fake_fetch)
    sent = []
    monkeypatch.setattr(T, "telegram", sent.append)
    prices = {"SPY": 600.0, **{T.position_key(T.alpaca_symbol(t)): 1.0 for t in ST.COINS}}
    api = FakeAlpaca(prices=prices, is_open=False)
    T.run(api, dry=True)
    assert api.orders == [] and api.pos == {}
    assert "Dry run" in sent[0] and "only trade while the US market is open" in sent[0]


def test_weekly_report(monkeypatch, capsys):
    monkeypatch.setattr(T, "fetch_ohlcv", fake_fetch)
    sent = []
    monkeypatch.setattr(T, "telegram", lambda text, private=False: sent.append((text, private)))
    api = FakeAlpaca(cash=2_000.0, prices={"SPY": 740.0})
    api.pos = {"SPY": 10.0}
    days = pd.date_range(end=pd.Timestamp.now(tz="America/New_York").normalize(), periods=120)
    get = api.get
    api.get = lambda path, **kw: ({"timestamp": [int(d.timestamp()) for d in days], "equity": list(np.linspace(9_000, 9_400, 119)) + [None]}
                                  if path.endswith("/history") else get(path, **kw))
    T.report(api)
    (text, private), = sent
    assert private and "Past month: bot +" in text and "SPY: $7,400.00 (79%)" in text and "Below its peak by 0.0%" in text


def test_public_logs_hide_account_numbers():
    msg = ("🟢 Buy SPY $8,000.00 (core)\n🔴 Sell BTC/USD 0.00123 units (trend on, 1/3 layers)\n"
           "🔴 Sell ETH/USD 1.2e-05 units (x)\nAccount $10,234.56 (-1.4% today)")
    out = T.redact(msg)
    assert "8,000" not in out and "10,234" not in out and "0.00123" not in out and "1.2e-05" not in out
    assert "54321" not in T.redact('403 {"buying_power":"54321.10","message":"insufficient"}')
    assert "1.4%" not in out and "SPY" in out and "1/3 layers" in out


if __name__ == "__main__":
    import sys

    import pytest
    sys.exit(pytest.main([__file__, "-q"]))
