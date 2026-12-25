# -*- coding: utf-8 -*-
"""回测引擎（A 股日线、T+1、整手、真实费用、涨跌停与停牌约束）。

执行假设（无未来函数）：
1. 第 i-1 日收盘后由策略生成目标仓位；
2. 第 i 日开盘按开盘价成交，买卖分别叠加滑点；
3. 开盘一字涨停无法买入、一字跌停无法卖出（按板块涨跌幅限制判断）；
4. 停牌（成交量为 0）当日不可交易；
5. 止损/止盈/移动止损在盘中按触发价成交，跳空则按开盘价成交；
6. 仓位序列允许 NaN：NaN 表示"本日无新指令、维持现状"，用于"买入脉冲 + 规则离场"
   这类事件驱动策略（如跌 3% 买、涨 3% 卖）。0/1 序列的旧策略行为完全不变；
7. 同一根 K 线内先离场后不再反手买入（避免止盈卖出后当根立刻买回的虚假换手）。
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd

from .datasource import limit_pct


@dataclass
class Costs:
    commission: float = 0.00025   # 佣金率（双边）
    min_commission: float = 5.0   # 最低佣金
    stamp: float = 0.0005         # 印花税（卖出）
    transfer: float = 0.00001     # 过户费（双边）
    slippage: float = 0.001       # 单边滑点
    lot: int = 100                # 整手股数


@dataclass
class Risk:
    stop_loss: float = 0.0        # 固定止损，如 0.08
    take_profit: float = 0.0      # 固定止盈，如 0.20
    trail: float = 0.0            # 移动止损（从持仓最高价回撤），如 0.10
    max_hold: int = 0             # 最长持有交易日（0=不限）
    limit_price: float = 0.0      # 限价买单：>0 时按该价成交（必须当日最低价触达），0=市价
    position_pct: float = 1.0     # 单次投入资金比例
    respect_limit: bool = True    # 是否考虑涨跌停无法成交
    start_date: str = ""
    end_date: str = ""


@dataclass
class Result:
    equity: pd.DataFrame = field(default_factory=pd.DataFrame)
    trades: list = field(default_factory=list)
    metrics: dict = field(default_factory=dict)
    open_position: dict | None = None


def _buy_fee(amount: float, c: Costs) -> float:
    return max(amount * c.commission, c.min_commission) + amount * c.transfer


def _sell_fee(amount: float, c: Costs) -> float:
    return (max(amount * c.commission, c.min_commission)
            + amount * c.transfer + amount * c.stamp)


def run_backtest(df: pd.DataFrame, pos: pd.Series, cash: float = 200000.0,
                 costs: Costs | None = None, risk: Risk | None = None,
                 code: str = "", name: str = "", light: bool = False,
                 fixed_capital: bool = False) -> Result:
    """fixed_capital=True：固定资金买入（不复利）。

    每次开仓都用**同一笔本金** cash（上一笔赚到的钱不滚进下一笔，亏了也不用补），
    已平仓盈亏累计在 realized 里，权益 = realized + 当前账户现金 + 持仓市值。
    所以 equity 曲线仍然连续、累计收益仍相对初始资金，但单笔仓位大小不随净值变化。
    """
    costs = costs or Costs()
    risk = risk or Risk()

    d = df.reset_index(drop=True)
    # 保留 NaN：NaN = 无新指令（维持当前持仓），0/1 = 目标空仓/满仓
    p = pd.Series(pos).reset_index(drop=True).astype(float)
    if len(d) < 30:
        return Result(metrics={"error": "数据不足 30 个交易日"})

    dates = d["date"].to_numpy()
    o = d["open"].to_numpy(dtype=float)
    h = d["high"].to_numpy(dtype=float)
    l = d["low"].to_numpy(dtype=float)
    c = d["close"].to_numpy(dtype=float)
    v = d["volume"].to_numpy(dtype=float)

    lim = limit_pct(code, name)
    init_cash = float(cash)
    cash_now = float(cash)
    realized = 0.0            # 固定资金模式下的已平仓盈亏池
    shares = 0
    entry_price = 0.0
    entry_cost = 0.0          # 含买入费用的总成本
    entry_date = ""
    entry_idx = 0
    peak = 0.0
    trades: list[dict] = []
    equity = np.zeros(len(d))
    pos_val = np.zeros(len(d))
    blocked = 0

    for i in range(len(d)):
        if i > 0:
            prev_close = c[i - 1]
            tradable = v[i] > 0 and o[i] > 0
            exited_today = False
            # ---------- 1. 持仓中的风险管理（盘中） ----------
            if shares > 0 and tradable:
                trigger = None
                reason = ""
                if risk.stop_loss > 0 and l[i] <= entry_price * (1 - risk.stop_loss):
                    trigger = entry_price * (1 - risk.stop_loss)
                    reason = "止损"
                elif risk.trail > 0 and peak > 0 and l[i] <= peak * (1 - risk.trail):
                    trigger = peak * (1 - risk.trail)
                    reason = "移动止损"
                elif risk.take_profit > 0 and h[i] >= entry_price * (1 + risk.take_profit):
                    trigger = entry_price * (1 + risk.take_profit)
                    reason = "止盈"
                elif risk.max_hold > 0 and (i - entry_idx) >= risk.max_hold:
                    trigger = o[i]
                    reason = "持有到期"
                if trigger is not None:
                    px = min(o[i], trigger) if reason != "止盈" else max(o[i], trigger)
                    px = px * (1 - costs.slippage)
                    forced = o[i] <= prev_close * (1 - lim + 0.005) and reason != "止盈"
                    if forced:
                        blocked += 1  # 一字跌停，卖不掉
                    else:
                        amt = px * shares
                        fee = _sell_fee(amt, costs)
                        cash_now += amt - fee
                        trades.append({
                            "entry_date": entry_date, "entry_price": round(entry_price, 3),
                            "exit_date": str(dates[i]), "exit_price": round(px, 3),
                            "shares": int(shares),
                            "pnl": round(amt - fee - entry_cost, 2),
                            "ret": round((amt - fee) / entry_cost - 1, 4),
                            "hold_days": i - entry_idx,
                            "reason": reason,
                        })
                        shares = 0
                        peak = 0.0
                        if fixed_capital:          # 结算这一笔，账户回到固定本金
                            realized += cash_now - init_cash
                            cash_now = init_cash
                        exited_today = True

            # ---------- 2. 按信号执行（开盘） ----------
            desired = p.iloc[i - 1]
            # NaN = 无新指令：脉冲型策略靠"买入脉冲 + 引擎出场规则"运作
            has_order = pd.notna(desired)
            if tradable and has_order and shares == 0 and desired > 0 and not exited_today:
                limit_up = risk.respect_limit and o[i] >= prev_close * (1 + lim - 0.005)
                if not limit_up and cash_now > 1000:
                    px = o[i] * (1 + costs.slippage)
                    if risk.limit_price > 0:
                        # 常驻限价买单：这一根 K 线的区间扫到 X（最低价 <= X）就按 X 成交，
                        # 与当天收盘价无关，所以 X 落在当日最低/最高之间也能成交；
                        # 全天最低价 > X 则挂单继续等，不计滑点（成交价就是挂单价）
                        if l[i] > risk.limit_price + 1e-9:
                            px = 0.0
                        else:
                            px = float(risk.limit_price)
                    budget = cash_now * max(0.0, min(1.0, risk.position_pct))
                    qty = int(budget // (px * costs.lot)) * costs.lot if px > 0 else 0
                    while qty > 0:
                        amt = px * qty
                        fee = _buy_fee(amt, costs)
                        if amt + fee <= cash_now:
                            break
                        qty -= costs.lot
                    if qty > 0:
                        amt = px * qty
                        fee = _buy_fee(amt, costs)
                        cash_now -= amt + fee
                        shares = qty
                        entry_price = px
                        entry_cost = amt + fee
                        entry_date = str(dates[i])
                        entry_idx = i
                        peak = h[i]
            elif tradable and has_order and shares > 0 and desired <= 0:
                limit_down = risk.respect_limit and o[i] <= prev_close * (1 - lim + 0.005)
                if not limit_down:
                    px = o[i] * (1 - costs.slippage)
                    amt = px * shares
                    fee = _sell_fee(amt, costs)
                    cash_now += amt - fee
                    trades.append({
                        "entry_date": entry_date, "entry_price": round(entry_price, 3),
                        "exit_date": str(dates[i]), "exit_price": round(px, 3),
                        "shares": int(shares),
                        "pnl": round(amt - fee - entry_cost, 2),
                        "ret": round((amt - fee) / entry_cost - 1, 4),
                        "hold_days": i - entry_idx,
                        "reason": "信号",
                    })
                    shares = 0
                    peak = 0.0
                    if fixed_capital:              # 结算这一笔，账户回到固定本金
                        realized += cash_now - init_cash
                        cash_now = init_cash
                else:
                    blocked += 1

            if shares > 0:
                peak = max(peak, h[i])

        mv = shares * c[i]
        equity[i] = (realized + cash_now + mv) if fixed_capital else (cash_now + mv)
        pos_val[i] = 1.0 if shares > 0 else 0.0

    eq = pd.DataFrame({
        "date": dates,
        "equity": np.round(equity, 2),
        "close": c,
        "position": pos_val,
    })
    open_position = None
    if shares > 0:
        amt = c[-1] * shares
        open_position = {
            "entry_date": entry_date, "entry_price": round(entry_price, 3),
            "shares": int(shares), "market_value": round(amt, 2),
            "unrealized": round(amt - entry_cost, 2),
            "unrealized_ret": round(amt / entry_cost - 1, 4),
        }

    metrics = compute_metrics(eq, trades, init_cash, pos_val, str(dates[0]), str(dates[-1]))
    metrics["blocked_days"] = blocked
    metrics["open_position"] = open_position
    metrics["fixed_capital"] = bool(fixed_capital)
    metrics["realized_pnl"] = round(realized, 2) if fixed_capital else None
    if light:
        return Result(equity=pd.DataFrame(), trades=[], metrics=metrics,
                      open_position=open_position)
    return Result(equity=eq, trades=trades, metrics=metrics, open_position=open_position)


def compute_metrics(eq: pd.DataFrame, trades: list[dict], init_cash: float,
                    pos_val: np.ndarray, start: str, end: str,
                    rf: float = 0.02) -> dict:
    e = eq["equity"].to_numpy(dtype=float)
    ret = np.diff(e) / e[:-1]
    ret = np.nan_to_num(ret, nan=0.0, posinf=0.0, neginf=0.0)
    n = len(e)
    years = max(n / 252.0, 1e-9)
    total = e[-1] / init_cash - 1
    cagr = (e[-1] / init_cash) ** (1 / years) - 1 if e[-1] > 0 else -1.0
    vol = float(np.std(ret, ddof=1) * math.sqrt(252)) if n > 2 else 0.0
    sharpe = (float(np.mean(ret)) * 252 - rf) / vol if vol > 1e-9 else 0.0
    downside = ret[ret < 0]
    dvol = float(np.std(downside, ddof=1) * math.sqrt(252)) if len(downside) > 2 else 0.0
    sortino = (float(np.mean(ret)) * 252 - rf) / dvol if dvol > 1e-9 else 0.0

    peak = np.maximum.accumulate(e)
    dd = e / peak - 1
    max_dd = float(dd.min())
    i_dd = int(dd.argmin())
    i_peak = int(np.argmax(e[:i_dd + 1])) if i_dd > 0 else 0
    calmar = cagr / abs(max_dd) if abs(max_dd) > 1e-9 else 0.0
    win_days = float(np.mean(ret > 0)) if n > 1 else 0.0

    closed = [t for t in trades if t.get("pnl") is not None]
    wins = [t for t in closed if t["pnl"] > 0]
    losses = [t for t in closed if t["pnl"] <= 0]
    gross_win = sum(t["pnl"] for t in wins)
    gross_loss = -sum(t["pnl"] for t in losses)
    win_rate = len(wins) / len(closed) if closed else 0.0
    profit_factor = gross_win / gross_loss if gross_loss > 1e-9 else (gross_win and 99.0)
    avg_hold = float(np.mean([t["hold_days"] for t in closed])) if closed else 0.0
    avg_ret = float(np.mean([t["ret"] for t in closed])) if closed else 0.0
    best = max((t["ret"] for t in closed), default=0.0)
    worst = min((t["ret"] for t in closed), default=0.0)

    # 分年度收益
    yr = eq.copy()
    yr["y"] = pd.to_datetime(yr["date"]).dt.year
    yearly = {}
    for y, g in yr.groupby("y"):
        if len(g) < 2:
            continue
        yearly[str(y)] = round(float(g["equity"].iloc[-1] / g["equity"].iloc[0] - 1) * 100, 2)

    return {
        "start": start, "end": end, "bars": n,
        "init_cash": round(init_cash, 2),
        "final_equity": round(float(e[-1]), 2),
        "total_return": round(total * 100, 2),
        "cagr": round(cagr * 100, 2),
        "vol": round(vol * 100, 2),
        "sharpe": round(sharpe, 2),
        "sortino": round(sortino, 2),
        "max_dd": round(max_dd * 100, 2),
        "dd_start": str(eq["date"].iloc[i_peak]),
        "dd_end": str(eq["date"].iloc[i_dd]),
        "calmar": round(calmar, 2),
        "trades": len(closed),
        "win_rate": round(win_rate * 100, 2),
        "profit_factor": round(float(profit_factor), 2) if profit_factor != 0 else 0.0,
        "avg_hold": round(avg_hold, 1),
        "avg_trade_ret": round(avg_ret * 100, 2),
        "best_trade": round(best * 100, 2),
        "worst_trade": round(worst * 100, 2),
        "exposure": round(float(np.mean(pos_val)) * 100, 2),
        "win_days": round(win_days * 100, 2),
        "yearly": yearly,
    }


def with_benchmark(metrics: dict, eq: pd.DataFrame, bench: pd.DataFrame) -> dict:
    """把基准（沪深300）与策略对齐，补充 beta / alpha / 超额"""
    if bench is None or bench.empty or eq.empty:
        return metrics
    b = bench[["date", "close"]].copy()
    m = eq[["date", "equity"]].merge(b, on="date", how="inner")
    if len(m) < 30:
        return metrics
    sr = m["equity"].pct_change().fillna(0).to_numpy()
    br = m["close"].pct_change().fillna(0).to_numpy()
    var_b = np.var(br, ddof=1)
    beta = float(np.cov(sr, br, ddof=1)[0, 1] / var_b) if var_b > 1e-12 else 0.0
    alpha_d = float(np.mean(sr) - beta * np.mean(br))
    bench_ret = m["close"].iloc[-1] / m["close"].iloc[0] - 1
    strat_ret = m["equity"].iloc[-1] / m["equity"].iloc[0] - 1
    metrics.update({
        "bench_return": round(float(bench_ret) * 100, 2),
        "excess": round((float(strat_ret) - float(bench_ret)) * 100, 2),
        "beta": round(beta, 2),
        "alpha": round(alpha_d * 252 * 100, 2),
        "bench_curve": [round(float(x), 4) for x in (m["close"] / m["close"].iloc[0])],
    })
    return metrics


def equity_payload(res: Result, bench: pd.DataFrame | None = None) -> dict:
    eq = res.equity
    if eq.empty:
        return {"metrics": res.metrics, "equity": [], "drawdown": [],
                "bench": [], "trades": [], "open_position": res.open_position}
    peak = eq["equity"].cummax()
    dd = (eq["equity"] / peak - 1) * 100
    base = eq["equity"].iloc[0]
    payload = {
        "metrics": res.metrics,
        "dates": eq["date"].tolist(),
        "equity": [round(float(x), 2) for x in eq["equity"]],
        "nav": [round(float(x / base), 4) for x in eq["equity"]],
        "drawdown": [round(float(x), 2) for x in dd],
        "position": eq["position"].tolist(),
        "trades": res.trades,
        "open_position": res.open_position,
    }
    if bench is not None and not bench.empty:
        b = bench[["date", "close"]].copy()
        m = eq[["date"]].merge(b, on="date", how="left")
        m["close"] = m["close"].ffill().bfill()
        if m["close"].notna().any():
            payload["bench_nav"] = [round(float(x / m["close"].iloc[0]), 4) for x in m["close"]]
        m2 = eq[["date", "equity"]].merge(b, on="date", how="inner")
        if len(m2) > 30:
            sr = m2["equity"].pct_change().fillna(0).to_numpy()
            br = m2["close"].pct_change().fillna(0).to_numpy()
            vb = np.var(br, ddof=1)
            beta = float(np.cov(sr, br, ddof=1)[0, 1] / vb) if vb > 1e-12 else 0.0
            bench_ret = float(m2["close"].iloc[-1] / m2["close"].iloc[0] - 1)
            strat_ret = float(m2["equity"].iloc[-1] / m2["equity"].iloc[0] - 1)
            payload["metrics"].update({
                "bench_return": round(bench_ret * 100, 2),
                "excess": round((strat_ret - bench_ret) * 100, 2),
                "beta": round(beta, 2),
                "alpha": round(float(np.mean(sr) - beta * np.mean(br)) * 252 * 100, 2),
            })
    return payload
