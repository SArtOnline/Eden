# -*- coding: utf-8 -*-
"""技术指标：纯 pandas/numpy 实现，无 ta-lib 依赖。"""
from __future__ import annotations

import numpy as np
import pandas as pd


def ma(s: pd.Series, n: int) -> pd.Series:
    return s.rolling(n, min_periods=n).mean()


def ema(s: pd.Series, n: int) -> pd.Series:
    return s.ewm(span=n, adjust=False, min_periods=n).mean()


def macd(close: pd.Series, fast: int = 12, slow: int = 26, signal: int = 9):
    dif = ema(close, fast) - ema(close, slow)
    dea = dif.ewm(span=signal, adjust=False, min_periods=signal).mean()
    hist = (dif - dea) * 2
    return dif, dea, hist


def rsi(close: pd.Series, n: int = 14) -> pd.Series:
    delta = close.diff()
    up = delta.clip(lower=0)
    down = (-delta).clip(lower=0)
    # Wilder 平滑
    au = up.ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    ad = down.ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    rs = au / ad.replace(0, np.nan)
    out = 100 - 100 / (1 + rs)
    return out.fillna(50.0)


def boll(close: pd.Series, n: int = 20, k: float = 2.0):
    mid = ma(close, n)
    std = close.rolling(n, min_periods=n).std(ddof=0)
    return mid + k * std, mid, mid - k * std


def kdj(high: pd.Series, low: pd.Series, close: pd.Series, n: int = 9):
    ll = low.rolling(n, min_periods=n).min()
    hh = high.rolling(n, min_periods=n).max()
    rsv = (close - ll) / (hh - ll).replace(0, np.nan) * 100
    rsv = rsv.fillna(50.0)
    k = rsv.ewm(alpha=1 / 3, adjust=False).mean()
    d = k.ewm(alpha=1 / 3, adjust=False).mean()
    j = 3 * k - 2 * d
    return k, d, j


def atr(high: pd.Series, low: pd.Series, close: pd.Series, n: int = 14) -> pd.Series:
    pc = close.shift(1)
    tr = pd.concat([high - low, (high - pc).abs(), (low - pc).abs()], axis=1).max(axis=1)
    return tr.ewm(alpha=1 / n, adjust=False, min_periods=n).mean()


def donchian(high: pd.Series, low: pd.Series, n: int = 20):
    return high.rolling(n, min_periods=n).max(), low.rolling(n, min_periods=n).min()


def add_all(df: pd.DataFrame) -> pd.DataFrame:
    """给前端图表补齐常用指标列"""
    out = df.copy()
    c = out["close"]
    for n in (5, 10, 20, 60, 120):
        out[f"ma{n}"] = ma(c, n)
    up, mid, lo = boll(c, 20, 2.0)
    out["boll_up"], out["boll_mid"], out["boll_low"] = up, mid, lo
    dif, dea, hist = macd(c)
    out["dif"], out["dea"], out["macd"] = dif, dea, hist
    out["rsi6"] = rsi(c, 6)
    out["rsi14"] = rsi(c, 14)
    k, d, j = kdj(out["high"], out["low"], c)
    out["k"], out["d"], out["j"] = k, d, j
    out["atr"] = atr(out["high"], out["low"], c)
    return out


def resample(df: pd.DataFrame, period: str) -> pd.DataFrame:
    """日线聚合为周线/月线（date 为索引）"""
    if period == "daily":
        return df
    x = df.copy()
    x["dt"] = pd.to_datetime(x["date"])
    x = x.set_index("dt")
    rule = "W-FRI" if period == "weekly" else "ME"
    agg = {"open": "first", "high": "max", "low": "min", "close": "last",
           "volume": "sum", "amount": "sum"}
    out = x.resample(rule).agg(agg).dropna(subset=["close"]).reset_index()
    out["date"] = out["dt"].dt.strftime("%Y-%m-%d")
    return out.drop(columns=["dt"])
