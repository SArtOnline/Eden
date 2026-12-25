"""近高点 / 远离底部：区间末价格相对「区间最高 / 最低」的位置。

口径（前复权日线，全部用收盘价，与回测、跌幅排行一致，无未来函数）：
1. **距高点跌幅 dd%** = (区间最高收盘 − 末日收盘) ÷ 区间最高收盘 × 100。
   正数表示「从最高点回落了多少」，0 表示末日就是区间最高收盘（创新高）。
2. **距低点涨幅 rise%** = (末日收盘 − 区间最低收盘) ÷ 区间最低收盘 × 100。
   0 表示末日就是区间最低收盘（创新低）。
3. **区间位置 pos%** = (末 − 低) ÷ (高 − 低) × 100，0 = 趴在最低，100 = 站在最高。
   高 = 低（整段一个价）时记 0，不假装 50。
4. **区间涨跌 ret%** = 末 ÷ 首 − 1，从区间第一天拿到今天的结果，跟账户对得上。
5. **距高点天数 / 距低点天数** = 极值日之后过了几个交易日；用来判断「刚创新高」还是
   「高点在半年前」——同样是 dd=3%，前者是顺手买，后者是半年前那波的回抽。

筛选（或）：`dd <= down_pct` **或** `rise >= up_pct`，两条都给 0 就等价于不过滤。
两条一起命中说明区间很窄（高点和低点离得近），也照实放进榜里，靠 pos% 区分。
"""
from __future__ import annotations


def analyze(df) -> dict:
    """df 需含 date / close。返回该标的区间末相对高低点的位置指标。"""
    dates = [str(x) for x in df["date"].tolist()]
    close = [float(x) for x in df["close"].tolist()]
    n = len(close)
    if n < 2:
        raise ValueError("样本不足")

    hi = max(close)
    lo = min(close)
    hi_i = close.index(hi)
    lo_i = close.index(lo)
    last = close[-1]

    dd = (hi - last) / hi * 100 if hi > 0 else 0.0
    rise = (last - lo) / lo * 100 if lo > 0 else 0.0
    pos = (last - lo) / (hi - lo) * 100 if hi > lo else 0.0
    ret = (last / close[0] - 1) * 100 if close[0] > 0 else 0.0

    return {
        "days": n - 1,
        "last": round(last, 2),
        "high": round(hi, 2), "high_date": dates[hi_i],
        "low": round(lo, 2), "low_date": dates[lo_i],
        "dd": round(dd, 2),
        "rise": round(rise, 2),
        "pos": round(pos, 2),
        "ret": round(ret, 2),
        "days_since_high": (n - 1) - hi_i,
        "days_since_low": (n - 1) - lo_i,
        "start": dates[0], "end": dates[-1],
    }


def passes(r: dict, up_pct: float = 0.0, down_pct: float = 0.0) -> bool:
    """收盘价在「距高点跌幅 ≤ down_pct」或「距低点涨幅 ≥ up_pct」任一条上就留。"""
    up = abs(float(up_pct or 0))
    dn = abs(float(down_pct or 0))
    if up <= 0 and dn <= 0:
        return True
    ok_dd = dn > 0 and r.get("dd", 0.0) <= dn + 1e-9
    ok_rise = up > 0 and r.get("rise", 0.0) >= up - 1e-9
    return bool(ok_dd or ok_rise)


# 排序键：方向不同，统一在这里声明，前端下拉与后端校验共用一份口径
#   dd / days_since_high  —— 越小越靠前（离高点越近）
#   rise / pos / ret / last —— 越大越靠前
SORT_KEYS = {
    "dd": "asc", "days_since_high": "asc",
    "rise": "desc", "pos": "desc", "ret": "desc", "last": "desc",
}


def sort_rows(rows: list[dict], key: str = "rise") -> list[dict]:
    k = key if key in SORT_KEYS else "rise"
    rev = SORT_KEYS[k] == "desc"
    return sorted(rows, key=lambda r: (r.get(k) if r.get(k) is not None else 0), reverse=rev)
