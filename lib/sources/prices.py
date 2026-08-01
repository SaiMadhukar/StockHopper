"""lib/sources/prices.py - OHLCV, 5y history, seasonality inputs, relative strength."""
from __future__ import annotations
from datetime import datetime, timedelta
import pandas as pd, yfinance as yf

source_kind = "price"; reliability = 0.98

def history(ticker: str, years: int = 5) -> pd.DataFrame:
    df = yf.Ticker(ticker).history(period=f"{years}y", auto_adjust=True)
    if df.empty:
        raise RuntimeError(f"no price history for {ticker}")
    return df

def monthly_returns(df: pd.DataFrame) -> dict[int, list[float]]:
    m = df["Close"].resample("ME").last().pct_change().dropna()
    out: dict[int, list[float]] = {}
    for ts, r in m.items():
        out.setdefault(ts.month, []).append(float(r))
    return out

def bands(df: pd.DataFrame) -> dict:
    c = df["Close"]; last = float(c.iloc[-1]); w52 = c.tail(252)
    return {"last": last,
            "high_52w": float(w52.max()), "low_52w": float(w52.min()),
            "high_5y": float(c.max()), "low_5y": float(c.min()),
            "pct_from_high": round(last / float(w52.max()) - 1, 4),
            "pct_from_low": round(last / float(w52.min()) - 1, 4)}

def relative_strength(ticker: str, benchmark: str, months: tuple = (1, 3, 6)) -> dict:
    out = {}
    for m in months:
        d = f"{m*21}d"
        t = yf.Ticker(ticker).history(period=d, auto_adjust=True)["Close"]
        b = yf.Ticker(benchmark).history(period=d, auto_adjust=True)["Close"]
        if len(t) < 2 or len(b) < 2:
            out[f"rs_{m}m"] = None; continue
        out[f"rs_{m}m"] = round(float(t.iloc[-1]/t.iloc[0] - b.iloc[-1]/b.iloc[0]), 4)
    return out

def price_on(ticker: str, when) -> float:
    """Point-in-time close. Used for resolution. Never 'the current price'."""
    d = yf.Ticker(ticker).history(start=str(when), end=str(when + timedelta(days=5)),
                                  auto_adjust=True)
    if d.empty:
        raise RuntimeError(f"no close for {ticker} near {when}")
    return float(d["Close"].iloc[0])

def excursions(ticker: str, start, end, ref: float) -> tuple[float, float]:
    """MFE / MAE. Tells you if a correct call was survivable at your size."""
    d = yf.Ticker(ticker).history(start=str(start), end=str(end), auto_adjust=True)
    return (round(float(d["High"].max())/ref - 1, 4),
            round(float(d["Low"].min())/ref - 1, 4))
