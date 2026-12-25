"""Daily adjusted closes for the bot-upgrade test (ETFs, volatility, T-bill yield, Alpaca's coins).
Run by .github/workflows/upgrade_data.yml; the file is a build artifact, not committed."""
import time
import pandas as pd
import yfinance as yf

ETFS = ["SPY", "QQQ", "IWM", "EFA", "EEM", "TLT", "IEF", "AGG", "GLD", "DBC", "VNQ", "BIL", "SSO", "^VIX", "^VIX3M", "^IRX"]
COINS = {c: c + "-USD" for c in ["BTC", "ETH", "SOL", "LINK", "AVAX", "DOGE", "LTC", "BCH", "XRP", "DOT", "AAVE", "BAT", "CRV",
                                 "SHIB", "SUSHI", "XTZ", "YFI", "MKR"]}
COINS |= {"UNI": "UNI7083-USD", "GRT": "GRT6719-USD"}
out = {}
for name, t in [(e, e) for e in ETFS] + list(COINS.items()):
    for k in range(4):
        try:
            h = yf.Ticker(t).history(period="max", interval="1d", auto_adjust=True)
            if len(h):
                s = h["Close"]
                s.index = pd.DatetimeIndex(s.index).tz_localize(None).normalize()
                out[name] = s[~s.index.duplicated(keep="last")]
                break
        except Exception as e:
            print(t, e)
        time.sleep(4 * (k + 1))
    print(name, len(out.get(name, [])), out[name].index[0].date() if name in out else None, out[name].index[-1].date() if name in out else None)
pd.DataFrame(out).sort_index().loc["2000":].to_csv("upgrade_prices.csv.gz")
# saved to the scratch branch upgrade-data
