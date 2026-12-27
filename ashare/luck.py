"""批量「好运股」：对整池逐只跑「抽签」同口径，按历史中位数排行。

为什么要单独一个模块
------------------
自选股抽签（`seasonal.seasonal_stats`）一只一只算没问题，但要跑 5000 只时，
瓶颈不在算法而在 **IO**：`_local_df()` 走的是 `pd.read_csv` 全量十列，
每只 30~60ms，5000 只光读盘就要三五分钟。

这里只做两件事，都不改统计口径：

1. 只读 `date` / `close` 两列（seasonal 也只用到这两列），单只降到 5~10ms；
2. 把 seasonal_stats 的输出裁成排行需要的字段（`rows` 明细不往响应里塞，
   否则 5000 只 × 20 年明细能把 JSON 撑到几十 MB）。

统计口径、停牌过滤、当年排除、签档阈值，全部原样来自 `seasonal.seasonal_stats`
与 `seasonal.sign_of` —— 所以这里排出来的名次，与在自选股页一只只抽的结果对得上。
"""

import pandas as pd

from ashare import seasonal as sea

# 排行口径：全部以「样本够不够 min_years」为第一优先级，样本薄的一律沉底
SORTS = {
    "median": "中位数（默认）", "avg": "平均收益", "win": "胜率",
    "best": "最强单年", "worst": "最弱单年（跌最惨在前）",
    "n": "样本年数（历史最长）", "sign": "签档",
}


def read_close(path: str):
    """只读 date/close 两列，返回按日期升序的 DataFrame；失败返回 None。"""
    try:
        df = pd.read_csv(path, usecols=["date", "close"], dtype={"date": str})
    except Exception:  # noqa: BLE001
        # 列名异常（老文件 / 表头不同）时退回全量读，再裁两列，别直接放弃这只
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


def analyze(df, month: int, day: int, x: int, y: int, this_year: int | None) -> dict:
    """一只票跑一遍抽签；返回精简后的行（不含逐年明细）。"""
    r = sea.seasonal_stats(df, month, day, x, y, this_year=this_year)
    if not r.get("ok"):
        return {"ok": False, "msg": r.get("msg") or "算不了", "live": r.get("live")}
    best, worst = r.get("best") or {}, r.get("worst") or {}
    sign = r.get("sign") or {}
    live = r.get("live") or {}
    return {
        "ok": True,
        "n": r["n"], "median_hold": r["median_hold"], "avg_hold": r["avg_hold"],
        "win_rate": r["win_rate"], "up_years": r["up_years"], "down_years": r["down_years"],
        "avg_seg1": r["avg_seg1"], "avg_seg2": r["avg_seg2"],
        "best_year": best.get("year"), "best_hold": best.get("hold"),
        "worst_year": worst.get("year"), "worst_hold": worst.get("hold"),
        "sign_key": sign.get("key"), "sign_label": sign.get("label"),
        "sign_tone": sign.get("tone"), "sign_rank": sign.get("rank"),
        "warn": sign.get("warn") or "",
        "year_from": (r.get("rows") or [{}])[0].get("year"),
        "year_to": (r.get("rows") or [{}])[-1].get("year"),
        "gap_skip": len(r.get("gap_skip") or []),
        "live_so_far": live.get("so_far"), "live_bars": live.get("bars_done"),
        "live_need": live.get("bars_need"),
    }


def is_good(r: dict, min_years: int = 5, min_win: float = 50.0) -> bool:
    """「好运股」的判定：样本够、历史中位数 > 0、胜率过关。

    三个条件同时成立才算好运 —— 只看中位数会把「一年暴涨、其余全亏」的票拉上来，
    只看胜率又会放过「小赚很多次、一次亏光」的票。
    """
    if not r.get("ok"):
        return False
    return (r.get("n", 0) >= min_years
            and (r.get("median_hold") or 0) > 0
            and (r.get("win_rate") or 0) >= min_win)


def rank(rows: list, sort: str = "median", min_years: int = 5) -> list:
    """排序：样本够的在前，再按所选口径；同分用中位数兜底。"""
    key = sort if sort in SORTS else "median"

    def k(r):
        thin = 1 if (r.get("n", 0) < min_years) else 0
        med = -(r.get("median_hold") or -999)
        if key == "avg":
            return (thin, -(r.get("avg_hold") or -999), med)
        if key == "win":
            return (thin, -(r.get("win_rate") or -999), med)
        if key == "best":
            return (thin, -(r.get("best_hold") if r.get("best_hold") is not None else -999), med)
        if key == "worst":          # 跌最惨在前：worst_hold 越小越靠前
            return (thin, (r.get("worst_hold") if r.get("worst_hold") is not None else 999), med)
        if key == "n":
            return (thin, -(r.get("n") or 0), med)
        if key == "sign":
            return (thin, -(r.get("sign_rank") or 0), med)
        return (thin, med, -(r.get("win_rate") or -999), -(r.get("avg_hold") or -999))

    goods, bads = [], []
    for r in rows:
        (goods if r.get("ok") else bads).append(r)
    goods.sort(key=k)
    return goods + bads
