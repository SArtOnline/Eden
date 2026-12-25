"""波段收益排行：区间内「买卖能赚多少」，同时给上界和可实现两个数。

为什么必须给两个数：
1. **完美波段（上界）**：事后知道每一段的谷和峰，谷买峰卖，复利累乘。
   这是一个**不可能实现**的数字——它假设你在峰当天就知道那是峰。
2. **确认交易（可实现）**：只用当时就能拿到的信息——收盘价从谷反弹够 p% 才确认反转，
   在**确认日收盘**买入；从峰回落够 p% 才确认，在确认日收盘卖出。
   这就是 p% 追踪反转策略的真实口径，天然吃掉了 2~3 天的确认滞后。
3. 两者之差，就是「事后诸葛亮」值多少钱。差值越大，说明这段走势越依赖精确抄底逃顶。

口径（`ashare/swingprofit.py`，复用 `extremes.zigzag`，只用收盘价）：
- 上涨段增益 = 峰收盘 / 前一个谷收盘 − 1；
- 完美波段 = Π(1 + 段增益) − 1（每段满仓、复利）；
- 确认交易 = 每笔在谷的确认日收盘进、峰的确认日收盘出，单笔扣一次双边成本，
  再复利累乘；最后一段若还没确认卖出，按区间末收盘计为「浮盈未平仓」并单独标注；
- 买入持有 = 区间末收盘 / 区间首收盘 − 1，作为对照组。
"""
from __future__ import annotations

from ashare import extremes as ext


def analyze(df, pct: float = 5.0, cost: float = 0.12) -> dict:
    """df 需含 date / close。cost 为一次完整买卖（双边）的合计成本，单位 %。"""
    dates = [str(x) for x in df["date"].tolist()]
    close = [float(x) for x in df["close"].tolist()]
    n = len(close)
    if n < 30:
        raise ValueError("样本不足 30 个交易日")

    peaks, troughs = ext.zigzag(close, pct)
    seq = sorted(peaks + troughs, key=lambda x: x["idx"])

    # ---------------- 完美波段：相邻的 谷→峰 配对
    ideal = 1.0
    legs: list[dict] = []
    prev = None
    for e in seq:
        if prev is not None and e["kind"] == "peak":
            g = e["price"] / prev["price"] - 1
            legs.append({"gain": g * 100, "from": dates[prev["idx"]], "to": dates[e["idx"]],
                         "days": e["idx"] - prev["idx"]})
            ideal *= 1 + g
        prev = e

    # ---------------- 确认交易：谷的确认日进，峰的确认日出
    real = 1.0
    trades: list[dict] = []
    entry = None
    for e in seq:
        if e["kind"] == "trough":
            if entry is None:                     # 空仓 → 等谷确认再进
                entry = e
        else:                                     # 峰 → 有仓就按确认日收盘出
            if entry is not None:
                # 关键：卖出价必须是「确认日收盘」，不能拿峰价——那是事后价，会变成未来函数
                exit_px = close[e["confirm_idx"]]
                g = exit_px / close[entry["confirm_idx"]] - 1
                real *= (1 + g) * (1 - cost / 100)
                trades.append({"in": dates[entry["confirm_idx"]], "out": dates[e["confirm_idx"]],
                               "gross": g * 100, "net": (1 + g) * (1 - cost / 100) * 100 - 100,
                               "days": e["confirm_idx"] - entry["confirm_idx"]})
                entry = None
    open_pos = None
    if entry is not None:
        g = close[-1] / close[entry["confirm_idx"]] - 1
        open_pos = {"in": dates[entry["confirm_idx"]], "days": n - 1 - entry["confirm_idx"],
                    "gross": round(g * 100, 2)}

    wins = sum(1 for t in trades if t["net"] > 0)
    hold = (close[-1] / close[0] - 1) * 100

    return {
        "days": n,
        "pct": pct,
        "cost": cost,
        "legs": len(legs),
        "avg_leg": round(sum(l["gain"] for l in legs) / len(legs), 2) if legs else None,
        "max_leg": round(max((l["gain"] for l in legs), default=0), 2),
        "ideal_ret": round((ideal - 1) * 100, 2),
        "trades": len(trades),
        "avg_trade": round(sum(t["net"] for t in trades) / len(trades), 2) if trades else None,
        "avg_hold": round(sum(t["days"] for t in trades) / len(trades), 1) if trades else None,
        "win_rate": round(wins / len(trades) * 100, 1) if trades else None,
        "real_ret": round((real - 1) * 100, 2),
        "open_pos": open_pos,
        "hold_ret": round(hold, 2),
        "edge": round((real - 1) * 100 - hold, 2),
        "lag_bill": round((ideal - 1) * 100 - ((real - 1) * 100), 2),
        "last": round(close[-1], 2),
        "start": dates[0], "end": dates[-1],
        "series": trades,
    }
