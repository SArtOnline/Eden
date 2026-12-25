"""峰谷极值检测（ZigZag）：找出「上涨区间的极大值」和「下跌区间的极小值」。

口径（无未来函数，全部只用收盘价）：
1. 以收盘价为基准，反转幅度达到 p% 才算一段结束：
   - 上升段里，收盘价从段内最高点回落 ≥ p% 的那一天，确认该最高点为「峰」（上涨区间极大值）；
   - 下降段里，收盘价从段内最低点反弹 ≥ p% 的那一天，确认该最低点为「谷」（下跌区间极小值）。
2. 峰/谷的日期 = 段内真正取得极值的那一天；确认日 = 反转发生的那一天，确认日一定 ≥ 极值日。
   两者的平均差的含义是「事后多久才能确认」，这个滞后必须披露，否则就是隐性未来函数。
3. 区间末端还没反转够 p% 的那一段不确认、不计数（半截形态不算已实现）。
4. 振幅：峰相对前一个谷的涨幅、谷相对前一个峰的跌幅；序列第一个极值没有前一段，振幅记空。
"""
from __future__ import annotations

TRADING_DAYS_PER_YEAR = 244


def _mk(idx: int, price: float, kind: str, confirm_idx: int) -> dict:
    return {"idx": idx, "price": float(price), "kind": kind,
            "confirm_idx": int(confirm_idx), "amp": None}


def zigzag(close: list[float], pct: float = 5.0) -> tuple[list[dict], list[dict]]:
    """返回 (peaks, troughs)，每项 {idx, price, kind, confirm_idx, amp}。"""
    thr = float(pct) / 100.0
    n = len(close)
    peaks: list[dict] = []
    troughs: list[dict] = []
    if n < 2:
        return peaks, troughs

    trend = 0                      # 0 未定方向 / 1 上升段找峰 / -1 下降段找谷
    hi = lo = float(close[0])
    hi_i = lo_i = 0
    for i in range(1, n):
        c = float(close[i])
        if trend == 0:
            if c > hi:
                hi, hi_i = c, i
            if c < lo:
                lo, lo_i = c, i
            if hi > 0 and (hi - c) / hi >= thr:
                peaks.append(_mk(hi_i, hi, "peak", i))
                trend, lo, lo_i = -1, c, i
            elif lo > 0 and (c - lo) / lo >= thr:
                troughs.append(_mk(lo_i, lo, "trough", i))
                trend, hi, hi_i = 1, c, i
        elif trend == 1:
            if c > hi:
                hi, hi_i = c, i
            elif hi > 0 and (hi - c) / hi >= thr:
                peaks.append(_mk(hi_i, hi, "peak", i))
                trend, lo, lo_i = -1, c, i
        else:
            if c < lo:
                lo, lo_i = c, i
            elif lo > 0 and (c - lo) / lo >= thr:
                troughs.append(_mk(lo_i, lo, "trough", i))
                trend, hi, hi_i = 1, c, i
    return peaks, troughs


def _fill_legs(seq: list[dict]) -> None:
    """就地补 amp（这一段相对起点的走动幅度，恒为正）与 leg_days。

    峰：相对前一个谷涨了多少%；谷：相对前一个峰跌了多少%。两者都以段起点为基准，
    所以「均峰幅 20% / 均谷幅 20%」可以直接理解成「一段平均走 20%」。
    """
    prev = None
    for p in seq:
        p["leg_days"] = (p["idx"] - prev["idx"]) if prev else None
        if prev is not None:
            p["amp"] = ((p["price"] - prev["price"]) / prev["price"] * 100 if p["kind"] == "peak"
                        else (prev["price"] - p["price"]) / prev["price"] * 100)
        prev = p


def _avg(vals: list[float]) -> float | None:
    vals = [v for v in vals if v is not None]
    return round(sum(vals) / len(vals), 2) if vals else None


def analyze(df, pct: float = 5.0) -> dict:
    """对一只股票的日线 DataFrame 做峰谷统计。df 需含 date / close。"""
    dates = [str(x) for x in df["date"].tolist()]
    close = [float(x) for x in df["close"].tolist()]
    peaks, troughs = zigzag(close, pct)
    seq = sorted(peaks + troughs, key=lambda x: x["idx"])
    _fill_legs(seq)

    days = len(close)
    years = days / TRADING_DAYS_PER_YEAR if days else 0.0

    for p in seq:
        p["date"] = dates[p["idx"]]
        p["confirm_date"] = dates[p["confirm_idx"]]
        p["lag"] = p["confirm_idx"] - p["idx"]
        p["amp"] = round(p["amp"], 2) if p["amp"] is not None else None

    # 序列第一个极值只是「区间起点」，它前面没有可比的相反段，不算一次反转，
    # 否则任何先涨后跌的标的都会白捡一个谷（先跌后涨的白捡一个峰）。
    open_ext = None
    if seq:
        open_ext = {k: seq[0][k] for k in ("date", "kind", "price")}
        seq[0]["open"] = True
        body = seq[1:]
    else:
        body = []
    peaks = [p for p in body if p["kind"] == "peak"]
    troughs = [p for p in body if p["kind"] == "trough"]
    pk, tr = len(peaks), len(troughs)
    total = pk + tr

    up_amps = [p["amp"] for p in peaks if p["amp"] is not None]
    dn_amps = [p["amp"] for p in troughs if p["amp"] is not None]
    up_legs = [p["leg_days"] for p in peaks if p["leg_days"]]
    dn_legs = [p["leg_days"] for p in troughs if p["leg_days"]]

    return {
        "days": days,
        "peaks": pk,
        "troughs": tr,
        "total": total,
        "cycles": min(pk, tr),
        "open_extreme": open_ext,
        # 频率：一个极值 = 一次反转，用「次/百交易日」和「次/年」两种口径
        "freq_pct": round(total / days * 100, 2) if days else 0.0,
        "per_year": round(total / years, 2) if years else 0.0,
        "avg_up_amp": _avg(up_amps),
        "avg_down_amp": _avg(dn_amps),
        "avg_up_leg": round(sum(up_legs) / len(up_legs), 1) if up_legs else None,
        "avg_down_leg": round(sum(dn_legs) / len(dn_legs), 1) if dn_legs else None,
        "avg_lag": _avg([p["lag"] for p in seq]),
        "range_ret": round((close[-1] / close[0] - 1) * 100, 2) if close else 0.0,
        "last": round(close[-1], 2) if close else None,
        "start": dates[0] if dates else None,
        "end": dates[-1] if dates else None,
        "series": seq,
    }
