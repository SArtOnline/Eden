"""连续上涨 / 连续下跌（连击）统计。

口径（全部只用收盘价，无未来函数）：
1. 单日方向：close[t] > close[t-1] 记为涨，< 记为跌，相等记为平。
   「连续上涨」按字面口径：中间出现一天不涨（跌或平）就断，平盘既不延长也不合并。
2. 一段 = 方向相同的连续若干天。段长 = 段内交易日数（= 涨跌次数）；
   段涨幅 = close[段末] / close[段初前一日] - 1，与 K 线涨跌幅同口径。
3. 区间内最后一段如果一直延续到区间最后一天，标记为「进行中」（还在走，未结束），
   它照样计入段数和连击分布，但界面上会单独提示，避免把半截当成完整一段。
4. 近期窗口：最近 N 个交易日（默认 60）内**出现过**的段（含跨窗口起点的那段，
   只按落在窗口内的天数计长），用来回答「最近连涨连跌是不是变多了」，与全区间口径分开统计。
"""
from __future__ import annotations

TRADING_DAYS_PER_YEAR = 244


def _sign(a: float, b: float) -> int:
    if b > a:
        return 1
    if b < a:
        return -1
    return 0


def runs_of(close: list[float]) -> list[dict]:
    """切出所有同向连续段。每项 {dir, start_idx, end_idx, days, gain}。"""
    n = len(close)
    runs: list[dict] = []
    i = 1
    while i < n:
        d = _sign(close[i - 1], close[i])
        if d == 0:                      # 平盘：既不开段也不延长
            i += 1
            continue
        j = i
        while j + 1 < n and _sign(close[j], close[j + 1]) == d:
            j += 1
        base = close[i - 1]
        runs.append({
            "dir": d,
            "start_idx": i - 1,         # 段起点（前一日收盘）
            "end_idx": j,
            "days": j - (i - 1),
            "gain": (close[j] / base - 1) * 100 if base else 0.0,
        })
        i = j + 1
    return runs


def _dist(runs: list[dict]) -> list[dict]:
    """连击长度分布：1 / 2 / 3 / 4 / 5+ 天各几次，占该方向段数的百分比。"""
    buckets = [(1, 1, "1天"), (2, 2, "2天"), (3, 3, "3天"), (4, 4, "4天"),
               (5, 10 ** 6, "5天+")]
    out = []
    for lo, hi, label in buckets:
        c = sum(1 for r in runs if lo <= r["days"] <= hi)
        out.append({"bucket": label, "count": c,
                    "pct": round(c / len(runs) * 100, 1) if runs else 0.0})
    return out


def _avg(vals: list[float], nd: int = 2):
    vals = [v for v in vals if v is not None]
    return round(sum(vals) / len(vals), nd) if vals else None


def analyze(df, recent_n: int = 60) -> dict:
    """对一只股票的日线 DataFrame 做连涨连跌统计。df 需含 date / close。"""
    dates = [str(x) for x in df["date"].tolist()]
    close = [float(x) for x in df["close"].tolist()]
    n = len(close)
    if n < 2:
        raise ValueError("样本不足 30 个交易日")

    runs = runs_of(close)
    for r in runs:
        r["start_date"] = dates[r["start_idx"]]
        r["end_date"] = dates[r["end_idx"]]
    for r in runs:
        r["gain"] = round(r["gain"], 2)

    ups = [r for r in runs if r["dir"] == 1]
    dns = [r for r in runs if r["dir"] == -1]

    up_days = sum(r["days"] for r in ups)
    down_days = sum(r["days"] for r in dns)
    chg_days = max(n - 1, 1)             # 参与比较的交易日数
    flat_days = chg_days - up_days - down_days
    years = n / TRADING_DAYS_PER_YEAR

    max_up = max(ups, key=lambda r: (r["days"], r["gain"])) if ups else None
    max_dn = max(dns, key=lambda r: (r["days"], -r["gain"])) if dns else None

    # 近期窗口
    recent_n = max(5, min(int(recent_n), chg_days))
    win_start = max(0, n - 1 - recent_n + 1)

    def _clip(r: dict) -> int:
        """段落在窗口内的天数（跨窗口起点的段只算窗口那部分）。"""
        return r["end_idx"] - max(r["start_idx"], win_start - 1)

    r_ups = [r for r in ups if r["end_idx"] >= win_start]
    r_dns = [r for r in dns if r["end_idx"] >= win_start]

    # 当前进行中的那段（最后一段的末日就是区间末日才算还在走）
    cur = None
    if runs and runs[-1]["end_idx"] == n - 1:
        last = runs[-1]
        cur = {"dir": last["dir"], "days": last["days"],
               "gain": last["gain"], "start_date": last["start_date"],
               "end_date": last["end_date"]}

    def _last(lst):
        if not lst:
            return None
        r = lst[-1]
        return {"start_date": r["start_date"], "end_date": r["end_date"],
                "days": r["days"], "gain": r["gain"],
                "ongoing": r["end_idx"] == n - 1}

    return {
        "days": n,
        "chg_days": chg_days,
        "up_days": up_days, "down_days": down_days, "flat_days": flat_days,
        "up_share": round(up_days / chg_days * 100, 2),
        "down_share": round(down_days / chg_days * 100, 2),
        "up_runs": len(ups), "down_runs": len(dns), "runs": len(runs),
        "runs_per_year": round(len(runs) / years, 1) if years else 0.0,
        "avg_up_len": _avg([r["days"] for r in ups], 2),
        "avg_down_len": _avg([r["days"] for r in dns], 2),
        "max_up_len": max_up["days"] if max_up else 0,
        "max_down_len": max_dn["days"] if max_dn else 0,
        "max_up_gain": round(max_up["gain"], 2) if max_up else None,
        "max_down_gain": round(max_dn["gain"], 2) if max_dn else None,
        "max_up_when": (f'{max_up["start_date"]}~{max_up["end_date"]}' if max_up else None),
        "max_down_when": (f'{max_dn["start_date"]}~{max_dn["end_date"]}' if max_dn else None),
        "avg_up_gain": _avg([r["gain"] for r in ups], 2),
        "avg_down_gain": _avg([r["gain"] for r in dns], 2),
        "dist_up": _dist(ups), "dist_down": _dist(dns),
        "recent_n": recent_n,
        "recent_start": dates[win_start],
        "recent_up_runs": len(r_ups), "recent_down_runs": len(r_dns),
        "recent_avg_up_len": _avg([_clip(r) for r in r_ups], 2),
        "recent_avg_down_len": _avg([_clip(r) for r in r_dns], 2),
        "recent_max_up_len": max([_clip(r) for r in r_ups], default=0),
        "recent_max_down_len": max([_clip(r) for r in r_dns], default=0),
        "recent_ret": round((close[-1] / close[win_start] - 1) * 100, 2),
        "cur": cur,
        "cur_days": (cur["days"] * cur["dir"]) if cur else 0,
        "cur_gain": cur["gain"] if cur else 0.0,
        "last_up": _last(ups), "last_down": _last(dns),
        "range_ret": round((close[-1] / close[0] - 1) * 100, 2),
        "last": round(close[-1], 2),
        "start": dates[0], "end": dates[-1],
        "series": runs,
    }
