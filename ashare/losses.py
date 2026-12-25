"""跌幅排行：区间内「跌得最惨」的标的。

口径（前复权日线，只用收盘价与当日 OHLC，无未来函数）：
1. **区间跌幅 ret%** = 末日收盘 ÷ 首日收盘 − 1。这是"从头拿到尾亏多少"，默认排序键，
   也是唯一跟你的账户盈亏直接对得上的数。
2. **最大回撤 max_dd%** = 收盘价从区间内某个高点到其后某个低点的最大回落，
   同时给峰值日 / 谷底日 / 中间隔了几个交易日（dd_days）。
   `ret` 只看首尾两点，`max_dd` 看的是"中途最痛的那一刀"，两者会差很多：
   先腰斩再反弹回来的票 ret 可能是正的，但 max_dd 是 −60%。
3. **最惨单日 worst_day%**（含日期），**最惨一周 worst_week5%** = 任意连续 5 个交易日的累计跌幅
   （含日期，取区间内最差的那一段）。单日看的是断头铡，5 日看的是连续阴跌。
4. **最长连跌 max_consec_down 天**，及该段从起点到终点的累计跌幅 consec_down_chg%。
5. **下跌日占比 down_ratio%**：收盘低于前收的天数 ÷ 有前收的天数——阴跌型标的这个值高，
   暴跌型标的这个值未必高，两者要分开看。
6. **当前距高点 cur_dd%** = 末日收盘 ÷ 区间最高收盘 − 1，表示"现在还在坑里多深"；
   与 max_dd 不同，它只算到区间末，没走完的坑不算反弹。

筛选：min_drop% 只保留区间跌幅 ≥ 该值的标的（例如填 30 就只看跌超 30% 的），0 表示不过滤。
区间跨度相同、阈值相同，榜单横向可比；换区间整张榜会变。
"""
from __future__ import annotations


def analyze(df, min_drop: float = 0.0) -> dict:
    """df 需含 date / close。返回该标的一段区间的"惨况"指标。"""
    dates = [str(x) for x in df["date"].tolist()]
    close = [float(x) for x in df["close"].tolist()]
    n = len(close)
    if n < 2:
        raise ValueError("样本不足 30 个交易日")

    ret = (close[-1] / close[0] - 1) * 100 if close[0] > 0 else 0.0

    # 最大回撤：一遍扫描维护「到此为止的最高收盘」，谷底必须晚于峰值
    peak_i = 0
    best_peak, best_trough, best_dd = 0, 0, 0.0
    for i in range(n):
        if close[i] > close[peak_i]:
            peak_i = i
        if close[peak_i] > 0:
            dd = (close[i] / close[peak_i] - 1) * 100
            if dd < best_dd:
                best_dd, best_peak, best_trough = dd, peak_i, i

    dd_peak_date = dates[best_peak] if best_dd < 0 else ""
    dd_trough_date = dates[best_trough] if best_dd < 0 else ""
    dd_days = (best_trough - best_peak) if best_dd < 0 else 0

    # 单日 / 5 日累计
    worst_day, worst_day_date = 0.0, ""
    for i in range(1, n):
        if close[i - 1] <= 0:
            continue
        chg = (close[i] / close[i - 1] - 1) * 100
        if chg < worst_day:
            worst_day, worst_day_date = chg, dates[i]

    worst_w5, worst_w5_date = 0.0, ""
    for i in range(5, n):
        if close[i - 5] <= 0:
            continue
        r = (close[i] / close[i - 5] - 1) * 100
        if r < worst_w5:
            worst_w5, worst_w5_date = r, dates[i]

    # 下跌日占比与最长连跌
    down_days = total_days = 0
    run = best_run = 0
    run_start = best_run_start = best_run_end = 0
    for i in range(1, n):
        if close[i - 1] <= 0:
            continue
        total_days += 1
        if close[i] < close[i - 1]:
            down_days += 1
            if run == 0:
                run_start = i - 1
            run += 1
            if run > best_run:
                best_run, best_run_start, best_run_end = run, run_start, i
        else:
            run = 0
    consec_chg = 0.0
    if best_run and close[best_run_start] > 0:
        consec_chg = (close[best_run_end] / close[best_run_start] - 1) * 100

    hi = max(close)
    hi_i = close.index(hi) if hi > 0 else 0
    lo = min(close)
    lo_i = close.index(lo)

    return {
        "days": n - 1,
        "ret": round(ret, 2),
        "max_dd": round(best_dd, 2),
        "dd_peak_date": dd_peak_date,
        "dd_trough_date": dd_trough_date,
        "dd_days": dd_days,
        "worst_day": round(worst_day, 2),
        "worst_day_date": worst_day_date,
        "worst_week5": round(worst_w5, 2),
        "worst_week5_date": worst_w5_date,
        "max_consec_down": best_run,
        "consec_down_chg": round(consec_chg, 2),
        "down_ratio": round(down_days / total_days * 100, 2) if total_days else 0.0,
        "cur_dd": round((close[-1] / hi - 1) * 100, 2) if hi > 0 else 0.0,
        "high": round(hi, 2), "high_date": dates[hi_i],
        "low": round(lo, 2), "low_date": dates[lo_i],
        "last": round(close[-1], 2),
        "start": dates[0], "end": dates[-1],
        "min_drop": min_drop,
    }


def passes(r: dict, min_drop: float) -> bool:
    """筛选：区间跌幅（负数）不高于 −min_drop。"""
    if not min_drop or min_drop <= 0:
        return True
    return r.get("ret", 0.0) <= -abs(min_drop)
