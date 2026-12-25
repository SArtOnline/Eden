# -*- coding: utf-8 -*-
"""策略库。

约定：每个策略返回与 df 等长的目标仓位序列 pos ∈ [0, 1]，
含义是"用当日收盘数据判断，下一交易日应持有的仓位比例"。
回测引擎会自行滞后一根 K 线，策略内部不得使用未来数据。
"""
from __future__ import annotations

from typing import Any, Callable

import numpy as np
import pandas as pd

from . import indicators as ind
from . import holiday_trade as ht


def _state_machine(entry: pd.Series, exit_: pd.Series) -> pd.Series:
    """入场条件成立则持仓，离场条件成立则空仓（互斥，先判离场）"""
    pos = np.zeros(len(entry), dtype=float)
    holding = 0.0
    e = entry.to_numpy()
    x = exit_.to_numpy()
    for i in range(len(e)):
        if holding > 0:
            if bool(x[i]):
                holding = 0.0
        else:
            if bool(e[i]):
                holding = 1.0
        pos[i] = holding
    return pd.Series(pos, index=entry.index)


# ------------------------------------------------------------------ 策略实现
def s_ma_cross(df: pd.DataFrame, p: dict) -> pd.Series:
    fast, slow = int(p["fast"]), int(p["slow"])
    if fast >= slow:
        raise ValueError("快线周期必须小于慢线周期")
    f = ind.ma(df["close"], fast)
    s = ind.ma(df["close"], slow)
    pos = (f > s).astype(float)
    pos[f.isna() | s.isna()] = 0.0
    return pos


def s_macd(df: pd.DataFrame, p: dict) -> pd.Series:
    dif, dea, _ = ind.macd(df["close"], int(p["fast"]), int(p["slow"]), int(p["signal"]))
    pos = (dif > dea).astype(float)
    pos[dif.isna() | dea.isna()] = 0.0
    return pos


def s_rsi_reversion(df: pd.DataFrame, p: dict) -> pd.Series:
    r = ind.rsi(df["close"], int(p["n"]))
    entry = r < float(p["low"])
    exit_ = r > float(p["high"])
    return _state_machine(entry.fillna(False), exit_.fillna(False))


def s_boll(df: pd.DataFrame, p: dict) -> pd.Series:
    up, mid, _lo = ind.boll(df["close"], int(p["n"]), float(p["k"]))
    entry = df["close"] > up
    exit_ = df["close"] < mid
    return _state_machine(entry.fillna(False), exit_.fillna(False))


def s_donchian(df: pd.DataFrame, p: dict) -> pd.Series:
    n_in, n_out = int(p["entry"]), int(p["exit"])
    hh = df["high"].rolling(n_in, min_periods=n_in).max().shift(1)
    ll = df["low"].rolling(n_out, min_periods=n_out).min().shift(1)
    entry = df["close"] > hh
    exit_ = df["close"] < ll
    return _state_machine(entry.fillna(False), exit_.fillna(False))


def s_momentum(df: pd.DataFrame, p: dict) -> pd.Series:
    look, ma_n, th = int(p["look"]), int(p["ma"]), float(p["threshold"])
    ret = df["close"].pct_change(look)
    m = ind.ma(df["close"], ma_n)
    pos = ((ret > th) & (df["close"] > m)).astype(float)
    pos[ret.isna() | m.isna()] = 0.0
    return pos


def s_kdj(df: pd.DataFrame, p: dict) -> pd.Series:
    k, d, _ = ind.kdj(df["high"], df["low"], df["close"], int(p["n"]))
    cross_up = (k > d) & (k.shift(1) <= d.shift(1))
    entry = cross_up & (k < float(p["low"]))
    exit_ = (k < d) & (k > float(p["high"]))
    return _state_machine(entry.fillna(False), exit_.fillna(False))


def s_ma_atr(df: pd.DataFrame, p: dict) -> pd.Series:
    """趋势过滤 + ATR 吊灯止损（引擎侧的移动止损参数单独控制，这里只做趋势）"""
    fast, slow = int(p["fast"]), int(p["slow"])
    f = ind.ma(df["close"], fast)
    s = ind.ma(df["close"], slow)
    pos = ((f > s) & (df["close"] > f)).astype(float)
    pos[f.isna() | s.isna()] = 0.0
    return pos


def s_vol_break(df: pd.DataFrame, p: dict) -> pd.Series:
    n, vol_ratio, exit_ma = int(p["n"]), float(p["vol_ratio"]), int(p["exit_ma"])
    hh = df["high"].rolling(n, min_periods=n).max().shift(1)
    vol_ma = df["volume"].rolling(n, min_periods=n).mean()
    entry = (df["close"] > hh) & (df["volume"] > vol_ma * vol_ratio)
    exit_ = df["close"] < ind.ma(df["close"], exit_ma)
    return _state_machine(entry.fillna(False), exit_.fillna(False))


def s_buy_hold(df: pd.DataFrame, p: dict) -> pd.Series:
    return pd.Series(1.0, index=df.index)


# --------------------------------------------------- 事件驱动（脉冲）策略
# 这类策略只输出"买入脉冲"（1 = 触发买入，NaN = 无指令），
# 卖出交给引擎的止盈/止损/持有到期规则（按真实含费成本计算）。
def _pulse(hit: np.ndarray, cooldown: int) -> np.ndarray:
    """把逐日条件转成带最小间隔的买入脉冲，未触发日为 NaN。"""
    n = len(hit)
    out = np.full(n, np.nan)
    last = -10 ** 9
    for i in range(n):
        if bool(hit[i]) and (i - last) >= cooldown:
            out[i] = 1.0
            last = i
    return out


def s_limit_buy(df: pd.DataFrame, p: dict) -> pd.Series:
    """限价买入：在 X 挂常驻买单，价格盘中扫到 X 就按 X 成交。

    只要前一日收盘还在 X 上方，挂单就有效（= 买单已经挂在市场里）；
    引擎在触到的那一根 K 线上按 X 成交，不看收盘价，所以 X 落在当天
    [最低, 最高] 中间也能成交。价格持续在 X 下方时挂单不激活，
    避免"市价 34 却按 40 买"的溢价成交。
    """
    close = df["close"].to_numpy(dtype=float)
    x = float(p.get("buy_price", 0) or 0)
    if x <= 0:
        x = float(close[0])
    hit = close > x + 1e-9
    return pd.Series(_pulse(hit, max(1, int(p.get("cooldown", 1) or 1))), index=df.index)


def s_dip_buy(df: pd.DataFrame, p: dict) -> pd.Series:
    """跌幅买入：收盘价较参照价回落 drop% 时买入。

    参照价 = 近 ref_days 日最高收盘价（ref_days=1 时即昨收），
    只用 i-1 及之前的数据，不含未来函数。
    """
    close = df["close"].astype(float)
    drop = float(p.get("drop_pct", 3) or 3) / 100.0
    ref_days = max(1, int(p.get("ref_days", 20) or 20))
    if ref_days <= 1:
        ref = close.shift(1)
    else:
        ref = close.rolling(ref_days, min_periods=ref_days).max().shift(1)
    hit = (close <= ref * (1 - drop)).fillna(False).to_numpy()
    return pd.Series(_pulse(hit, max(1, int(p.get("cooldown", 1) or 1))), index=df.index)


def s_holiday_trade(df: pd.DataFrame, p: dict, cal: list[str] | None = None) -> pd.Series:
    """节假日窗口：节前 x 个交易日开盘买入，节后 y 个交易日开盘卖出。

    cal 是指数交易日历（A 股休市缺口只认它）；没传就退回该股自己的日期序列，
    停牌股会把停牌日误当缺口——所以回测接口一律传指数日历，这里只是兜底。
    """
    dates = [str(x) for x in (cal if cal else df["date"].tolist())]
    wins = ht.build_windows(dates, p.get("before", 2), p.get("after", 2), p.get("scope", "all"))
    return ht.position_series(df, wins)


def s_pyramid(df: pd.DataFrame, p: dict) -> pd.Series:
    """占位：分批加仓 / 减仓不是「目标仓位序列」能表达的策略，
    由 ashare.scalein 专用引擎执行（backtest / optimize / scan 都走 run_strategy 分发）。
    """
    raise ValueError("分批加仓策略需要 scalein 引擎，请走 /api/backtest")



# ------------------------------------------------------------------ 注册表
STRATEGIES: dict[str, dict[str, Any]] = {
    "ma_cross": {
        "name": "双均线趋势",
        "desc": "快线上穿慢线持有，下穿离场。最经典的趋势跟踪基准。",
        "fn": s_ma_cross,
        "params": [
            {"key": "fast", "label": "快线", "type": "int", "default": 20, "min": 3, "max": 120, "step": 1},
            {"key": "slow", "label": "慢线", "type": "int", "default": 60, "min": 10, "max": 250, "step": 1},
        ],
    },
    "macd": {
        "name": "MACD 金叉",
        "desc": "DIF 在 DEA 上方持有，适合中期波段。",
        "fn": s_macd,
        "params": [
            {"key": "fast", "label": "快EMA", "type": "int", "default": 12, "min": 5, "max": 60, "step": 1},
            {"key": "slow", "label": "慢EMA", "type": "int", "default": 26, "min": 10, "max": 120, "step": 1},
            {"key": "signal", "label": "信号线", "type": "int", "default": 9, "min": 3, "max": 30, "step": 1},
        ],
    },
    "rsi_rev": {
        "name": "RSI 超卖反转",
        "desc": "RSI 跌破超卖线买入，回到超买线卖出，均值回归逻辑。",
        "fn": s_rsi_reversion,
        "params": [
            {"key": "n", "label": "RSI周期", "type": "int", "default": 14, "min": 3, "max": 40, "step": 1},
            {"key": "low", "label": "超卖线", "type": "float", "default": 30, "min": 5, "max": 45, "step": 1},
            {"key": "high", "label": "超买线", "type": "float", "default": 70, "min": 55, "max": 95, "step": 1},
        ],
    },
    "boll": {
        "name": "布林带突破",
        "desc": "收盘突破上轨入场，回落中轨离场，抓强势突破。",
        "fn": s_boll,
        "params": [
            {"key": "n", "label": "周期", "type": "int", "default": 20, "min": 5, "max": 120, "step": 1},
            {"key": "k", "label": "倍数", "type": "float", "default": 2.0, "min": 1.0, "max": 4.0, "step": 0.1},
        ],
    },
    "donchian": {
        "name": "唐奇安通道（海龟）",
        "desc": "突破 N 日最高价入场，跌破 M 日最低价离场。",
        "fn": s_donchian,
        "params": [
            {"key": "entry", "label": "入场周期", "type": "int", "default": 20, "min": 5, "max": 120, "step": 1},
            {"key": "exit", "label": "离场周期", "type": "int", "default": 10, "min": 3, "max": 60, "step": 1},
        ],
    },
    "momentum": {
        "name": "动量 + 均线",
        "desc": "N 日涨幅超过阈值且站上均线时持有。",
        "fn": s_momentum,
        "params": [
            {"key": "look", "label": "动量周期", "type": "int", "default": 60, "min": 5, "max": 250, "step": 1},
            {"key": "threshold", "label": "涨幅阈值", "type": "float", "default": 0.0, "min": -0.3, "max": 0.5, "step": 0.01},
            {"key": "ma", "label": "均线", "type": "int", "default": 20, "min": 5, "max": 120, "step": 1},
        ],
    },
    "kdj": {
        "name": "KDJ 低位金叉",
        "desc": "KDJ 在低位金叉买入，高位死叉离场。",
        "fn": s_kdj,
        "params": [
            {"key": "n", "label": "周期", "type": "int", "default": 9, "min": 3, "max": 30, "step": 1},
            {"key": "low", "label": "低位阈值", "type": "float", "default": 30, "min": 5, "max": 50, "step": 1},
            {"key": "high", "label": "高位阈值", "type": "float", "default": 70, "min": 50, "max": 95, "step": 1},
        ],
    },
    "ma_atr": {
        "name": "均线趋势 + 移动止损",
        "desc": "双均线多头排列且价在快线上方持有，配合引擎的 ATR/百分比移动止损。",
        "fn": s_ma_atr,
        "params": [
            {"key": "fast", "label": "快线", "type": "int", "default": 20, "min": 3, "max": 120, "step": 1},
            {"key": "slow", "label": "慢线", "type": "int", "default": 60, "min": 10, "max": 250, "step": 1},
        ],
    },
    "vol_break": {
        "name": "放量突破",
        "desc": "创 N 日新高且成交量放大到均量倍数以上入场，跌破短均线离场。",
        "fn": s_vol_break,
        "params": [
            {"key": "n", "label": "突破周期", "type": "int", "default": 20, "min": 5, "max": 120, "step": 1},
            {"key": "vol_ratio", "label": "放量倍数", "type": "float", "default": 1.5, "min": 1.0, "max": 4.0, "step": 0.1},
            {"key": "exit_ma", "label": "离场均线", "type": "int", "default": 10, "min": 3, "max": 60, "step": 1},
        ],
    },
    "buy_hold": {
        "name": "买入持有（基准）",
        "desc": "首日满仓买入并一直持有，用于对比策略是否创造超额。",
        "fn": s_buy_hold,
        "params": [],
    },
    "limit_buy": {
        "name": "限价买入（X 价买入）",
        "desc": "按你填的固定价 X 挂买单：只要价格还在 X 上方，挂单就一直有效，盘中扫到 X 的当天就以 X 成交（X 落在当天最低与最高之间也算，不看收盘价）。成交后按 X 算，涨 y% 止盈、亏 sl% 止损。价格一直压在 X 下方不会重复挂单。X 填 0 取区间首日收盘价。例：X=35、涨 5% 卖 → 买入价填 35、止盈填 5。",
        "fn": s_limit_buy,
        "mode": "pulse",
        "risk": {"limit_price": "buy_price", "take_profit": "tp_pct",
                 "stop_loss": "sl_pct", "max_hold": "max_hold"},
        "params": [
            {"key": "buy_price", "label": "买入价 X", "type": "float", "default": 0, "min": 0, "max": 20000, "step": 0.01},
            {"key": "tp_pct", "label": "止盈 (%)", "type": "float", "default": 5, "min": 0, "max": 200, "step": 0.5},
            {"key": "sl_pct", "label": "止损 (%, 0=关)", "type": "float", "default": 0, "min": 0, "max": 50, "step": 0.5},
            {"key": "max_hold", "label": "最长持有 (天, 0=不限)", "type": "int", "default": 0, "min": 0, "max": 250, "step": 1},
            {"key": "cooldown", "label": "两次买入间隔 (天)", "type": "int", "default": 1, "min": 1, "max": 60, "step": 1},
        ],
    },
    "dip_buy": {
        "name": "跌幅买入（跌 x% 买）",
        "desc": "收盘较参照高点回落 x% 时买入，次日开盘成交；赚 tp% 止盈。例：跌 3% 买、涨 3% 卖 → 跌幅 3、止盈 3、参照周期 1（昨收）。",
        "fn": s_dip_buy,
        "mode": "pulse",
        "risk": {"take_profit": "tp_pct", "stop_loss": "sl_pct", "max_hold": "max_hold"},
        "params": [
            {"key": "drop_pct", "label": "跌幅 (%)", "type": "float", "default": 3, "min": 0.5, "max": 50, "step": 0.5},
            {"key": "ref_days", "label": "参照周期 (1=昨收)", "type": "int", "default": 1, "min": 1, "max": 250, "step": 1},
            {"key": "tp_pct", "label": "止盈 (%)", "type": "float", "default": 3, "min": 0, "max": 200, "step": 0.5},
            {"key": "sl_pct", "label": "止损 (%, 0=关)", "type": "float", "default": 0, "min": 0, "max": 50, "step": 0.5},
            {"key": "max_hold", "label": "最长持有 (天, 0=不限)", "type": "int", "default": 0, "min": 0, "max": 250, "step": 1},
            {"key": "cooldown", "label": "两次买入间隔 (天)", "type": "int", "default": 1, "min": 1, "max": 60, "step": 1},
        ],
    },
    "holiday_trade": {
        "name": "节假日窗口（节前 x 天买 / 节后 y 天卖）",
        "desc": "每个节假日按固定窗口做一次：节前第 x 个交易日开盘买入，节后第 y 个交易日开盘卖出，"
                "x=0 即节前最后一个交易日、y=0 即节后第一个交易日。国内休市（元旦/春节/清明/劳动/端午/中秋/国庆）"
                "与外盘休市（美股/英股/德股/法股，含圣诞、感恩节、复活节等）都算，A 股在外盘假日照常开门，"
                "所以外盘事件就是「A 股在圣诞前买入、圣诞后卖出」。交易日历用沪深300，停牌股顺延并标注。"
                "回测页下方会给出每个节假日一笔的收益明细与胜率。",
        "fn": s_holiday_trade,
        "needs_calendar": True,
        "params": [
            {"key": "before", "label": "节前买入 (交易日)", "type": "int", "default": 2,
             "min": 0, "max": 30, "step": 1},
            {"key": "after", "label": "节后卖出 (交易日)", "type": "int", "default": 2,
             "min": 0, "max": 30, "step": 1},
            {"key": "scope", "label": "节假日范围", "type": "enum", "default": "all",
             "options": [{"value": "all", "label": "国内 + 外盘"},
                         {"value": "domestic", "label": "仅国内休市"},
                         {"value": "foreign", "label": "仅外盘（圣诞等）"}]},
        ],
    },
    "pyramid": {
        "name": "跌加仓 · 涨减仓（分批金字塔）",
        "desc": "每次「单日跌 x% 且近 z 天涨幅不超过 n%」→ 次日开盘加仓 m%（占初始本金）；"
                "涨幅达到 y%（参照可选持仓均价或昨收）→ 次日开盘卖掉当前持仓的 t%。"
                "可以多次加仓、分批减仓，整手、含佣金/印花税/滑点、T+1、一字涨跌停不成交、停牌不交易。"
                "加仓金额固定按初始本金算，所以赚到的钱不会放大下一次加仓；页面上方「止损/移动止损」在这里是全平，"
                "「止盈」不生效——分批策略的止盈就是涨 y% 减仓 t%。"
                "注意整手约束：m% 的钱买不到 1 手时这信号不成交（页面会显示跳过了几次），减仓不足 1 手按 1 手卖。",
        "fn": s_pyramid,
        "engine": "scalein",
        "params": [
            {"key": "drop_pct", "label": "跌 x% (单日)", "type": "float", "default": 3,
             "min": 0.5, "max": 30, "step": 0.5},
            {"key": "lookback", "label": "近 z 天", "type": "int", "default": 5, "min": 1, "max": 120, "step": 1},
            {"key": "max_gain", "label": "近 z 天涨幅 ≤ n%", "type": "float", "default": 5,
             "min": -50, "max": 100, "step": 0.5},
            {"key": "add_pct", "label": "加仓 m% (占初始本金)", "type": "float", "default": 20,
             "min": 1, "max": 100, "step": 1},
            {"key": "rise_pct", "label": "涨 y% 减仓", "type": "float", "default": 5,
             "min": 0.5, "max": 100, "step": 0.5},
            {"key": "cut_pct", "label": "减仓 t% (占当前持仓)", "type": "float", "default": 30,
             "min": 1, "max": 100, "step": 1},
            {"key": "rise_ref", "label": "涨幅参照", "type": "enum", "default": "cost",
             "options": [{"value": "cost", "label": "持仓均价（浮盈）"},
                         {"value": "prev", "label": "昨收（单日涨幅）"}]},
            {"key": "max_pos", "label": "总仓位上限 (占初始本金%)", "type": "float", "default": 100,
             "min": 10, "max": 100, "step": 5},
        ],
    },
}


def engine_of(strategy: str) -> str:
    """策略由哪个执行器跑：position（目标仓位序列）/ pulse（脉冲+风控）/ scalein（分批加减仓）。"""
    spec = STRATEGIES.get(strategy) or {}
    return spec.get("engine") or spec.get("mode") or "position"


def resolve_params(df: pd.DataFrame, strategy: str, params: dict | None = None) -> dict:
    """补齐必须看行情才能定下来的参数。

    目前只有限价买入的 buy_price：填 0 表示"取区间首日收盘价"，
    要在信号和风控两侧拿到同一个 X，所以统一在这里定死，避免只改一边。
    """
    p = dict(params or {})
    spec = STRATEGIES.get(strategy) or {}
    if not any(x["key"] == "buy_price" for x in spec.get("params", [])):
        return p
    if len(df) == 0:
        return p
    try:
        given = float(p.get("buy_price", 0) or 0)
    except (TypeError, ValueError):
        given = 0.0
    if given <= 0:
        p["buy_price"] = round(float(df["close"].iloc[0]), 4)
    return p


def risk_hints(strategy: str, params: dict | None = None) -> dict:
    """策略自带的出场规则（界面未显式填写时由引擎采用）。

    百分比参数统一转成小数（3 → 0.03），max_hold 保持整数天，
    limit_price 是价格本身，不做百分比换算。
    """
    spec = STRATEGIES.get(strategy)
    if not spec:
        return {}
    mapping = spec.get("risk") or {}
    if not mapping:
        return {}
    defaults = {p["key"]: p["default"] for p in spec["params"]}
    merged = {**defaults, **(params or {})}
    out: dict = {}
    for field, key in mapping.items():
        try:
            v = float(merged.get(key, 0) or 0)
        except (TypeError, ValueError):
            continue
        if v <= 0:
            continue
        if field == "max_hold":
            out[field] = int(v)
        elif field == "limit_price":
            out[field] = round(v, 4)
        else:
            out[field] = round(v / 100.0, 6)
    return out


def build_signals(df: pd.DataFrame, strategy: str, params: dict | None = None) -> pd.Series:
    if strategy not in STRATEGIES:
        raise ValueError(f"未知策略: {strategy}")
    spec = STRATEGIES[strategy]
    params = resolve_params(df, strategy, params)
    defaults = {p["key"]: p["default"] for p in spec["params"]}
    merged = {**defaults, **(params or {})}
    clean = {}
    for p in spec["params"]:
        v = merged.get(p["key"], p["default"])
        if p["type"] == "int":
            clean[p["key"]] = int(float(v))
        elif p["type"] == "enum":
            clean[p["key"]] = str(v)
        else:
            clean[p["key"]] = float(v)
    if spec.get("needs_calendar"):
        pos = spec["fn"](df, clean, (params or {}).get("_calendar"))
    else:
        pos = spec["fn"](df, clean)
    # 清理：NaN / 越界。脉冲型策略保留 NaN（= 无新指令），其余按空仓处理
    pos = pd.Series(pos, index=df.index).astype(float)
    if spec.get("mode") == "pulse":
        return pos.where(pos.isna(), pos.clip(0.0, 1.0))
    return pos.fillna(0.0).clip(0.0, 1.0)


def _risk_hint(spec: dict) -> str:
    """把策略自带的成交/出场规则拼成一句人话，展示在策略说明下方。"""
    mapping = spec.get("risk") or {}
    if not mapping:
        return ""
    defaults = {p["key"]: p["default"] for p in spec["params"]}
    label = {"take_profit": "止盈", "stop_loss": "止损", "max_hold": "最长持有"}
    parts = []
    for field, key in mapping.items():
        v = defaults.get(key, 0)
        if not v:
            continue
        if field == "limit_price":
            parts.append(f"按 {v:g} 挂单成交")
        elif field == "max_hold":
            parts.append(f"{label[field]} {int(v)} 天")
        else:
            parts.append(f"{label[field]} {v:g}%")
    if not parts:
        return ""
    return "成交与出场规则随参数自动生效：" + "、".join(parts) + "（下方『止盈/止损』填 0 即采用这里的值）"


def meta() -> list[dict]:
    return [{"id": k, "name": v["name"], "desc": v["desc"], "params": v["params"],
             "mode": v.get("mode", "position"), "risk_hint": _risk_hint(v)}
            for k, v in STRATEGIES.items()]
