"""买卖提醒：把「自选股 + 实时价」和「节假日历史画像」拼成一条条可执行的提醒。

两条通道，口径分开、都写在返回里，界面不允许混着说：

1. **价格通道（精确）**：现价 ≤ 限价买入价 → 买入提醒；现价 ≥ 目标卖出价 → 卖出提醒。
   价格来自新浪实时（失败回落到本地快照，`price_src` 会标明用的是哪个）。

2. **节假日通道（估算窗口 + 历史证据）**：
   某只票在某个节上的**历史跨节收益**（同节名跨年份，来自真实休市缺口算出来的 cross_ret）
   均值 ≥ thr 且胜率 ≥ 50%、且样本 ≥ 2 届，**并且已经进入该节的节前 window 个交易日** → 买入提醒；
   均值 ≤ −thr 且胜率 ≤ 50% → 节前减仓提醒。反向条件不满足就只显示"还有几天、历史均值多少"，不给方向。

两条通道各自的边界，必须说清楚（写在这里也写进界面 hint）：

* **未来假期的日期只能估**：元旦 01-01 / 劳动节 05-01 / 国庆 10-01 三个节的月日在年份之间固定，
  可以直接算下一次；**春节、端午、中秋随农历变动**，这里不猜（猜错了提醒就变成事故），
  所以窗口提醒只覆盖上面三个节，另外四个节的画像照样统计、照样显示，只是不参与"还剩几天"。
* **交易日只按跳过周末估**：真实调休会让"节前最后一个交易日"差 1~2 天，所以 dte 是估算值，
  界面标"估"。这是提醒，不是下单指令。
* **历史 ≠ 未来**：均值会被单节极端值拉走，所以提醒里同时给 n / 胜率 / 均值三项，
  样本不足 2 届一律不给方向（宁可不说，也不要拿一届的数据当规律）。
"""
from __future__ import annotations

from datetime import date, timedelta

# 月日固定的三个节（春节/端午/中秋随农历，这里不猜）
FIXED_HOLIDAYS = (("元旦", 1, 1), ("劳动节", 5, 1), ("国庆", 10, 1))
FIXED_NOTE = ("元旦 01-01 / 劳动节 05-01 / 国庆 10-01 日期固定，可直接算窗口；"
              "春节 / 端午 / 中秋 随农历变动，不纳入窗口提醒（画像照常统计，需人工确认日期）")
DEFAULTS = {"buy_price": None, "sell_price": None, "holiday_thr": 3.0,
            "window": 5, "enabled": True, "min_samples": 2}


def _num(v):
    """空串 / None / 非数字统一成 None，避免 0 和"没填"混在一起。"""
    if v is None or v == "":
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f


def is_trading_day(d: date) -> bool:
    return d.weekday() < 5


def last_trading_day_before(d: date) -> date:
    """d 之前最近的一个工作日（估算：只跳周末，不认调休）。"""
    cur = d - timedelta(days=1)
    while not is_trading_day(cur):
        cur -= timedelta(days=1)
    return cur


def trading_days_until(today: date, target: date) -> int | None:
    """今天之后、到 target（含）还有几个工作日。已经是 target 或过了 → 0 / None。"""
    if today > target:
        return None
    n, cur = 0, today + timedelta(days=1)
    while cur <= target:
        if is_trading_day(cur):
            n += 1
        cur += timedelta(days=1)
    return n


def next_occurrence(month: int, day: int, today: date) -> date:
    """下一次 月/日 的出现（今年还没到就今年，否则明年）。"""
    y = today.year
    try:
        d = date(y, month, day)
    except ValueError:          # 2-29 这类，退到 28
        d = date(y, month, 28)
    if d < today:
        try:
            d = date(y + 1, month, day)
        except ValueError:
            d = date(y + 1, month, 28)
    return d


def upcoming(today: date, horizon_days: int = 210) -> list[dict]:
    """未来可算日期的节：节名 / 休市首日 / 节前最后交易日 / 还剩几个交易日（估）。"""
    out = []
    for name, m, d in FIXED_HOLIDAYS:
        first = next_occurrence(m, d, today)
        if (first - today).days > horizon_days:
            continue
        pre = last_trading_day_before(first)
        out.append({
            "name": name, "first_closed": str(first), "pre_date": str(pre),
            "dte": trading_days_until(today, pre),
            "days": (first - today).days,
        })
    out.sort(key=lambda x: x["first_closed"])
    return out


def build_profile(per_stock: list[dict]) -> dict:
    """{code: {"元旦": {n, avg, win, last, items:[{label, v}]}}}——同节名跨年份合并。

    per_stock 用 holidays.analyze 的结果（可含外盘，kind 不同但节名一样时按名字并——
    元旦/劳动节这种同名不同源的会各有一条 label，这里用 label 前缀的年份排序即可）。
    """
    prof: dict[str, dict] = {}
    for item in per_stock or []:
        code = item.get("code")
        if not code:
            continue
        bucket: dict[str, dict] = {}
        for h in item.get("holidays", []):
            v = h.get("cross_ret")
            if v is None:
                continue
            name = (h.get("name") or str(h.get("label", "")).split(" ")[-1] or "").strip()
            if not name:
                continue
            rec = bucket.setdefault(name, {"vals": [], "items": []})
            rec["vals"].append(v)
            rec["items"].append({"label": h.get("label", ""), "value": v,
                                 "kind": h.get("kind", "domestic")})
        out = {}
        for name, rec in bucket.items():
            vals = rec["vals"]
            n = len(vals)
            wins = sum(1 for x in vals if x > 0)
            items = sorted(rec["items"], key=lambda x: x["label"])
            out[name] = {
                "n": n,
                "avg": round(sum(vals) / n, 2),
                "win": round(wins / n * 100, 1),
                "last": items[-1]["value"] if items else None,
                "last_label": items[-1]["label"] if items else "",
                "items": items,
            }
        prof[code] = out
    return prof


def price_signal(price, buy_price, sell_price) -> dict | None:
    """现价对限价买/目标卖。价格缺失时不给信号（不猜）。"""
    p = _num(price)
    if p is None:
        return None
    b, s = _num(buy_price), _num(sell_price)
    if b is not None and b > 0 and p <= b:
        return {"kind": "buy", "type": "price",
                "why": f"现价 {p:.2f} ≤ 限价买入 {b:.2f}", "price": p, "level": b}
    if s is not None and s > 0 and p >= s:
        return {"kind": "sell", "type": "price",
                "why": f"现价 {p:.2f} ≥ 目标卖出 {s:.2f}", "price": p, "level": s}
    return None


def holiday_signal(prof_stock: dict, ups: list[dict], thr: float,
                   window: int, min_samples: int = 2) -> dict | None:
    """节前窗口提醒。返回 None 表示"离得还远"或"样本/幅度不够"，此时不编方向。

    返回体里带 `near` 信息：即使没进窗口，也把"还有几天 + 历史均值/胜率"带回去，
    界面才有东西可解释。
    """
    if not prof_stock or not ups:
        return None
    thr = abs(_num(thr) or 0)
    fallback = None                       # 最近那个节的"还有几天 + 历史"，没触发也给界面看
    for up in ups:                        # ups 已按日期升序，取最近的一个
        dte = up.get("dte")
        rec = prof_stock.get(up["name"])
        info = {"holiday": up["name"], "pre_date": up["pre_date"], "dte": dte,
                "window": window, "n": (rec or {}).get("n", 0),
                "avg": (rec or {}).get("avg"), "win": (rec or {}).get("win")}
        if fallback is None:
            fallback = dict(info)
            if rec is None or rec.get("n", 0) < min_samples:
                fallback["state"] = "no_history"
            elif dte is not None and dte > window:
                fallback["state"] = "out_of_window"
        if rec is None or rec.get("n", 0) < min_samples:
            info["state"] = "no_history"
            continue
        if dte is None:
            continue                     # 这个节已经过了（不该发生，保守跳过）
        if dte > window:
            info["state"] = "out_of_window"
            continue
        avg, win = rec["avg"], rec["win"]
        info["state"] = "in_window"
        if avg >= thr and win >= 50:
            info.update({"kind": "buy", "type": "holiday",
                         "why": f"{up['name']} 节前只剩 {dte} 个交易日（估）；历史 {rec['n']} 届 "
                                f"跨节均值 +{avg:.2f}%、胜率 {win:.0f}% → 节前买入窗口"})
            return info
        if avg <= -thr and win <= 50:
            info.update({"kind": "sell", "type": "holiday",
                         "why": f"{up['name']} 节前只剩 {dte} 个交易日（估）；历史 {rec['n']} 届 "
                                f"跨节均值 {avg:.2f}%、胜率 {win:.0f}% → 节前减仓窗口"})
            return info
        info["why"] = (f"{up['name']} 节前只剩 {dte} 个交易日（估），但历史 {rec['n']} 届"
                       f"均值 {avg:+.2f}% / 胜率 {win:.0f}% 没到 ±{thr:g}% 的门槛，不给方向")
        return info
    return fallback


def evaluate(watch: list[dict], quotes: dict, rules: dict, profile: dict,
             today: date, thr_default: float = 3.0, window_default: int = 5) -> dict:
    """把自选股、规则、画像、实时价拼成提醒列表。"""
    ups = upcoming(today)
    items = []
    for w in watch:
        code, name = w.get("code"), w.get("name", "")
        rule = {**DEFAULTS, **(rules.get(code) or {})}
        q = quotes.get(code) or {}
        price = _num(q.get("price"))
        sig_p = (price_signal(price, rule.get("buy_price"), rule.get("sell_price"))
                 if rule.get("enabled", True) else None)
        sig_h = (holiday_signal(profile.get(code) or {}, ups,
                                rule.get("holiday_thr", thr_default),
                                int(_num(rule.get("window")) or window_default),
                                int(_num(rule.get("min_samples")) or 2))
                 if rule.get("enabled", True) else None)
        signals = [s for s in (sig_p, sig_h) if s and s.get("kind")]
        items.append({
            "code": code, "name": name,
            "price": price, "pct": _num(q.get("pct")),
            "price_src": q.get("source") or ("snapshot" if price is not None else "none"),
            "rule": rule,
            "price_signal": sig_p, "holiday_signal": sig_h,
            "signals": signals,
            "kind": signals[0]["kind"] if signals else None,
        })
    items.sort(key=lambda x: ({"buy": 0, "sell": 0}.get(x["kind"] or "", 1),
                              -abs(x.get("pct") or 0)))
    return {
        "today": str(today),
        "upcoming": ups,
        "fixed_note": FIXED_NOTE,
        "items": items,
        "summary": {
            "count": len(items),
            "buy": sum(1 for x in items if x["kind"] == "buy"),
            "sell": sum(1 for x in items if x["kind"] == "sell"),
            "none": sum(1 for x in items if not x["kind"]),
        },
    }
