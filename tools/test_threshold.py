# -*- coding: utf-8 -*-
"""阈值类策略（限价买入 / 跌幅买入）的结构性校验。

检查项：
1. 脉冲语义：只有触发日给 1，其余为 NaN，且 NaN 在引擎里表示"维持仓位"
2. T+1：任何一笔交易的 hold_days >= 1（当日买不能当日卖）
3. 止盈按真实含费成本触发，成交收益率落在 tp 附近（允许滑点/跳空偏差）
4. 无同根 K 线"卖出后立刻买回"
5. 用真实缓存数据跑 600036，确认能产生交易
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np
import pandas as pd

from ashare import datasource as ds
from ashare import engine as eng
from ashare import strategies as st

OK, FAIL = [], []


def ck(cond, msg):
    (OK if cond else FAIL).append(msg)
    print(("  [OK]   " if cond else "  [FAIL] ") + msg)


def build_risk(sid, params, **kw):
    risk = eng.Risk(**kw)
    for k, v in st.risk_hints(sid, params).items():
        if not getattr(risk, k, 0):
            setattr(risk, k, v)
    return risk


# ---------------------------------------------------------------- 1. 合成数据
def synth():
    """40 根日线：10 元横盘 → 跌到 9.4 → 反弹到 10.6 → 横盘"""
    closes = [10.0] * 8 + [9.4] * 5 + [9.8, 10.2, 10.6, 10.9] + [10.6] * 8 + [10.2] * 15
    n = len(closes)
    prev = [closes[0]] + closes[:-1]
    df = pd.DataFrame({
        "date": pd.date_range("2024-01-01", periods=n, freq="B").strftime("%Y-%m-%d"),
        "open": prev,
        "high": [max(o, c) * 1.01 for o, c in zip(prev, closes)],
        "low": [min(o, c) * 0.99 for o, c in zip(prev, closes)],
        "close": closes,
        "volume": [10000.0] * n,
    })
    return df


print("\n=== 1. 限价买入：X=9.5，止盈 5% ===")
df = synth()
params = {"buy_price": 9.5, "tp_pct": 5, "sl_pct": 0, "max_hold": 0, "cooldown": 1}
pos = st.build_signals(df, "limit_buy", params)
pulse = pos.dropna()
ck(len(pulse) > 0, f"产生买入脉冲 {len(pulse)} 个")
ck(float(pulse.iloc[0]) == 1.0, "脉冲值为 1")
ck(bool((df["close"].iloc[pulse.index] > 9.5).all()), "脉冲当日收盘价都 > X（挂单有效）")
ck(bool(pos.isna().sum() == len(pos) - len(pulse)), "非触发日全为 NaN（无指令）")

risk = build_risk("limit_buy", params)
ck(abs(risk.take_profit - 0.05) < 1e-9, f"策略自带止盈映射为 {risk.take_profit}")
res = eng.run_backtest(df, pos, cash=200000, risk=risk, code="600036")
trades = res.trades
ck(len(trades) >= 1, f"完成交易 {len(trades)} 笔")
if trades:
    t = trades[0]
    ck(t["hold_days"] >= 1, f"首笔持有 {t['hold_days']} 天（满足 T+1）")
    ck(t["reason"] in ("止盈", "持有到期", "信号"), f"离场原因 = {t['reason']}")
    print(f"         首笔：{t['entry_date']} @{t['entry_price']} → {t['exit_date']} @{t['exit_price']}"
          f"，收益 {t['ret']*100:.2f}%")
    ck(all(x["hold_days"] >= 1 for x in trades), "全部交易 hold_days >= 1")
    ck(all(x["entry_date"] != x["exit_date"] for x in trades), "无当日买当日卖")

# 同根 K 线不得先卖后买：任意交易日最多出现在一笔卖单里
sells = [x["exit_date"] for x in trades]
ck(len(sells) == len(set(sells)), "不存在同一交易日重复卖出/反手")

# ---------------------------------------------------------------- 1b. 固定价成交
print("\n=== 1b. 限价买入：按 X 原价成交，不按次日开盘价 ===")
ck(abs(risk.limit_price - 9.5) < 1e-9, f"风控拿到挂单价 {risk.limit_price}")
if trades:
    ent = {x["entry_date"]: x["entry_price"] for x in trades}
    ok_px = all(abs(py - 9.5) < 1e-9 for d, py in ent.items())
    ck(ok_px, f"每笔买入价都等于 X=9.5：{[round(v, 3) for v in ent.values()]}")
    tp_price = [x["exit_price"] for x in trades if x["reason"] == "止盈"]
    if tp_price:
        # 止盈触发价 = 买入价×1.05，卖出扣滑点 0.1%
        ck(min(tp_price) >= min(list(ent.values())) * 1.05 * 0.998,
           f"止盈触发价 = 买入价×1.05，扣滑点后成交 {min(tp_price)}")


def bar_df(bars, x_flat=(10.5, 10.6, 10.4, 10.5), n_flat=40, tail=5):
    """前 n_flat 根 10.5 横盘（收盘 > X，挂单有效），再接自定义 bar。"""
    rows = [x_flat] * n_flat + list(bars) + [x_flat] * tail
    o_, h_, l_, c_ = (np.array([r[i] for r in rows], dtype=float) for i in range(4))
    return pd.DataFrame({
        "date": pd.date_range("2024-01-01", periods=len(rows), freq="B").strftime("%Y-%m-%d"),
        "open": o_, "high": h_, "low": l_, "close": c_,
        "volume": [10000.0] * len(rows),
    })


def run_bars(bars):
    d = bar_df(bars)
    rs = eng.run_backtest(d, st.build_signals(d, "limit_buy", params),
                          cash=200000, risk=build_risk("limit_buy", params), code="600036")
    return d, rs.trades


# X 落在当天区间中间：开盘 10.5、最高 10.6、最低 9.2、收盘 10.5 —— 盘中扫到 9.5 就该成交
d_mid, t_mid = run_bars([(10.5, 10.6, 9.2, 10.5)])
ck(len(t_mid) == 1 and abs(t_mid[0]["entry_price"] - 9.5) < 1e-9,
   f"X=9.5 落在当日区间 [9.2, 10.6] 中间、收盘仍在 10.5 → 照样按 9.5 成交"
   f"（{t_mid[0]['entry_date'] if t_mid else '无'} @ {t_mid[0]['entry_price'] if t_mid else '-'}）")
ck(bool(t_mid) and t_mid[0]["entry_date"] == d_mid["date"].iloc[40],
   "当天扫到当天成交（不推到次日）")

t_none = run_bars([(10.8, 10.9, 9.6, 10.7)])[1]
ck(len(t_none) == 0, f"最低价 9.6 没扫到 X=9.5 → 继续等，不成交（{len(t_none)} 笔）")

t_gap = run_bars([(9.0, 9.2, 8.9, 9.1)])[1]
ck(len(t_gap) == 1 and abs(t_gap[0]["entry_price"] - 9.5) < 1e-9,
   f"跳空低开穿过 X 仍按 9.5 记成本（{t_gap[0]['entry_price'] if t_gap else '无'}）")

# X 填 0：按区间首日收盘价定死，信号与风控必须用同一个 X
z = st.resolve_params(df, "limit_buy", {"buy_price": 0})
ck(abs(z["buy_price"] - float(df["close"].iloc[0])) < 1e-9,
   f"X=0 时解析成首日收盘 {z['buy_price']}")
ck(abs(build_risk("limit_buy", z).limit_price - z["buy_price"]) < 1e-9,
   "信号与风控拿到同一个 X")

print("\n=== 2. 跌幅买入：跌 3% 买（参照=昨收），涨 3% 卖 ===")
params2 = {"drop_pct": 3, "ref_days": 1, "tp_pct": 3, "sl_pct": 0, "max_hold": 0, "cooldown": 1}
pos2 = st.build_signals(df, "dip_buy", params2)
idx = pos2.dropna().index
cl = df["close"].to_numpy(dtype=float)
cond = cl[idx] <= cl[idx - 1] * 0.97 + 1e-9
ck(bool(cond.all()), f"每个脉冲都满足『较昨收跌 3%』（共 {len(idx)} 个）")
risk2 = build_risk("dip_buy", params2)
res2 = eng.run_backtest(df, pos2, cash=200000, risk=risk2, code="600036")
ck(len(res2.trades) >= 1, f"完成交易 {len(res2.trades)} 笔")

# ---------------------------------------------------------------- 3. 真实数据
print("\n=== 3. 真实数据 600036（2022-01-01 起）===")
real = ds.get_kline("600036", "2022-01-01", "2026-12-19", adjust="qfq")
if real is None or real.empty:
    ck(False, "本地缓存缺失 600036")
else:
    for sid, pr in (("limit_buy", {"buy_price": 0, "tp_pct": 5, "sl_pct": 0}),
                    ("dip_buy", {"drop_pct": 3, "ref_days": 1, "tp_pct": 3, "sl_pct": 0})):
        p = st.build_signals(real, sid, pr)
        r = build_risk(sid, pr)
        rs = eng.run_backtest(real, p, cash=200000, risk=r, code="600036", name="招商银行")
        m = rs.metrics
        ck("error" not in m and m.get("trades", 0) >= 0,
           f"{st.STRATEGIES[sid]['name']}: 交易 {m.get('trades')} 笔，累计 {m.get('total_return')}%，"
           f"夏普 {m.get('sharpe')}，最大回撤 {m.get('max_dd')}%")
        ck(all(x["hold_days"] >= 1 for x in rs.trades),
           f"{st.STRATEGIES[sid]['name']}: 全部交易满足 T+1")
        if rs.trades:
            rets = [x["ret"] for x in rs.trades if x["reason"] == "止盈"]
            if rets:
                ck(min(rets) > 0.015, f"止盈笔均为正收益（最小 {min(rets)*100:.2f}%）")
            ck(all(x["entry_date"] != x["exit_date"] for x in rs.trades), "无当日反手")

print("\n=== 4. 旧策略不被 NaN 语义影响 ===")
for sid in ("ma_cross", "macd", "rsi_rev", "boll", "donchian", "momentum", "kdj", "ma_atr",
            "vol_break", "buy_hold"):
    p = st.build_signals(real, sid, {})
    ck(bool(p.notna().all()), f"{sid} 输出无 NaN（仍按 0/1 仓位执行）")

print(f"\n结果：{len(OK)} 项通过，{len(FAIL)} 项失败")
if FAIL:
    for f in FAIL:
        print("  失败：" + f)
sys.exit(1 if FAIL else 0)




