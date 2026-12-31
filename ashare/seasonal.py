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

from datetime import date, datetime, timedelta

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
        return {"key": "na", "label": "样本不足", "tone": "muted", "rank": 0,
                "advice": f"可用样本只有 {n} 年，不给方向（少于 3 年一律不下结论）"}

    wr, avg = win_rate, avg_hold
    conflict = (wr >= 0.60 and avg < 0) or (wr <= 0.40 and avg > 0)
    if wr >= 0.70 and avg >= 3:
        s = {"key": "ss", "label": "上上签", "tone": "up", "rank": 7}
    elif wr >= 0.60 and avg >= 1.5:
        s = {"key": "s", "label": "上签", "tone": "up", "rank": 6}
    elif wr >= 0.55 and avg >= 0.5:
        s = {"key": "sj", "label": "小吉", "tone": "up", "rank": 5}
    elif wr <= 0.30 and avg <= -3:
        s = {"key": "xx", "label": "下下签", "tone": "down", "rank": 1}
    elif wr <= 0.40 and avg <= -1.5:
        s = {"key": "x", "label": "下签", "tone": "down", "rank": 2}
    elif wr <= 0.45 and avg <= -0.5:
        s = {"key": "xj", "label": "小凶", "tone": "down", "rank": 3}
    else:
        s = {"key": "mid", "label": "中签", "tone": "muted", "rank": 4}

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


def sign_of_actual(ret: float | None) -> dict | None:
    """把「今年这一次的实际收益」按同一套阈值翻译成签。

    单次样本的胜率只能是 0% 或 100%，所以 `sign_of` 那两条（胜率 + 均值）退化成
    「只看这一次的收益落在哪一档」——阈值与 sign_of 完全一致，不另立标准：

    | 签     | 今年这一段收益 |
    |--------|---------------|
    | 上上签 | ≥ +3%          |
    | 上签   | ≥ +1.5%        |
    | 小吉   | ≥ +0.5%        |
    | 中签   | −0.5% ~ +0.5%  |
    | 小凶   | ≤ −0.5%        |
    | 下签   | ≤ −1.5%        |
    | 下下签 | ≤ −3%          |
    """
    if ret is None:
        return None
    r = float(ret)
    if r >= 3:
        return {"key": "ss", "label": "上上签", "tone": "up", "rank": 7}
    if r >= 1.5:
        return {"key": "s", "label": "上签", "tone": "up", "rank": 6}
    if r >= 0.5:
        return {"key": "sj", "label": "小吉", "tone": "up", "rank": 5}
    if r <= -3:
        return {"key": "xx", "label": "下下签", "tone": "down", "rank": 1}
    if r <= -1.5:
        return {"key": "x", "label": "下签", "tone": "down", "rank": 2}
    if r <= -0.5:
        return {"key": "xj", "label": "小凶", "tone": "down", "rank": 3}
    return {"key": "mid", "label": "中签", "tone": "muted", "rank": 4}


def hit_of(hist: dict | None, actual: dict | None, ret: float | None,
           avg_hold: float | None = None) -> dict:
    """历史签 vs 今年实际：算不算兑现。

    - `same`：历史签与实际签**同档**（同一把尺子量两次，最严格）
    - `dir` ：方向一致（上签类→今年这一段为正；下签类→为负；中签→|收益| < 0.5%）
    - `beat`：**实际收益 ≥ 历史预测值**（那个窗口的历史均值）就算命中 —— 实际比预测更好，
      哪怕方向判定没过（典型是中签：历史说"没方向"，今年却涨了 +3%，方向判定会判它"偏离"，
      但拿着这笔的人实实在在赚到了，比历史均值好，不该记成判错）
    - `all` ：`dir or beat`，界面上的「兑现率」用这一条（用户口径：更好也算命中）
    - 历史签是「样本不足」时不判，返回 None
    """
    out = {"same": None, "dir": None, "beat": None, "all": None}
    if not hist or not actual or hist.get("key") == "na" or ret is None:
        return out
    out["same"] = bool(hist.get("key") == actual.get("key"))
    tone = hist.get("tone")
    if tone == "up":
        out["dir"] = bool(ret > 0)
    elif tone == "down":
        out["dir"] = bool(ret < 0)
    else:
        out["dir"] = bool(abs(float(ret)) < 0.5)
    if avg_hold is not None:
        # 预测值＝这个窗口的历史平均收益（sign_of 就是按均值分档的，所以均值即它的预测）
        out["beat"] = bool(float(ret) >= float(avg_hold))
        out["all"] = bool(out["dir"] or out["beat"])
    else:
        out["all"] = out["dir"]
    return out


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
            done = s < len(df)          # 卖出日已经在数据里 = 这段窗口走完了
            if base and done and pd.notna(close[s]):
                ret_now = round(_pct(float(close[s]), base), 2)
            else:
                done = False
                done_close = (float(close[last]) if live_close is None else float(live_close))
                ret_now = round(_pct(done_close, base), 2) if base else None
            live = {"year": yr, "anchor": dates[i],
                    "buy_date": dates[b],
                    "sell_date": dates[s] if done else None,
                    "buy_close": round(base, 3) if base else None,
                    "so_far": ret_now,
                    "done": bool(done),
                    "hold": ret_now if done else None,
                    "bars_done": (s - b) if done else (last - b),
                    "bars_need": span}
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
        act = sign_of_actual(live.get("so_far")) if (live and live.get("so_far") is not None) else None
        return {"ok": False, "live": live, "gap_skip": gap_skip,
                "actual": act,
                "hit": {"same": None, "dir": None, "beat": None, "all": None},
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

    sign = sign_of(n, avg_hold, wr)
    actual = None
    if live and live.get("so_far") is not None:
        actual = sign_of_actual(live["so_far"])
        if actual:
            actual.update({"ret": live["so_far"], "done": bool(live.get("done")),
                           "bars_done": live.get("bars_done"), "bars_need": live.get("bars_need"),
                           "buy_date": live.get("buy_date"), "sell_date": live.get("sell_date")})
    # 今年这一段至少要走过 1 根 K 线才谈得上"验证"：买入日就是最新交易日时收益必然是 0，
    # 那时给中签、判"反了"纯属噪声，一律标 pending 且不进命中统计。
    decisive = bool(live and (live.get("bars_done") or 0) >= 1)
    hit = hit_of(sign, actual, live.get("so_far") if decisive else None, avg_hold)
    if actual:
        actual["pending"] = not decisive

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
        "sign": sign,
        "live": live,
        "actual": actual,
        "hit": hit,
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


# ---------------------------------------------------------------- 自动抽
# 未来 N 天里，把「每个候选买入日 × 每个持有天数」都按上面同一套口径算一遍，
# 取历史签最好的那个组合。口径与 seasonal_stats 完全一致（锚点 / 停牌过滤 / 当年排除），
# 只是把 x 固定为 0（候选买入日当天买），把月-日换成候选日的月-日。

_DOY = (0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334)


def _doy(m: int, d: int) -> int:
    """月-日 → 一年中的第几天（按非闰年，2-29 顺延到 60 不影响 ±7 天判定）。"""
    return _DOY[max(1, min(m, 12)) - 1] + d


def _prep(df: pd.DataFrame):
    """把 date/close 预处理成查表用的数组，供 30×N 次组合扫描复用。"""
    d = df.sort_values("date").reset_index(drop=True)
    dates = d["date"].astype(str).tolist()
    doys, years, ords = [], [], []
    for ds in dates:
        try:
            y, m, dd = int(ds[0:4]), int(ds[5:7]), int(ds[8:10])
            doys.append(_doy(m, dd))
            years.append(y)
            ords.append(datetime(y, m, dd).toordinal())
        except Exception:  # noqa: BLE001
            doys.append(-9999)
            years.append(0)
            ords.append(0)
    close = pd.to_numeric(d["close"], errors="coerce").tolist()
    gaps = [ords[k + 1] - ords[k] for k in range(len(ords) - 1)]
    return dates, doys, years, close, gaps, ords


def _anchors_doy(doys: list[int], years: list[int], target_doy: int, tol_days: int) -> dict:
    """同 _anchors，但对已解析好的 doy 数组工作，避免 30 次重复解析日期字符串。"""
    best: dict[int, tuple[int, int]] = {}
    for i, dy in enumerate(doys):
        yr = years[i]
        if not yr or dy < 0:
            continue
        gap = abs(dy - target_doy)
        if gap > tol_days:
            continue
        cur = best.get(yr)
        if cur is None or gap < cur[0]:
            best[yr] = (gap, i)
    return best


def scan_best_windows(df: pd.DataFrame, start, days: int = 30, y_max: int = 15,
                      tol_days: int = 7, this_year: int | None = None,
                      max_bar_gap: int = 12, min_n: int = 3, topk: int = 6) -> dict:
    """未来 `days` 天内，每个候选买入日 × 1..y_max 个持有天数，全扫一遍，挑签最好的。

    返回
    ----
    top       : 按「签档位 → 持有均值 → 样本年数」降序的前 topk 个组合
    scanned   : 扫了多少个组合、其中多少个有 >= min_n 年样本
    skipped   : 被跳过的非交易日（周末）天数
    """
    if df is None or len(df) < y_max + 8:
        return {"ok": False, "msg": "历史数据太少，扫不了"}

    dates, doys, years, close, gaps, ords = _prep(df)
    n_bar = len(dates)
    days = max(5, min(int(days), 60))
    y_max = max(1, min(int(y_max), 20))

    d0 = start if isinstance(start, date) else datetime.strptime(str(start), "%Y-%m-%d").date()
    cands, skipped = [], []
    for k in range(days):
        c = d0 + timedelta(days=k)
        if c.weekday() >= 5:            # 周六周日必然不是交易日，直接跳过
            skipped.append(c.isoformat())
            continue
        cands.append(c)

    combos = 0
    usable = 0
    out: list[dict] = []
    base_year = this_year if this_year else 9999
    for c in cands:
        tdoy = _doy(c.month, c.day)
        anchors = _anchors_doy(doys, years, tdoy, tol_days)
        for y in range(1, y_max + 1):
            holds: list[tuple[float, int]] = []
            gaps_hit, gsum, gn = [], 0, 0
            for yr in sorted(anchors):
                gap0, i = anchors[yr]
                s = i + y
                if this_year is not None and yr == this_year:
                    continue                      # 当年走完没有都不进统计
                if s >= n_bar:
                    continue
                # 窗口 [i, i+y] 内相邻 K 线最大自然日间隔
                if y > 0:
                    mg = max(gaps[i:s])
                    if mg > max_bar_gap:
                        gaps_hit.append(yr)
                        continue
                c0, c1 = close[i], close[s]
                if not (c0 and c1):
                    gaps_hit.append(yr)
                    continue
                holds.append(((c1 / c0 - 1.0) * 100.0, yr))
                gsum += gap0
                gn += 1
            combos += 1
            if len(holds) < min_n:
                continue
            usable += 1
            nn = len(holds)
            vals = [h for h, _ in holds]
            avg = sum(vals) / nn
            wr = sum(1 for v in vals if v > 0) / nn
            srt = sorted(vals)
            med = srt[nn // 2] if nn % 2 else (srt[nn // 2 - 1] + srt[nn // 2]) / 2
            mx_h, mx_y = max(holds, key=lambda t: t[0])
            mn_h, mn_y = min(holds, key=lambda t: t[0])
            # 近 5 年单列：防止远古一次暴涨（次新股/重组）把 10 年均值撑起来
            recent = [v for v, yr in holds if yr >= base_year - 5]
            r5 = None
            if len(recent) >= 3:
                r5 = {"n": len(recent), "avg": round(sum(recent) / len(recent), 2),
                      "win": round(sum(1 for v in recent if v > 0) / len(recent) * 100, 1)}
            sg = sign_of(nn, avg, wr)
            out.append({
                "md": f"{c.month:02d}-{c.day:02d}",
                "date": c.isoformat(),
                "weekday": "一二三四五六日"[c.weekday()],
                "days_ahead": (c - d0).days,
                "y": y, "n": nn,
                "avg_hold": round(avg, 2), "win_rate": round(wr * 100, 1),
                "median_hold": round(med, 2),
                "up_years": sum(1 for v in vals if v > 0),
                "max_hold": round(mx_h, 2), "max_year": mx_y,
                "min_hold": round(mn_h, 2), "min_year": mn_y,
                "recent5": r5,
                "anchor_gap_avg": round(gsum / gn, 1) if gn else None,
                "gap_skip": gaps_hit,
                "sign": sg,
            })

    # 排序：**中位数优先** → 样本是否够 5 年 → 胜率 → 样本年数。
    # 刻意不用均值排：中文在线 01-22 持 15 日的均值 +39%，全是 2015 年单年 +318% 撑的，中位数只有 +8.3%。
    # 也不让签档位（由均值+胜率算出）压过中位数：否则"中位数 +5% 但被单年暴跌拉成负均值"的组合会被排到
    # "中位数 +2%、均值 +2%" 的组合后面，与"按中位数排序"的要求相反。签只作为展示列。
    out.sort(key=lambda r: (-r["median_hold"], r["n"] < 5,
                            -r["win_rate"], -r["n"]))
    top = out[:topk]
    return {
        "ok": True,
        "top": top,
        "best": top[0] if top else None,
        "scanned": {"days": days, "y_max": y_max, "combos": combos, "usable": usable,
                    "cand_days": len(cands), "skipped_weekend": len(skipped)},
        "note": (f"扫了未来 {days} 天里 {len(cands)} 个工作日 × 1~{y_max} 个持有天数 = {combos} 个组合，"
                 f"其中 {usable} 个有 ≥{min_n} 年可用样本；排序＝**中位数** → 样本是否够 5 年 → 胜率 → 样本年数"
                 "（不按均值排，也不让签档位压过中位数：一次暴涨就能把均值拉爆，例如中文在线 2015 年单年 +318%、"
                 "均值 +39% 而中位数只有 +8.3%；「最大单年」「最小单年」两列并排看，能直接看出均值是被哪一年带偏的）。"
                 "候选日只跳过了周末，没扣法定节假日（春节/国庆前后实际交易日会差几天，"
                 "锚点平均偏移能看出这件事）；每个组合仍是历史频率，不是预测，"
                 "而且这是从上百个组合里挑出来的最优值，本身带选择性偏差。"),
    }


# ------------------------------------------------- 抽签准确率：留一验证（按年 / 按月）
# 「验证一个签准不准」不能拿同一批样本既当尺子又当被测对象，所以这里用留一法（leave-one-out）：
# 对每一条样本（某只票、某年某月的窗口），用**除了它以外**的同票同月日样本算签，再看这一条算不算兑现。
# 这样每条样本都有一条「事前可得」的签，命中与否才是真的可检验，而不是自己验自己。

_MDAYS = (31, 29, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31)


def _clamp_day(month: int, day: int) -> int:
    """2 月 31 日这类不存在的日期夹到该月最后一天，否则那个月会整月没有锚点。"""
    return max(1, min(int(day), _MDAYS[max(1, min(month, 12)) - 1]))


def anchors_multi(df: pd.DataFrame, day: int, months: list[int],
                  tol_days: int = 7) -> dict[int, dict[int, int]]:
    """一次遍历取出「多个月份 × 每年最接近该月 day 的交易日」，返回 {month: {year: idx}}。

    同月内比较日期差，所以 12-31 不会被 01-01 抢走；day 超月长时按该月月末算。
    """
    want = sorted(set(months))
    clamp = {m: _clamp_day(m, day) for m in want}
    best: dict[int, dict[int, tuple[int, int]]] = {m: {} for m in want}
    for i, ds in enumerate(df["date"].astype(str).tolist()):
        if len(ds) < 10:
            continue
        try:
            y, m, d = int(ds[0:4]), int(ds[5:7]), int(ds[8:10])
        except ValueError:
            continue
        cd = clamp.get(m)
        if cd is None:
            continue
        gap = abs(d - cd)
        if gap > tol_days:
            continue
        cur = best[m].get(y)
        if cur is None or gap < cur[0]:
            best[m][y] = (gap, i)
    return {m: {y: idx for y, (gap, idx) in bk.items()} for m, bk in best.items()}


def md_samples(df: pd.DataFrame, x: int, y: int, anchors: dict[int, int],
               max_bar_gap: int = 12) -> list[dict]:
    """按指定锚点取样本（与 seasonal_stats 的 rows 同一套窗口/停牌/边界检查）。"""
    if df is None or len(df) < x + y + 6:
        return []
    d = df.sort_values("date").reset_index(drop=True)
    dates = d["date"].astype(str).tolist()
    close = pd.to_numeric(d["close"], errors="coerce")
    out: list[dict] = []
    for yr in sorted(anchors):
        i = anchors[yr]
        b, s = i - x, i + y
        if b < 0 or s >= len(d):
            continue
        try:
            wd = [datetime.strptime(dates[k], "%Y-%m-%d") for k in range(b, s + 1)]
        except ValueError:
            continue
        if max((wd[k + 1] - wd[k]).days for k in range(len(wd) - 1)) > max_bar_gap:
            continue
        c0, c2 = float(close[b]), float(close[s])
        if not (c0 and c2):
            continue
        out.append({"year": yr, "anchor": dates[i], "buy_date": dates[b], "sell_date": dates[s],
                    "hold": round(_pct(c2, c0), 2)})
    return out


def accuracy_scan(frames: dict, x: int, y: int, day: int, months: list[int] | None = None,
                  group: str = "year", min_n: int = 3, tol_days: int = 7,
                  max_bar_gap: int = 12) -> dict:
    """按抽签规格对账：每条样本的签只用**该年之前**的同票同月样本算（walk-forward，不看未来、不含当年），
    再与当年实际签对账。

    命中口径与页面上的「今年实际签 / 兑现率」完全一致：`hit["all"]` = 方向对 或 实际 ≥ 历史均值。
    分组：
    - `year`        → 按年份（months 只用当前 md 的月）跨股票汇总
    - `month`       → 按月份（扫 1~12 月）跨股票汇总
    - `stock_year`  → **按股票 × 年份** 矩阵：只扫抽签规格那一个月，每格 = 该年那一次抽签是否兑现（n=1）
    - `stock_month` → **按股票 × 月份** 矩阵：扫 1~12 月，每格 = 该票该月跨年的命中率
    """
    group = str(group or "year").lower()
    axis = None                     # 矩阵模式下的列维度：year / month
    if group.startswith("stock"):
        axis = "month" if group.endswith("month") else "year"
        if axis == "month":
            months = list(range(1, 13))  # 「这票这个月准不准」必须把 12 个月都扫一遍
        # stock_year 保持调用方传进来的「抽签规格那个月」：每格就是那一年那一次抽签
    months = [int(m) for m in (months or range(1, 13))]
    months = [m for m in months if 1 <= m <= 12]
    judged: list[dict] = []
    thin = 0          # 样本不够（该年之前不足 3 年）而无法判定的条目数
    for code, df in frames.items():
        if df is None or len(df) < x + y + 6:
            continue
        d = df.sort_values("date").reset_index(drop=True)
        anc = anchors_multi(d, day, months, tol_days)
        for m in months:
            arr = md_samples(d, x, y, anc.get(m, {}), max_bar_gap)
            if len(arr) < 2:
                continue
            for k, a in enumerate(arr):
                past = [b["hold"] for b in arr[:k]]   # 只用更早年份：历史签不含当年、也不看未来
                n = len(past)
                if n < min_n:
                    thin += 1
                    continue
                avg = sum(past) / n
                wr = sum(1 for v in past if v > 0) / n
                hist = sign_of(n, avg, wr)
                if hist.get("key") == "na":
                    thin += 1
                    continue
                act = sign_of_actual(a["hold"])
                hit = hit_of(hist, act, a["hold"], avg)
                judged.append({"code": code, "year": a["year"], "month": m,
                               "hold": a["hold"], "pred": round(avg, 2),
                               "sign": hist["label"], "actual": act["label"], "hit": hit})

    def _agg(rows: list[dict]) -> dict | None:
        n = len(rows)
        if not n:
            return None
        hs = [r["hold"] for r in rows]
        srt = sorted(hs)
        med = srt[n // 2] if n % 2 else (srt[n // 2 - 1] + srt[n // 2]) / 2
        bi = max(rows, key=lambda r: r["hold"])
        wi = min(rows, key=lambda r: r["hold"])
        bi = max(rows, key=lambda r: r["hold"])
        wi = min(rows, key=lambda r: r["hold"])
        agg = {"n": n,
               "hit": sum(1 for r in rows if r["hit"]["all"]),
               "dir": sum(1 for r in rows if r["hit"]["dir"]),
               "beat_only": sum(1 for r in rows if r["hit"]["beat"] and not r["hit"]["dir"]),
               "same": sum(1 for r in rows if r["hit"]["same"]),
               "avg_ret": round(sum(hs) / n, 2),
               "median_ret": round(med, 2),
               "avg_pred": round(sum(r["pred"] for r in rows) / n, 2),
               "best": {"ret": bi["hold"], "who": f"{bi['code']} {bi['year']}"},
               "worst": {"ret": wi["hold"], "who": f"{wi['code']} {wi['year']}"}}
        if n == 1:
            # 只有一条样本（按股票 × 年时每格就是那一年那一次抽签）：
            # 把这一条的签 / 实际签 / 两条命中通道单独带出去，前端才能显示 ✓ / ✓优于预测 / ✗
            r0 = rows[0]
            agg["one"] = {"sign": r0["sign"], "actual": r0["actual"],
                          "hold": r0["hold"], "pred": r0["pred"],
                          "dir": bool(r0["hit"]["dir"]), "beat": bool(r0["hit"]["beat"]),
                          "same": bool(r0["hit"]["same"]), "hit": bool(r0["hit"]["all"]),
                          "year": r0["year"], "month": r0["month"]}
        return agg

    buckets: dict = {}
    for r in judged:
        buckets.setdefault(r["year"] if group == "year" else r["month"], []).append(r)
    out: list[dict] = []
    for k in sorted(buckets):
        a = _agg(buckets[k])
        if not a:
            continue
        a["rate"] = round(a["hit"] / a["n"] * 100, 1)
        a["key"] = str(k)
        a["label"] = (f"{k} 年" if group == "year" else f"{k} 月")
        a["thin"] = a["n"] < 5
        out.append(a)

    tot = _agg(judged)
    if tot:
        tot["rate"] = round(tot["hit"] / tot["n"] * 100, 1)

    if axis:
        # ---- 按股票 × 年 / 月 的矩阵：行＝票，列＝年份或月份，右侧给该票的整体准确率
        cols: list = sorted({(r["year"] if axis == "year" else r["month"]) for r in judged})
        per_code: dict = {}
        for r in judged:
            per_code.setdefault(r["code"], []).append(r)
        rows: list[dict] = []
        for code in per_code:
            rs = per_code[code]
            t = _agg(rs)
            if not t:
                continue
            t["rate"] = round(t["hit"] / t["n"] * 100, 1)
            # 该票在"每个格子"里的表现：按年看每年 12 个月，按月看每月跨年
            buckets_rs: dict = {}
            for r in rs:
                buckets_rs.setdefault(r["year"] if axis == "year" else r["month"], []).append(r)
            cells = {}
            for k, sub in buckets_rs.items():
                a = _agg(sub)
                if a:
                    a["rate"] = round(a["hit"] / a["n"] * 100, 1)
                    cells[str(k)] = a
            rows.append({"code": code, "total": t, "cells": cells})
        # 默认按「该票整体准确率」降序；样本 < 5 的票一律沉底（1/1 命中 = 100% 说明不了什么）
        rows.sort(key=lambda r: (r["total"]["n"] < 5, -r["total"]["rate"], -r["total"]["n"]))
        return {"ok": bool(judged), "group": group, "axis": axis,
                "cols": [str(c) for c in cols], "rows": rows, "total": tot,
                "x": x, "y": y, "day": day, "months": months, "skipped": thin,
                "note": (f"按抽签规格对账：每条样本的历史签只用<b>该年之前</b>（同票、同月日）的样本算，"
                         f"再拿当年实际签对账 —— 与自选股抽签卡「今年实际签 / 兑现率」同一口径，"
                         f"既不含当年、也不看未来。矩阵是<b>行＝股票、列＝"
                         f"{'年份' if axis == 'year' else '月份'}</b>，"
                         + ("每格＝<b>该年那一次抽签是否兑现</b>（✓ / ✗，样本就是 1 条）。"
                            if axis == "year" else
                            "每格＝该票这一月<b>跨年</b>的命中率。")
                         + f"最右是这只票的整体准确率，默认按它降序 —— 一行看完就知道"
                         f"「这只票的签在哪个{'年份' if axis == 'year' else '月份'}靠谱、整体靠不靠谱」。"
                         f"命中＝方向对 或 实际 ≥ 历史均值。最早的 {min_n} 年因「之前样本不足」判不了，显示 —。"
                         f"某一年整列消失＝那一年全池都没有可用窗口（本地 K 线缺口 / 停牌），不是 0 命中。")}
    return {"ok": bool(judged), "group": ("year" if group == "year" else "month"),
            "x": x, "y": y, "day": day, "months": months,
            "buckets": out, "total": tot, "skipped": thin,
            "note": (f"留一验证：每只票在同一月日内部做 leave-one-out（用除它以外的 "
                     f"{min_n}+ 年样本算签，再看这一年的实际收益算不算兑现），"
                     f"命中＝方向对 或 实际 ≥ 其余样本的均值（与「今年兑现率」同一口径）。"
                     f"样本 &lt; {min_n + 1} 年、或留一后不足 {min_n} 年的组合判不了，已跳过 "
                     f"{thin} 条。默认按准确率排序，样本 &lt; 5 的分组沉底（1/1 命中 = 100% 不说明问题）。")}
