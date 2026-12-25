# -*- coding: utf-8 -*-
"""自选股抽签：同一月日「前 x 天买入 → 后 y 天卖出」的历史胜率，翻译成一个签。

口径（全部可复核，先看这里再看结果）：

1. 锚点 D(y)：第 y 年里**最接近**「今天月-日」的交易日。
   - 今天月日不是交易日（周末/节假日）时，取该月内日期差最小的那个交易日；
   - 日期差 > `tol_days`（默认 7 天）就跳过这一年，不让它跑到别的月份去凑数。
2. 买入点 B = 锚点**往前 x 个交易日**。**x = 0 表示就在锚点这一天买入**。
3. 卖出点 S = 锚点**往后 y 个交易日**。y = 0 表示锚点当天卖出（"前几天买的，今天走"）。
4. 持有收益 hold = 收盘[S] / 收盘[B] - 1；中间拆两段便于看：
   - 买→锚 seg1 = 收盘[D] / 收盘[B] - 1
   - 锚→卖 seg2 = 收盘[S] / 收盘[D] - 1
5. **只统计卖出日已经在历史上的年份**。当年单独列出来，绝不混进统计。
6. 窗口内相邻 K 线间隔 > `max_bar_gap`（默认 12 天，春节最长休市 11 天 + 余量）→ 该年整段作废。
   不做这一步的话，停牌会把"后 3 个交易日"拉成"后 3 个月"，收益是假的。
7. 前复权数据内部做比值是安全的（同一份序列），跨年比较不会引入除权跳空。

这不是预测。n 通常只有 5~20 年，统计意义有限，页面上必须明说。
"""
from __future__ import annotations

from datetime import date, datetime

import pandas as pd

# 判定"某月某日"与"另一个月某日"差几天；用固定非闰年做参照，12-31 与 01-01 不会串
_REF_YEAR = 2001


def _gap_days(m1: int, d1: int, m2: int, d2: int) -> int:
    try:
        a = date(_REF_YEAR, m1, d1).toordinal()
        b = date(_REF_YEAR, m2, d2).toordinal()
    except ValueError:      # 2-29 之类
        return 999
    return abs(a - b)


def _anchors(df: pd.DataFrame, month: int, day: int, tol_days: int) -> dict[int, int]:
    """每年挑一个最接近 (month, day) 的交易日行号。返回 {year: idx}。"""
    best: dict[int, tuple[int, int]] = {}      # year -> (gap, idx)
    for i, ds in enumerate(df["date"].astype(str).tolist()):
        if len(ds) < 10:
            continue
        try:
            y, m, d = int(ds[0:4]), int(ds[5:7]), int(ds[8:10])
        except ValueError:
            continue
        gap = _gap_days(month, day, m, d)
        if gap > tol_days:
            continue
        cur = best.get(y)
        if cur is None or gap < cur[0]:
            best[y] = (gap, i)
    return {y: idx for y, (gap, idx) in best.items()}


def _pct(a: float, b: float) -> float | None:
    """b -> a 的涨幅（%）。b 为 0 或缺失时返回 None。"""
    if not b:
        return None
    return (a / b - 1.0) * 100.0


def sign_of(n: int, avg_hold: float | None, win_rate: float | None) -> dict:
    """把「持有段历史平均收益 + 胜率」翻译成一个签。

    七档，阈值写死在这里，不随样本微调：

    | 签     | 条件                          |
    |--------|-------------------------------|
    | 上上签 | 胜率 ≥ 70% 且 均值 ≥ +3%      |
    | 上签   | 胜率 ≥ 60% 且 均值 ≥ +1.5%    |
    | 小吉   | 胜率 ≥ 55% 且 均值 ≥ +0.5%    |
    | 中签   | 其余                          |
    | 小凶   | 胜率 ≤ 45% 且 均值 ≤ -0.5%    |
    | 下签   | 胜率 ≤ 40% 且 均值 ≤ -1.5%    |
    | 下下签 | 胜率 ≤ 30% 且 均值 ≤ -3%      |

    样本 < 3 年直接不给方向；3~4 年给方向但加"样本薄"警告。
    """
    if n < 3 or avg_hold is None or win_rate is None:
        return {"key": "na", "label": "样本不足", "tone": "muted",
                "advice": f"可用样本只有 {n} 年，不给方向（少于 3 年一律不下结论）"}

    wr, avg = win_rate, avg_hold
    conflict = (wr >= 0.60 and avg < 0) or (wr <= 0.40 and avg > 0)
    if wr >= 0.70 and avg >= 3:
        s = {"key": "ss", "label": "上上签", "tone": "up"}
    elif wr >= 0.60 and avg >= 1.5:
        s = {"key": "s", "label": "上签", "tone": "up"}
    elif wr >= 0.55 and avg >= 0.5:
        s = {"key": "sj", "label": "小吉", "tone": "up"}
    elif wr <= 0.30 and avg <= -3:
        s = {"key": "xx", "label": "下下签", "tone": "down"}
    elif wr <= 0.40 and avg <= -1.5:
        s = {"key": "x", "label": "下签", "tone": "down"}
    elif wr <= 0.45 and avg <= -0.5:
        s = {"key": "xj", "label": "小凶", "tone": "down"}
    else:
        s = {"key": "mid", "label": "中签", "tone": "muted"}

    tail = f"（{n} 年样本，历史频率，不是预测）"
    if s["tone"] == "up":
        s["advice"] = (f"历史上这 {n} 年，这个持仓窗口 {wr * 100:.0f}% 赚钱、平均 {avg:+.2f}%："
                       "偏多，可以照这个节奏考虑买") + tail
    elif s["tone"] == "down":
        s["advice"] = (f"历史上这 {n} 年，这个持仓窗口只有 {wr * 100:.0f}% 赚钱、平均 {avg:+.2f}%："
                       "偏空，别照这个节奏追，反过来说这段更适合空仓等") + tail
    else:
        s["advice"] = (f"历史上这 {n} 年，这个持仓窗口 {wr * 100:.0f}% 赚钱、平均 {avg:+.2f}%："
                       "没有稳定方向，按你自己的计划走") + tail
    warns = []
    if n < 5:
        warns.append(f"样本只有 {n} 年，统计上几乎不能说明什么")
    if conflict:
        warns.append(f"信号打架：胜率 {wr * 100:.0f}% 但均值 {avg:+.2f}%，是少数年份跌得太深拉低了均值，别只看胜率")
    if warns:
        s["warn"] = "；".join(warns)
    return s


def seasonal_stats(df: pd.DataFrame, month: int, day: int, x: int = 0, y: int = 3,
                   tol_days: int = 7, this_year: int | None = None,
                   live_close: float | None = None, max_bar_gap: int = 12) -> dict:
    """算一只票的同历持仓统计。

    参数
    ----
    df        : 至少含 date / close 两列，按日期升序
    month/day : 今天的月、日（锚点用）
    x         : 锚点**前 x 个交易日**买入；x=0 就是锚点当天买入
    y         : 锚点**后 y 个交易日**卖出；y=0 就是锚点当天卖出
    this_year : 当年（会被排除出统计，单独作为"进行中的持仓"）
    live_close: 当年买入日之后的最新收盘（展示"已经走了多少"用）
    max_bar_gap: 窗口内相邻两根 K 线允许的最大自然日间隔，超过判定为停牌/数据缺口，整段作废
    """
    x = max(0, min(int(x), 20))
    y = max(0, min(int(y), 20))
    if x + y < 1:
        return {"ok": False, "msg": "x 和 y 不能同时为 0（同一天买同一天卖，收益恒等于 0）"}
    span = x + y
    if df is None or len(df) < span + 6:
        return {"ok": False, "msg": "历史数据太少，算不了（至少需要 x+y+6 根 K 线）"}

    df = df.sort_values("date").reset_index(drop=True)
    close = pd.to_numeric(df["close"], errors="coerce")
    dates = df["date"].astype(str).tolist()
    anchors = _anchors(df, month, day, tol_days)

    rows: list[dict] = []
    live: dict | None = None
    gap_skip: list[int] = []          # 因停牌 / 数据缺口丢弃的年份
    short_skip: list[int] = []        # 窗口顶到数据两端（上市不足 / 数据起始）丢弃的年份
    for yr in sorted(anchors):
        i = anchors[yr]
        b, s = i - x, i + y

        if this_year is not None and yr == this_year:
            # 当年的持仓还没走完：只报"已经走了多少"，不进统计
            if b < 0:
                continue
            base = float(close[b]) if pd.notna(close[b]) else None
            last = len(df) - 1
            done = (float(close[last]) if live_close is None else float(live_close))
            live = {"year": yr, "anchor": dates[i],
                    "buy_date": dates[b],
                    "sell_date": dates[s] if s < len(df) else None,
                    "buy_close": round(base, 3) if base else None,
                    "so_far": round(_pct(done, base), 2) if (base and done) else None,
                    "bars_done": last - b, "bars_need": span}
            continue

        if b < 0 or s >= len(df):
            short_skip.append(yr)
            continue
        # 窗口连续性：中间只要有一根 K 线隔了 max_bar_gap 天以上，就是停牌/缺口，整段作废
        try:
            wd = [datetime.strptime(dates[k], "%Y-%m-%d") for k in range(b, s + 1)]
        except ValueError:
            gap_skip.append(yr)
            continue
        if max((wd[k + 1] - wd[k]).days for k in range(len(wd) - 1)) > max_bar_gap:
            gap_skip.append(yr)
            continue
        c0, c1, c2 = float(close[b]), float(close[i]), float(close[s])
        if not (c0 and c1 and c2):
            gap_skip.append(yr)
            continue
        rows.append({"year": yr, "anchor": dates[i],
                     "buy_date": dates[b], "sell_date": dates[s],
                     "seg1": round(_pct(c1, c0), 2), "seg2": round(_pct(c2, c1), 2),
                     "hold": round(_pct(c2, c0), 2)})

    if not rows:
        return {"ok": False, "live": live, "gap_skip": gap_skip,
                "msg": (f"按「{month:02d}-{day:02d}」前 {x} 买 / 后 {y} 卖，在历史里没找到可用的完整窗口"
                        + (f"（{len(gap_skip)} 年因停牌/数据缺口被排除）" if gap_skip else ""))}

    n = len(rows)
    holds = [r["hold"] for r in rows]
    seg1s = [r["seg1"] for r in rows]
    seg2s = [r["seg2"] for r in rows]
    up_n = sum(1 for v in holds if v > 0)
    avg_hold = sum(holds) / n
    wr = up_n / n
    best = max(rows, key=lambda r: r["hold"])
    worst = min(rows, key=lambda r: r["hold"])
    srt = sorted(holds)
    median = srt[n // 2] if n % 2 else (srt[n // 2 - 1] + srt[n // 2]) / 2

    return {
        "ok": True,
        "month": month, "day": day, "x": x, "y": y,
        "plan": f"前 {x} 天买入 → 后 {y} 天卖出" + ("（今天买）" if x == 0 else ""),
        "n": n,
        "avg_hold": round(avg_hold, 2),
        "avg_seg1": round(sum(seg1s) / n, 2), "avg_seg2": round(sum(seg2s) / n, 2),
        "win_rate": round(wr * 100, 1), "up_years": up_n, "down_years": n - up_n,
        "median_hold": round(median, 2),
        "best": best, "worst": worst,
        "rows": rows,
        "sign": sign_of(n, avg_hold, wr),
        "live": live,
        "gap_skip": gap_skip, "short_skip": short_skip,
        "max_bar_gap": max_bar_gap,
        "note": ("口径：每年取最接近该月日的交易日做锚点，" +
                 ("锚点当天买入" if x == 0 else f"锚点前 {x} 个交易日买入") + "、" +
                 ("锚点当天卖出" if y == 0 else f"锚点后 {y} 个交易日卖出") +
                 f"；窗口内相邻两根 K 线间隔超过 {max_bar_gap} 天（停牌 / 数据缺口）的年份整段作废；"
                 f"只算卖出日已在历史上的年份，当年单列不计入。样本 {n} 年"
                 f"（{rows[0]['year']}–{rows[-1]['year']}）"
                 + (f"；另有 {len(gap_skip)} 年因停牌/缺口被排除（{gap_skip[0]}–{gap_skip[-1]}）" if gap_skip else "")
                 + "，是历史频率不是预测。"),
    }
