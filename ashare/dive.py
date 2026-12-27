"""连跌后反弹：连续 x 天下跌之后，紧接 y 天的涨跌幅。

统计口径
--------
1. 信号（锚点）= 某个交易日 D，且 D 之前 **连续 x 个交易日**每天都在跌
   （严格口径：close 逐日下降，不看幅度）。D 本身就是第 x 个下跌日。
2. 累计跌幅门槛：这 x 天的总跌幅（close[D-x] → close[D]）必须 **超过 min_drop%**。
   min_drop=0 表示不筛（只要连跌就算信号）。这就是「前 x 天连跌且总跌超 n%」。
3. 买入 = D 收盘；卖出 = D 之后第 y 个交易日收盘。
   收益 = close[D+y] / close[D] - 1。y 必须 ≥ 1（y=0 是当天买当天卖，恒等于 0）。
4. 只统计卖出日已经在数据里的信号，不会拿「还没走完的窗口」充数。
5. **不重叠（no_overlap，默认开）**：一条信号占用的天数 = [D-x, D+y]，即
   「连跌的 x 天 + 持有的 y 天」。这个区间内的任何一天都不再参与后续信号，
   下一条信号的连跌窗口必须从上一条的卖出日之后才开始（D' - x > D + y）。
   不开不重叠时，同一段下跌会连续产生多个锚点（D、D+1 都可能满足 x 连跌），
   样本高度自相关 —— 数据里只有 10 次真实下跌，却能数出 30 条「信号」，
   胜率、中位数都被同一波行情重复加权。这也是「不能只看到反弹」的关键：
   重叠样本会把「一波跌完继续跌」摊薄成很多条看似反弹的样本。
   被跳过的候选数记在 `overlap_skip`。

为什么和「好运股」不同
--------------------
好运股看的是「固定月日」（同历窗口，一年一个样本）；这里是「事件驱动」——
不挑日子，任何一天出现 x 连跌都算一次样本，所以样本量大得多（一只票几十年
能有几十上百次），可以看中位数、胜率这种分布特征，而不是一年一个点。

为什么只读 date/close
--------------------
和 luck.py 一样：全池 5000 只，瓶颈在 IO 不在算法。只读两列单只约 2ms。

为什么要做停牌过滤
----------------
A 股停牌复牌后第一个交易日经常是巨幅跳空，这些「假信号」会把平均收益拉歪。
所以信号窗口（D 前 x 天 + D 到 D+y）里只要有一处相邻 K 线间隔超过 gap_days，
这条信号整条作废（与 seasonal 的 12 天阈值一致），作废条数记在 gap_skip 里。
"""

import numpy as np
import pandas as pd

# 排序口径：样本太薄的票沉底是第一位
SORTS = {
    "median": "中位数（默认）", "avg": "平均涨跌", "win": "胜率",
    "best": "最好一次", "worst": "最差一次（跌最惨在前）",
    "n": "信号次数（历史最多）", "drop": "连跌累计（跌得最狠在前）",
}


def read_close(path: str):
    """只读 date/close 两列，按日期升序；失败返回 None。"""
    try:
        df = pd.read_csv(path, usecols=["date", "close"], dtype={"date": str})
    except Exception:  # noqa: BLE001
        try:
            df = pd.read_csv(path, dtype={"date": str})
            if "date" not in df.columns or "close" not in df.columns:
                return None
            df = df[["date", "close"]]
        except Exception:  # noqa: BLE001
            return None
    if df is None or df.empty:
        return None
    df["date"] = df["date"].astype(str)
    return df.sort_values("date").reset_index(drop=True)


def analyze(df, x: int, y: int, start: str | None = None, end: str | None = None,
            gap_days: int = 12, min_drop: float = 0.0,
            no_overlap: bool = False) -> dict:
    """一只票跑一遍「x 连跌 + 累计跌超 min_drop% → 后 y 天」，返回精简统计。"""
    if df is None or df.empty:
        return {"ok": False, "msg": "本地缓存读不出来"}
    d = df["date"].astype(str).to_numpy()
    c = pd.to_numeric(df["close"], errors="coerce").to_numpy(dtype="float64")
    m = np.isfinite(c) & (c > 0)
    if m.sum() < x + y + 2:
        return {"ok": False, "msg": f"有效收盘价不足（要至少 {x + y + 2} 根）"}
    d, c = d[m], c[m]
    n = int(c.size)

    ret = c[1:] / c[:-1] - 1.0            # ret[k]：第 k+1 根相对第 k 根
    neg = ret < 0                         # neg[k]：第 k+1 根收跌
    cs = np.concatenate(([0], np.cumsum(neg)))   # cs[i] = neg[0..i-1] 的个数

    # 锚点 i：neg[i-x .. i-1] 全为 True（即 i 之前连续 x 天在跌）
    ii = np.arange(x, n)                  # 锚点索引范围
    if ii.size == 0:
        return {"ok": False, "msg": f"历史不够 {x + 1} 个交易日"}
    cnt = cs[ii] - cs[ii - x]
    sig = ii[cnt == x]
    # 卖出日必须已存在
    sig = sig[sig + y <= n - 1]
    if sig.size == 0:
        return {"ok": False, "msg": f"从没出现过连续 {x} 天下跌（或之后不足 {y} 天）"}

    # 停牌/缺口过滤：检查 [i-x, i+y] 区间内的相邻间隔
    try:
        dt = pd.to_datetime(pd.Series(d), errors="coerce").to_numpy()
        gapflag = (np.diff(dt).astype("timedelta64[D]").astype(int) > gap_days).astype(np.int64)
        cg = np.concatenate(([0], np.cumsum(gapflag)))
        bad = (cg[sig + y] - cg[sig - x]) > 0
        gap_skip = int(bad.sum())
        sig = sig[~bad]
    except Exception:  # noqa: BLE001
        gap_skip = 0

    # 区间只看信号日（卖出可以超出区间，否则近期的信号全被砍掉）
    if start:
        sig = sig[d[sig] >= str(start)]
    if end:
        sig = sig[d[sig] <= str(end)]
    if sig.size == 0:
        return {"ok": False, "msg": "区间内没有符合条件的信号", "gap_skip": gap_skip}

    buy = c[sig]
    drop = (buy / c[sig - x] - 1.0) * 100.0      # 这 x 天累计（负数）

    # 累计跌幅门槛：只要「跌超过 min_drop%」的形态（min_drop=0 不筛）
    drop_skip = 0
    if min_drop > 0:
        keep = (-drop) > float(min_drop)
        drop_skip = int((~keep).sum())
        sig, buy, drop = sig[keep], buy[keep], drop[keep]
        if sig.size == 0:
            return {"ok": False, "gap_skip": gap_skip, "drop_skip": drop_skip,
                    "msg": f"没有「{x} 连跌且累计跌超 {min_drop:g}%」的信号"}

    # 不重叠采样：一条信号占用 [D-x, D+y]，其间任何一天不再参与后续信号。
    # 只对「真正会被统计」的候选去重叠 —— 被 n% 门槛或区间筛掉的候选本来就不占天数。
    overlap_skip = 0
    if no_overlap and sig.size > 1:
        keep_k: list[int] = []
        last_end = -(10 ** 9)
        for k in range(sig.size):
            if int(sig[k]) - x > last_end:
                keep_k.append(k)
                last_end = int(sig[k]) + y
        overlap_skip = int(sig.size - len(keep_k))
        if keep_k:
            kk = np.asarray(keep_k, dtype=np.int64)
            sig, buy, drop = sig[kk], buy[kk], drop[kk]
        if sig.size == 0:
            return {"ok": False, "gap_skip": gap_skip, "drop_skip": drop_skip,
                    "overlap_skip": overlap_skip, "no_overlap": no_overlap,
                    "msg": "不重叠后一个信号都不剩"}

    sell = c[sig + y]
    hold = (sell / buy - 1.0) * 100.0

    best_k = int(hold.argmax())
    worst_k = int(hold.argmin())
    down_n = int((hold < 0).sum())
    deep_down_n = int((hold <= -3.0).sum())
    flat_n = int((np.abs(hold) < 1.0).sum())
    return {
        "ok": True,
        "n": int(sig.size),
        "median_hold": round(float(np.median(hold)), 2),
        "avg_hold": round(float(hold.mean()), 2),
        "win_rate": round(float((hold > 0).mean() * 100.0), 2),
        "down_n": down_n, "deep_down_n": deep_down_n, "flat_n": flat_n,
        "down_rate": round(down_n / sig.size * 100.0, 2),
        "deep_down_rate": round(deep_down_n / sig.size * 100.0, 2),
        "best_hold": round(float(hold.max()), 2), "best_date": str(d[sig[best_k]]),
        "worst_hold": round(float(hold.min()), 2), "worst_date": str(d[sig[worst_k]]),
        "avg_drop": round(float(drop.mean()), 2),
        "med_drop": round(float(np.median(drop)), 2),
        "sig_from": str(d[sig[0]]), "sig_to": str(d[sig[-1]]),
        "last_date": str(d[sig[-1]]),
        "last_hold": round(float(hold[-1]), 2),
        "gap_skip": gap_skip,
        "drop_skip": drop_skip,
        "overlap_skip": overlap_skip,
        "no_overlap": bool(no_overlap),
        "min_drop": min_drop,
        "x": x, "y": y,
        # 明细里只留每次收益，供全池汇总算基准中位数用（不在响应里返回）
        "_holds": hold.tolist(),
    }


def rank(rows: list, sort: str = "median", min_hits: int = 20) -> list:
    """排序：信号次数够的在前，再按所选口径；同分用中位数兜底。"""
    key = sort if sort in SORTS else "median"

    def k(r):
        thin = 1 if (r.get("n", 0) < min_hits) else 0
        med = -(r.get("median_hold") if r.get("median_hold") is not None else -999)
        if key == "avg":
            return (thin, -(r.get("avg_hold") or -999), med)
        if key == "win":
            return (thin, -(r.get("win_rate") or -999), med)
        if key == "best":
            return (thin, -(r.get("best_hold") or -999), med)
        if key == "worst":       # 跌最惨在前：worst_hold 越小越靠前
            return (thin, (r.get("worst_hold") if r.get("worst_hold") is not None else 999), med)
        if key == "n":
            return (thin, -(r.get("n") or 0), med)
        if key == "drop":        # 连跌累计跌得越狠（越负）越靠前
            return (thin, (r.get("avg_drop") if r.get("avg_drop") is not None else 999), med)
        return (thin, med, -(r.get("win_rate") or -999), -(r.get("avg_hold") or -999))

    goods, bads = [], []
    for r in rows:
        (goods if r.get("ok") else bads).append(r)
    goods.sort(key=k)
    return goods + bads
