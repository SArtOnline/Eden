# -*- coding: utf-8 -*-
"""分批加仓 / 分批减仓（金字塔）回测引擎。

规则（全部只用「已收盘」的数据判断，下一根开盘成交，无未来函数）：

1. **加仓**：上一根收盘比前一根跌 ≥ x%，且近 z 天累计涨幅 ≤ n% → 次日开盘加仓，
   每次加仓金额 = m% × 初始资金（所以天然不复利，赚到的钱不会放大下一次加仓）；
2. **减仓**：涨幅达到 y% → 次日开盘卖掉当前持仓的 t%（按整手向下取整，不足 1 手不动）；
   涨幅参照可选「持仓均价（含费）」或「昨收（单日涨幅）」；
3. 同一根 K 线先减仓、当天不再加仓（不反手）；
4. 约束与主引擎一致：整手、佣金/印花税/过户费/滑点、T+1（当日买入当日不可卖）、
   一字涨停买不到、一字跌停卖不掉、停牌日不交易；
5. 页面上方的「止损 / 移动止损」对本策略是**全平**（把手上所有批次一次卖光），
   「止盈」不生效——分批策略的止盈就是第 2 条的「涨 y% 减仓 t%」。

持仓按批次（lot）用 FIFO 记账，每次减仓单独记一笔平仓记录，所以「交易次数」是
**平仓笔数**（含部分减仓），不是加仓次数。
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from .datasource import limit_pct
from .engine import Costs, Result, _buy_fee, _sell_fee, compute_metrics

DEFAULTS = {
    "drop_pct": 3.0,     # x：单日跌幅 %
    "lookback": 5,       # z：回看天数
    "max_gain": 5.0,     # n：近 z 天涨幅上限 %
    "add_pct": 20.0,     # m：每次加仓占初始本金 %
    "rise_pct": 5.0,     # y：减仓触发的涨幅 %
    "cut_pct": 30.0,     # t：每次减仓占当前持仓 %
    "rise_ref": "cost",  # 涨幅参照：cost=持仓均价 / prev=昨收
    "max_pos": 100.0,    # 总仓位上限（占初始本金 %）
}


def _num(p: dict, key: str, cast=float):
    try:
        return cast(p.get(key, DEFAULTS[key]))
    except (TypeError, ValueError):
        return cast(DEFAULTS[key])


@dataclass
class Plan:
    buy: np.ndarray            # 每个下标是否满足「跌 x% + 近 z 天不超 n%」
    drop: np.ndarray           # 当日跌幅（小数，负数为跌）
    gain: np.ndarray           # 近 z 天涨幅（小数）
    x: float
    z: int
    nmax: float
    y: float
    ref: str


def build_plan(df: pd.DataFrame, p: dict) -> Plan:
    """把「加仓条件」预先算成布尔序列，方便自检和界面展示触发日。"""
    c = df["close"].astype(float).to_numpy()
    n = len(c)
    x = _num(p, "drop_pct") / 100.0
    z = max(1, _num(p, "lookback", int))
    nmax = _num(p, "max_gain") / 100.0
    buy = np.zeros(n, dtype=bool)
    drop = np.full(n, np.nan)
    gain = np.full(n, np.nan)
    for j in range(1, n):
        drop[j] = c[j] / c[j - 1] - 1
        if j >= z:
            gain[j] = c[j] / c[j - z] - 1
            buy[j] = (drop[j] <= -x + 1e-12) and (gain[j] <= nmax + 1e-12)
    return Plan(buy=buy, drop=drop, gain=gain, x=x, z=z, nmax=nmax,
                y=_num(p, "rise_pct") / 100.0,
                ref=str(p.get("rise_ref") or DEFAULTS["rise_ref"]))


@dataclass
class _Lot:
    shares: int
    price: float        # 成交价（含滑点）
    cost: float         # 含买入费用的总成本
    date: str
    idx: int


@dataclass
class ScaleResult(Result):
    events: list = field(default_factory=list)   # 每次加仓/减仓的动作流水
    skipped: list = field(default_factory=list)  # 加仓额度不足 1 手的信号（没成交）


def run(df: pd.DataFrame, p: dict, cash: float = 200000.0, costs: Costs | None = None,
        code: str = "", name: str = "", light: bool = False,
        stop_loss: float = 0.0, trail: float = 0.0, respect_limit: bool = True) -> ScaleResult:
    cst = costs or Costs()
    d = df.reset_index(drop=True)
    n = len(d)
    if n < 40:
        return ScaleResult(metrics={"error": "数据不足 40 个交易日"})

    plan = build_plan(d, p)
    dates = d["date"].to_numpy()
    o = d["open"].to_numpy(dtype=float)
    h = d["high"].to_numpy(dtype=float)
    l = d["low"].to_numpy(dtype=float)
    c = d["close"].to_numpy(dtype=float)
    v = d["volume"].to_numpy(dtype=float)
    lim = limit_pct(code, name)

    init_cash = float(cash)
    cash_now = float(cash)
    add_budget = _num(p, "add_pct") / 100.0 * init_cash
    cap_cost = _num(p, "max_pos") / 100.0 * init_cash
    tcut = _num(p, "cut_pct") / 100.0
    y = plan.y

    lots: list[_Lot] = []
    trades: list[dict] = []
    events: list[dict] = []
    equity = np.zeros(n)
    posfrac = np.zeros(n)
    blocked = 0
    adds = 0
    cuts = 0
    skips: list[dict] = []
    peak_px = 0.0

    def total_shares() -> int:
        return sum(x.shares for x in lots)

    def total_cost() -> float:
        return sum(x.cost for x in lots)

    def avg_cost() -> float:
        s = total_shares()
        return total_cost() / s if s else 0.0

    for i in range(n):
        if i > 0:
            prev_close = c[i - 1]
            tradable = v[i] > 0 and o[i] > 0
            shares = total_shares()
            sold_today = False

            # ---------- 1. 风控全平（盘中触发） ----------
            if shares > 0 and tradable and (stop_loss > 0 or trail > 0):
                avg = avg_cost()
                trigger = None
                reason = ""
                if stop_loss > 0 and avg > 0 and l[i] <= avg * (1 - stop_loss):
                    trigger = avg * (1 - stop_loss)
                    reason = "止损"
                elif trail > 0 and peak_px > 0 and l[i] <= peak_px * (1 - trail):
                    trigger = peak_px * (1 - trail)
                    reason = "移动止损"
                if trigger is not None:
                    px = min(o[i], trigger) * (1 - cst.slippage)
                    if respect_limit and o[i] <= prev_close * (1 - lim + 0.005):
                        blocked += 1
                    else:
                        shares_now = total_shares()
                        proceeds = px * shares_now
                        fee = _sell_fee(proceeds, cst)
                        cash_now += proceeds - fee
                        trades.append(_close_summary(lots, dates, i, px, fee, reason))
                        events.append({"date": str(dates[i]), "action": "sell", "reason": reason,
                                       "price": round(px, 3), "shares": int(shares_now),
                                       "amount": round(proceeds, 2), "pct": 100.0})
                        lots.clear()
                        peak_px = 0.0
                        sold_today = True
                        cuts += 1

            # ---------- 2. 减仓信号（涨 y%，按参照） ----------
            if not sold_today and tradable and total_shares() > 0:
                j = i - 1
                if plan.ref == "prev":
                    hit = c[j] / c[j - 1] - 1 >= y - 1e-12
                    why = f"单日涨 {round((c[j] / c[j - 1] - 1) * 100, 2)}% ≥ {round(y * 100, 2)}%"
                else:
                    avg = avg_cost()
                    hit = avg > 0 and c[j] >= avg * (1 + y) - 1e-9
                    why = (f"浮盈 {round((c[j] / avg - 1) * 100, 2)}% ≥ {round(y * 100, 2)}%"
                           if avg > 0 else "")
                if hit:
                    shares_now = total_shares()
                    qty = shares_now if tcut >= 0.999 else int(shares_now * tcut // cst.lot) * cst.lot
                    # t% 摊下来不足 1 手时按 1 手卖：否则仓位小了以后会永远卖不动，
                    # 变成"浮盈 300% 却再也减不了仓"的假信号（真实下单也是最少 1 手）
                    if qty <= 0 and shares_now > 0:
                        qty = min(cst.lot, shares_now)
                    if qty > 0:
                        if respect_limit and o[i] <= prev_close * (1 - lim + 0.005):
                            blocked += 1
                        else:
                            px = o[i] * (1 - cst.slippage)
                            proceeds = px * qty
                            fee = _sell_fee(proceeds, cst)
                            cash_now += proceeds - fee
                            reason = "清仓" if qty >= shares_now else "减仓"
                            trades.append(_close_summary(lots, dates, i, px, fee, reason, qty=qty))
                            events.append({"date": str(dates[i]), "action": "sell", "reason": why,
                                           "price": round(px, 3), "shares": int(qty),
                                           "amount": round(proceeds, 2),
                                           "pct": round(qty / shares_now * 100, 1)})
                            sold_today = True
                            cuts += 1

            # ---------- 3. 加仓信号（跌 x% + 近 z 天不超 n%） ----------
            if not sold_today and tradable and plan.buy[i - 1]:
                limit_up = respect_limit and o[i] >= prev_close * (1 + lim - 0.005)
                room = cap_cost - total_cost()
                budget = min(add_budget, room, max(0.0, cash_now - 1000.0))
                if not limit_up and budget > 0:
                    px = o[i] * (1 + cst.slippage)
                    qty = int(budget // (px * cst.lot)) * cst.lot
                    while qty > 0 and px * qty + _buy_fee(px * qty, cst) > cash_now:
                        qty -= cst.lot
                    if qty <= 0:
                        # 加仓额度买不到 1 手：不偷偷买多（那会背离 m%），只记下来给前端提示
                        skips.append({"date": str(dates[i]), "budget": round(budget, 2),
                                      "lot_cost": round(px * cst.lot, 2)})
                    if qty > 0:
                        amt = px * qty
                        fee = _buy_fee(amt, cst)
                        cash_now -= amt + fee
                        lots.append(_Lot(shares=qty, price=px, cost=amt + fee,
                                         date=str(dates[i]), idx=i))
                        if peak_px <= 0:
                            peak_px = h[i]
                        adds += 1
                        drop_txt = round(abs(plan.drop[i - 1]) * 100, 2)
                        gain_txt = round(plan.gain[i - 1] * 100, 2)
                        events.append({"date": str(dates[i]), "action": "buy",
                                       "reason": f"跌 {drop_txt}%（触发线 {round(plan.x * 100, 2)}%），"
                                                 f"近 {plan.z} 天 {gain_txt}%（上限 {round(plan.nmax * 100, 2)}%）",
                                       "price": round(px, 3), "shares": int(qty),
                                       "amount": round(amt + fee, 2),
                                       "pct": round(_num(p, "add_pct"), 1)})
                elif limit_up:
                    blocked += 1

            if total_shares() > 0:
                peak_px = max(peak_px, h[i])
            else:
                peak_px = 0.0

        mv = total_shares() * c[i]
        equity[i] = cash_now + mv
        posfrac[i] = (mv / equity[i]) if equity[i] > 0 else 0.0

    eq = pd.DataFrame({
        "date": dates,
        "equity": np.round(equity, 2),
        "close": c,
        "position": np.round(posfrac, 4),
    })
    shares = total_shares()
    open_position = None
    if shares > 0:
        amt = c[-1] * shares
        cost = total_cost()
        open_position = {
            "entry_date": lots[0].date, "entry_price": round(avg_cost(), 3),
            "shares": int(shares), "market_value": round(amt, 2),
            "unrealized": round(amt - cost, 2),
            "unrealized_ret": round(amt / cost - 1, 4) if cost > 0 else 0.0,
        }

    metrics = compute_metrics(eq, trades, init_cash, posfrac, str(dates[0]), str(dates[-1]))
    metrics["blocked_days"] = blocked
    metrics["open_position"] = open_position
    metrics["fixed_capital"] = False
    metrics["realized_pnl"] = None
    metrics["adds"] = adds
    metrics["cuts"] = cuts
    metrics["skip_small"] = len(skips)
    metrics["init_cash"] = round(init_cash, 2)
    metrics["avg_cost"] = round(avg_cost(), 3) if shares else None

    if light:
        return ScaleResult(equity=pd.DataFrame(), trades=[], metrics=metrics,
                           open_position=open_position, events=[])
    return ScaleResult(equity=eq, trades=trades, metrics=metrics,
                       open_position=open_position, events=events, skipped=skips)


def _close_summary(lots: list[_Lot], dates, i: int, px: float, fee: float,
                   reason: str, qty: int | None = None) -> dict:
    """FIFO 卖出并生成一条平仓记录（qty 为空=全平）。"""
    need = sum(x.shares for x in lots) if qty is None else qty
    cost = 0.0
    shares = 0
    first_date = lots[0].date if lots else ""
    first_idx = lots[0].idx if lots else i
    while need > 0 and lots:
        lot = lots[0]
        take = min(need, lot.shares)
        share_cost = lot.cost * take / lot.shares
        cost += share_cost
        shares += take
        lot.shares -= take
        lot.cost -= share_cost
        need -= take
        if lot.shares <= 0:
            lots.pop(0)
    proceeds = px * shares - fee
    return {
        "entry_date": first_date,
        "entry_price": round(cost / shares, 3) if shares else 0.0,
        "exit_date": str(dates[i]),
        "exit_price": round(px, 3),
        "shares": int(shares),
        "pnl": round(proceeds - cost, 2),
        "ret": round(proceeds / cost - 1, 4) if cost > 0 else 0.0,
        "hold_days": i - first_idx,
        "reason": reason,
    }


def _need_pct(res: ScaleResult) -> dict | None:
    """m% 至少要多大才买得起 1 手（给前端一句可执行建议）。"""
    sk = res.skipped
    init = float(res.metrics.get("init_cash") or 0)
    if not sk or init <= 0:
        return None
    lots = sorted(float(x["lot_cost"]) for x in sk)
    lot = lots[len(lots) // 2]          # 取中位数，避开极端高价/低价那天
    return {"m_min": round(lot / init * 100, 1), "lot_cost": round(lot, 2), "init_cash": round(init, 2)}


def summary(df: pd.DataFrame, p: dict, res: ScaleResult) -> dict:
    """给前端的一段自证：参数口径 + 触发统计 + 动作流水。"""
    plan = build_plan(df, p)
    m = res.metrics
    return {
        "params": {
            "x": _num(p, "drop_pct"), "z": _num(p, "lookback", int),
            "n": _num(p, "max_gain"), "m": _num(p, "add_pct"),
            "y": _num(p, "rise_pct"), "t": _num(p, "cut_pct"),
            "ref": plan.ref, "max_pos": _num(p, "max_pos"),
        },
        "hits": int(np.nansum(plan.buy)),
        "adds": m.get("adds", 0), "cuts": m.get("cuts", 0),
        "skipped": res.skipped[:20],
        "skipped_n": len(res.skipped),
        "need_pct": _need_pct(res),
        "events": res.events,
        "open_shares": int((m.get("open_position") or {}).get("shares") or 0),
        "bars": int(len(df)),
        "notes": [
            "加仓金额 = m% × 初始资金，所以赚到的钱不会放大下一次加仓（天然固定资金）",
            "成交一律整手（100 股）：加仓额度不足 1 手就不买（不偷偷多买），减仓不足 1 手按 1 手卖",
            "「交易次数」是平仓笔数，含部分减仓产生的分批平仓",
            "止损 / 移动止损在这里是**全平**；「止盈」不生效，分批策略的止盈就是涨 y% 减仓 t%",
            "信号用当日收盘算（跌 x%、近 z 天涨幅、浮盈都只看已收盘数据），次日开盘成交",
        ],
    }
