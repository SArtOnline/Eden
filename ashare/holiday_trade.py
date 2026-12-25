# -*- coding: utf-8 -*-
"""节假日窗口买卖：节前 x 个交易日买入，节后 y 个交易日卖出，逐事件统计收益。

口径（无未来函数）
------------------
* 交易日历一律用**指数日历**（沪深300），个股停牌不会伪造缺口；
  个股在买入/卖出日停牌时，顺延到它自己的下一个可交易日，并在行里标注。
* 买入：节假日前的第 x 个交易日开盘（x=0 即节前最后一个交易日）。
* 卖出：节假日后的第 y 个交易日开盘（y=0 即节后第一个交易日）。
* 国内节假日来自 `holidays.find_holidays`（A 股休市缺口）；外盘节假日来自
  `foreign_holidays.build_events`（A 股照常开门，只是外盘休市，如圣诞）。
* 逐事件收益用**开盘价到开盘价**计算、不含费用，是"策略本身有没有效"的裸口径；
  引擎回测那一侧照常扣佣金/印花税/滑点，两边对得上但数值会有小差。
"""
from __future__ import annotations

from bisect import bisect_left, bisect_right
from typing import Iterable

import numpy as np
import pandas as pd

from . import foreign_holidays as fh
from . import holidays as hl

SCOPES = {"all": "国内 + 外盘", "domestic": "仅国内休市", "foreign": "仅外盘休市"}


def _map_date(dates: list[str], target: str) -> tuple[int | None, bool]:
    """把日历上的日期映射到该股自己的 K 线下标；停牌时顺延到下一个可交易日。"""
    i = bisect_left(dates, target)
    if i >= len(dates):
        return None, False
    return i, dates[i] != target


def build_windows(cal_dates: Iterable[str], x: int = 2, y: int = 2,
                  scope: str = "all", markets=tuple(fh.MARKETS)) -> list[dict]:
    """在交易日历上枚举每个节假日对应的买入/卖出日。

    scope: all / domestic / foreign。返回按买入日排序的窗口列表，含区间外标记。
    """
    cal = [str(d) for d in cal_dates]
    if len(cal) < 20:
        return []
    x = max(0, min(60, int(x or 0)))
    y = max(0, min(60, int(y or 0)))
    if scope not in SCOPES:
        scope = "all"
    out: list[dict] = []

    def push(kind, label, name, closed, pre_i, post_i, extra=None):
        buy_i = pre_i - x
        sell_i = post_i + y
        rec = {
            "kind": kind,
            "label": label,
            "name": name,
            "closed": closed,
            "pre_date": cal[pre_i] if 0 <= pre_i < len(cal) else "",
            "post_date": cal[post_i] if 0 <= post_i < len(cal) else "",
            "buy_date": cal[buy_i] if 0 <= buy_i < len(cal) else "",
            "sell_date": cal[sell_i] if 0 <= sell_i < len(cal) else "",
            "x": x, "y": y,
            "status": "ok",
            "note": "",
        }
        if buy_i < 1:
            rec["status"] = "skip"
            rec["note"] = f"区间内节前不足 {x} 个交易日"
        elif sell_i >= len(cal):
            rec["status"] = "skip"
            rec["note"] = f"区间内节后不足 {y} 个交易日"
        if extra:
            rec.update(extra)
        out.append(rec)

    if scope in ("all", "domestic"):
        for h in hl.find_holidays(cal):
            push("domestic", h["label"], h["name"], f"{h['closed_start']}~{h['closed_end']}",
                 h["i"] - 1, h["i"])

    if scope in ("all", "foreign"):
        try:
            y0, y1 = int(cal[0][:4]), int(cal[-1][:4])
            events = fh.build_events(y0, y1, markets)
        except Exception:  # noqa: BLE001
            events = []
        for ev in events:
            s, e = str(ev["start"]), str(ev["end"])
            pre_i = bisect_left(cal, s) - 1
            post_i = bisect_right(cal, e)
            if post_i >= len(cal):
                post_i = len(cal) - 1
            if pre_i < 0:
                pre_i = 0
            push("foreign", ev["label"], ev["name"], ev["closed"], pre_i, post_i,
                 {"markets": ev.get("market_text", ""), "foreign_days": ev.get("days", 1)})

    out.sort(key=lambda r: (r["buy_date"] or "9999", r["label"]))
    return out


def position_series(df: pd.DataFrame, windows: list[dict]) -> pd.Series:
    """把窗口转成目标仓位（引擎会自行滞后一根 K 线）。

    引擎在第 i 根 K 线用 pos[i-1] 下单，所以"买入日 b、卖出日 s"要写成
    pos[b-1:s-1] = 1：当日 b-1 收盘看到 1 → b 开盘买；s-1 看到 0 → s 开盘卖。
    """
    dates = [str(d) for d in df["date"].tolist()]
    pos = np.zeros(len(dates), dtype=float)
    for w in windows:
        if w.get("status") != "ok" or not w.get("buy_date") or not w.get("sell_date"):
            continue
        b, _ = _map_date(dates, w["buy_date"])
        s, _ = _map_date(dates, w["sell_date"])
        if b is None or s is None or b < 1 or s <= b:
            continue
        lo, hi = b - 1, s - 2
        if hi < lo:
            continue
        pos[lo:hi + 1] = 1.0
    return pd.Series(pos, index=df.index)


def event_rows(df: pd.DataFrame, windows: list[dict]) -> list[dict]:
    """逐事件统计：实际成交日（停牌顺延）、开盘价、收益。"""
    dates = [str(d) for d in df["date"].tolist()]
    o = df["open"].astype(float).to_numpy() if "open" in df.columns else df["close"].astype(float).to_numpy()
    rows: list[dict] = []
    for w in windows:
        r = {k: w.get(k) for k in ("kind", "label", "name", "closed", "buy_date", "sell_date",
                                   "pre_date", "post_date", "markets", "status", "note")}
        if w.get("status") != "ok":
            r.update({"buy_px": None, "sell_px": None, "ret": None, "hold": None, "win": None})
            rows.append(r)
            continue
        b, sb = _map_date(dates, w["buy_date"])
        s, ss = _map_date(dates, w["sell_date"])
        if b is None or s is None or s <= b:
            r.update({"status": "skip", "note": r.get("note") or "该股区间外（停牌或数据不足）",
                      "buy_px": None, "sell_px": None, "ret": None, "hold": None, "win": None})
            rows.append(r)
            continue
        bpx, spx = float(o[b]), float(o[s])
        ret = (spx / bpx - 1) * 100 if bpx > 0 else None
        note = r.get("note") or ""
        if sb:
            note = (note + "；" if note else "") + f"买入日停牌，顺延到 {dates[b]}"
        if ss:
            note = (note + "；" if note else "") + f"卖出日停牌，顺延到 {dates[s]}"
        r.update({
            "buy_date": dates[b], "sell_date": dates[s],
            "buy_px": round(bpx, 3), "sell_px": round(spx, 3),
            "ret": None if ret is None else round(ret, 2),
            "hold": s - b,
            "win": None if ret is None else bool(ret > 0),
            "note": note,
        })
        rows.append(r)
    return rows


def stats(rows: list[dict]) -> dict:
    """事件汇总：胜率、均值、中位、最好/最差、累计（等额满仓复利）。"""
    ok = [r for r in rows if r.get("ret") is not None]
    skipped = [r for r in rows if r.get("ret") is None]
    if not ok:
        return {"events": len(rows), "valid": 0, "skipped": len(skipped),
                "win_rate": None, "avg": None, "median": None, "best": None, "worst": None,
                "compound": None}
    rets = [r["ret"] for r in ok]
    wins = [x for x in rets if x > 0]
    best = max(ok, key=lambda r: r["ret"])
    worst = min(ok, key=lambda r: r["ret"])
    nav = 1.0
    for x in rets:
        nav *= (1 + x / 100.0)
    return {
        "events": len(rows), "valid": len(ok), "skipped": len(skipped),
        "win_rate": round(len(wins) / len(ok) * 100, 2),
        "avg": round(float(np.mean(rets)), 2),
        "median": round(float(np.median(rets)), 2),
        "best": {"label": best["label"], "ret": best["ret"]},
        "worst": {"label": worst["label"], "ret": worst["ret"]},
        "compound": round((nav - 1) * 100, 2),
        "hold_avg": round(float(np.mean([r["hold"] for r in ok])), 1),
    }


def by_kind(rows: list[dict]) -> list[dict]:
    """国内 / 外盘分开看，避免两边混在一起把结论搅糊。"""
    out = []
    for kind, cn in (("domestic", "国内休市"), ("foreign", "外盘休市")):
        sub = [r for r in rows if r.get("kind") == kind]
        if not sub:
            continue
        st = stats(sub)
        out.append({"kind": kind, "name": cn, **st})
    return out
