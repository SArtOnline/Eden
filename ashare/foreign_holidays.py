"""外盘节假日对 A 股的影响：美股 / 英股 / 德股 / 法股休市日，A 股照样开门。

为什么口径要和 A 股节假日不一样：A 股节假日那套是「A 股自己休市 → 节后跳空」，
而外盘放假时 A 股在正常交易，所以这里拆成五段：

1. **假前 pre_n 日**：A 股在外盘放假前最后交易日往前 pre_n 个交易日（抢跑 / 提前反应）。
2. **外盘缺位期**：外盘休市的那几天里 A 股仍在交易的累计涨跌 —— 没有外盘指引时 A 股自己怎么走。
3. **假后首日**：外盘复市后 A 股第一个交易日的单日涨跌（相对它自己的前一交易日）。
4. **假后 post_n 日**：假后首日之后的累计涨跌。
5. **跨节合计**：假前 pre_n 日起点 → 假后 post_n 日终点（"这段外盘假期前后"整段的收益）。

节假日不写死放假表，而是用规则逐日算：

* 美股：元旦、马丁·路德·金日（1 月第 3 个周一）、总统日（2 月第 3 个周一）、耶稣受难日、
  阵亡将士纪念日（5 月最后一个周一）、六月节（6/19）、独立日（7/4）、劳动节（9 月第 1 个周一）、
  感恩节（11 月第 4 个周四）、圣诞（12/25）；周六的假挪到前一个周五、周日的挪到后一个周一。
* 英股：元旦、耶稣受难日、复活节星期一、五月初银行假日、春季银行假日、夏季银行假日、
  圣诞、节礼日；撞周末按英国"替代日"规则（周六 → 下周一、周日 → 下周一或周二）。
* 德股（XETRA）：元旦、耶稣受难日、复活节星期一、劳动节、五旬节星期一、平安夜、圣诞、
  圣诞翌日、除夕。
* 法股（Euronext Paris）：元旦、耶稣受难日、复活节星期一、劳动节、5/8、耶稣升天节、
  五旬节星期一、7/14、8/15、11/1、11/11、圣诞。

同一天多个市场一起休市会被合并成一件事（如 12/25 四家全休），"圣诞档"里 12/24 只有德股休、
12/26 英德休，也按连续日期并成一条，市场列里写清楚是哪几家，避免表里出现三行圣诞。
"""
from __future__ import annotations

from bisect import bisect_left, bisect_right
from datetime import date, timedelta

MARKETS = ("美", "英", "德", "法")
MARKET_NAMES = {"美": "美股", "英": "英股", "德": "德股", "法": "法股"}
# 同一档节日里名字不同但属于一件事的，归到一个展示名
FAMILY = {
    "平安夜": "圣诞", "圣诞": "圣诞", "圣诞翌日": "圣诞", "节礼日": "圣诞",
}


def _d(s: str) -> date:
    return date(int(s[0:4]), int(s[5:7]), int(s[8:10]))


def easter(year: int) -> date:
    """Anonymous Gregorian algorithm（复活节主日）。"""
    a = year % 19
    b, c = divmod(year, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month, day = divmod(h + l - 7 * m + 114, 31)
    return date(year, month, day + 1)


def _nth_weekday(year: int, month: int, weekday: int, n: int) -> date:
    """month 月里第 n 个 weekday（weekday: 0=周一）。n=-1 表示最后一个。"""
    if n > 0:
        first = date(year, month, 1)
        off = (weekday - first.weekday()) % 7
        return first + timedelta(days=off + 7 * (n - 1))
    last = date(year, month + 1, 1) - timedelta(days=1) if month < 12 else date(year, 12, 31)
    off = (last.weekday() - weekday) % 7
    return last - timedelta(days=off)


def _obs_us(d: date) -> date | None:
    """美股：周六 → 前一个周五；周日 → 后一个周一。"""
    if d.weekday() == 5:
        return d - timedelta(days=1)
    if d.weekday() == 6:
        return d + timedelta(days=1)
    return d


def _obs_uk(d: date) -> date | None:
    """英国替代日：周六 → 下周一；周日 → 下周一。"""
    if d.weekday() == 5:
        return d + timedelta(days=2)
    if d.weekday() == 6:
        return d + timedelta(days=1)
    return d


def us_closed(year: int) -> dict[date, str]:
    e = easter(year)
    out: dict[date, str] = {}
    for raw, name in (
        (date(year, 1, 1), "元旦"),
        (date(year, 6, 19), "六月节"),
        (date(year, 7, 4), "独立日"),
        (date(year, 12, 25), "圣诞"),
    ):
        d = _obs_us(raw)
        if d:
            out[d] = name
    out[_nth_weekday(year, 1, 0, 3)] = "马丁·路德·金日"
    out[_nth_weekday(year, 2, 0, 3)] = "总统日"
    out[e - timedelta(days=2)] = "耶稣受难日"
    out[_nth_weekday(year, 5, 0, -1)] = "阵亡将士纪念日"
    out[_nth_weekday(year, 9, 0, 1)] = "劳动节"
    out[_nth_weekday(year, 11, 3, 4)] = "感恩节"
    return out


def uk_closed(year: int) -> dict[date, str]:
    e = easter(year)
    out: dict[date, str] = {}
    for raw, name in ((date(year, 1, 1), "元旦"),
                      (date(year, 12, 25), "圣诞"),
                      (date(year, 12, 26), "节礼日")):
        d = _obs_uk(raw)
        if d:
            out[d] = name
    # 圣诞/节奇日替代日撞在一起时（如 25 周六→27、26 周日→28），不用再挪
    out[e - timedelta(days=2)] = "耶稣受难日"
    out[e + timedelta(days=1)] = "复活节星期一"
    out[_nth_weekday(year, 5, 0, 1)] = "五月初银行假日"
    out[_nth_weekday(year, 5, 0, -1)] = "春季银行假日"
    out[_nth_weekday(year, 8, 0, -1)] = "夏季银行假日"
    return out


def de_closed(year: int) -> dict[date, str]:
    e = easter(year)
    return {
        date(year, 1, 1): "元旦",
        e - timedelta(days=2): "耶稣受难日",
        e + timedelta(days=1): "复活节星期一",
        date(year, 5, 1): "劳动节",
        e + timedelta(days=50): "五旬节星期一",
        date(year, 12, 24): "平安夜",
        date(year, 12, 25): "圣诞",
        date(year, 12, 26): "圣诞翌日",
        date(year, 12, 31): "除夕",
    }


def fr_closed(year: int) -> dict[date, str]:
    e = easter(year)
    return {
        date(year, 1, 1): "元旦",
        e - timedelta(days=2): "耶稣受难日",
        e + timedelta(days=1): "复活节星期一",
        date(year, 5, 1): "劳动节",
        date(year, 5, 8): "胜利日",
        e + timedelta(days=39): "耶稣升天节",
        e + timedelta(days=50): "五旬节星期一",
        date(year, 7, 14): "国庆日",
        date(year, 8, 15): "圣母升天节",
        date(year, 11, 1): "万圣节",
        date(year, 11, 11): "停战日",
        date(year, 12, 25): "圣诞",
    }


CALENDARS = {"美": us_closed, "英": uk_closed, "德": de_closed, "法": fr_closed}


def market_calendar(year: int, markets=MARKETS) -> dict[date, set[str]]:
    """某一年选定市场的休市日 → 当天休市的市场集合。"""
    out: dict[date, set[str]] = {}
    for m in markets:
        for d in CALENDARS[m](year):
            out.setdefault(d, set()).add(m)
    return out


def build_events(start_year: int, end_year: int, markets=MARKETS) -> list[dict]:
    """把休市日按「连续日期」并成一件事，返回按日期排序的事件列表。"""
    day_map: dict[date, set[str]] = {}
    name_map: dict[date, dict[str, str]] = {}
    for y in range(start_year, end_year + 1):
        for m in markets:
            for d, nm in CALENDARS[m](y).items():
                day_map.setdefault(d, set()).add(m)
                name_map.setdefault(d, {})[m] = nm

    events: list[dict] = []
    cur: list[date] = []
    for d in sorted(day_map):
        if cur and (d - cur[-1]).days > 1:
            events.append(_make_event(cur, day_map, name_map))
            cur = []
        cur.append(d)
    if cur:
        events.append(_make_event(cur, day_map, name_map))
    return events


def _make_event(days: list[date], day_map, name_map) -> dict:
    names: list[str] = []
    for d in days:
        for m in MARKET_NAMES:
            nm = name_map.get(d, {}).get(m)
            if nm:
                fam = FAMILY.get(nm, nm)
                if fam not in names:
                    names.append(fam)
    label = names[0] if names else "外盘休市"
    mk: set[str] = set()
    for d in days:
        mk |= day_map.get(d, set())
    markets = [m for m in MARKETS if m in mk]
    return {
        "label": f"{days[0].year} {label}",
        "name": label,
        "year": days[0].year,
        "start": days[0],
        "end": days[-1],
        "closed": f"{days[0]}~{days[-1]}" if days[0] != days[-1] else str(days[0]),
        "markets": markets,
        "market_text": "/".join(MARKET_NAMES[m] for m in markets),
        "days": len(days),
    }


def _ret(c: list[float], i: int, j: int) -> float | None:
    if i < 0 or j >= len(c) or i >= j or c[i] <= 0:
        return None
    return round((c[j] / c[i] - 1) * 100, 2)


def analyze(df, pre_n: int = 5, post_n: int = 5, markets=MARKETS) -> dict:
    """df 需含 date / close。外盘放假时 A 股照常交易，所以窗口都落在 A 股自己的交易序列上。"""
    dates = [str(x) for x in df["date"].tolist()]
    close = [float(x) for x in df["close"].tolist()]
    if len(close) < 30:
        raise ValueError("样本不足 30 个交易日")

    y0, y1 = int(dates[0][:4]) - 1, int(dates[-1][:4]) + 1
    events = build_events(y0, y1, markets)
    rows: list[dict] = []
    missing: list[str] = []

    for ev in events:
        d1, d2 = str(ev["start"]), str(ev["end"])
        i_pre_end = bisect_left(dates, d1) - 1          # 假前最后交易日
        i_off_start = bisect_left(dates, d1)            # 假期内 A 股交易日
        i_off_end = bisect_right(dates, d2) - 1
        i_post = bisect_right(dates, d2)                # 假后首个 A 股交易日
        had_off = i_off_end >= i_off_start and i_off_end >= 0
        pre_start = i_pre_end - pre_n
        post_end = i_post + post_n - 1
        if i_pre_end < 0 or i_post >= len(close):
            missing.append(f"{ev['label']}（该股区间外）")
            continue
        if pre_start < 0 or post_end >= len(close):
            need = []
            if pre_start < 0:
                need.append(f"假前缺 {pre_n - (i_pre_end + 1)} 天")
            if post_end >= len(close):
                need.append(f"假后缺 {post_end - (len(close) - 1)} 天")
            missing.append(f"{ev['label']}（{'，'.join(need)}）")
            continue

        anchor = i_off_end if had_off else i_pre_end      # 假后首日参照的前一根
        # 区分两种「缺位期为空」：放假那几天本来全是周末（没有 A 股交易日可言），
        # 还是确实是工作日但 A 股也休市（元旦、劳动节这类）。
        weekday_in_window = any(
            (ev["start"] + timedelta(days=k)).weekday() < 5
            for k in range((ev["end"] - ev["start"]).days + 1)
        )
        rows.append({
            "label": ev["label"], "name": ev["name"], "year": ev["year"],
            "closed": ev["closed"], "markets": ev["market_text"], "days": ev["days"],
            "pre_date": dates[i_pre_end], "post_date": dates[i_post],
            "pre_ret": _ret(close, pre_start, i_pre_end),
            "off_ret": _ret(close, i_pre_end, i_off_end) if had_off else None,
            "gap_ret": _ret(close, anchor, i_post),
            "post_ret": _ret(close, i_post, post_end),
            "cross_ret": _ret(close, pre_start, post_end),
            "a_share_open_days": max(0, i_off_end - i_off_start + 1) if had_off else 0,
            # A 股同一天也休市（元旦、劳动节这类）：缺位期为空，首日其实是跨过 A 股自己的假期
            "shared_closed": (not had_off) and weekday_in_window,
            # 放假那几天全是周末：A 股本来就不开，谈不上「缺位」
            "weekend_only": (not had_off) and not weekday_in_window,
        })
    return {"holidays": rows, "missing": missing, "pre_n": pre_n, "post_n": post_n,
            "markets": [MARKET_NAMES[m] for m in markets],
            "bars": len(close), "start": dates[0], "end": dates[-1]}


def aggregate(per_stock: list[dict], pre_n: int, post_n: int) -> list[dict]:
    """按「哪个市场的哪个节」汇总：均值、上涨占比、最好/最差。"""
    buckets: dict[tuple[str, str], list[dict]] = {}
    for item in per_stock:
        for h in item.get("holidays", []):
            # 同一年可能有两天都叫「劳动节」（美股 9 月 / 德法 5 月），必须按日期分开，
            # 否则会被并成一个事件，均值和排名都被混掉。
            buckets.setdefault((h["label"], h["closed"]), []).append(
                {**h, "code": item["code"], "stock": item["name"]})

    # 同名不同日的事件加日期后缀，避免表格里两行都叫「2024 劳动节」看不懂
    label_hits: dict[str, int] = {}
    for lab, _closed in buckets:
        label_hits[lab] = label_hits.get(lab, 0) + 1

    out: list[dict] = []
    for (label, closed), rows in buckets.items():
        if label_hits.get(label, 0) > 1:
            label = f"{label}（{closed[5:10].replace('-', '/')}）"
        def avg(k):
            v = [r[k] for r in rows if r.get(k) is not None]
            return round(sum(v) / len(v), 2) if v else None

        def up_ratio(k):
            v = [r[k] for r in rows if r.get(k) is not None]
            return round(sum(1 for x in v if x > 0) / len(v) * 100, 1) if v else None

        def pick(k, best=True):
            v = [(r[k], r["stock"]) for r in rows if r.get(k) is not None]
            if not v:
                return None
            v.sort(key=lambda x: x[0], reverse=best)
            return {"value": v[0][0], "name": v[0][1]}

        first = rows[0]
        ranked = sorted(
            [{k: r.get(k) for k in ("code", "stock", "pre_ret", "off_ret", "gap_ret",
                                    "post_ret", "cross_ret", "a_share_open_days")} for r in rows],
            key=lambda x: (x["cross_ret"] is None, -(x["cross_ret"] or 0)),
        )
        for x in ranked:
            x["name"] = x.pop("stock")
        out.append({
            "label": label, "name": first["name"], "year": first["year"],
            "closed": first["closed"], "markets": first["markets"], "days": first["days"],
            "pre_date": first["pre_date"], "post_date": first["post_date"],
            "stocks": len(rows),
            "shared": bool(first.get("shared_closed")),
            "weekend": bool(first.get("weekend_only")),
            "pre_avg": avg("pre_ret"), "off_avg": avg("off_ret"), "gap_avg": avg("gap_ret"),
            "post_avg": avg("post_ret"), "cross_avg": avg("cross_ret"),
            "off_up": up_ratio("off_ret"), "gap_up": up_ratio("gap_ret"),
            "cross_up": up_ratio("cross_ret"),
            "gap_best": pick("gap_ret", True), "gap_worst": pick("gap_ret", False),
            "cross_best": pick("cross_ret", True), "cross_worst": pick("cross_ret", False),
            "rank": ranked,          # 该事件全部股票，按跨节收益从高到低
        })
    out.sort(key=lambda r: (r["year"], r["closed"][:10]))
    return out


def overall_rank(per_stock: list[dict]) -> list[dict]:
    """全部外盘假期合计的个股排行（口径同 A 股节假日那套，累计为简单相加、非复利）。"""
    out: list[dict] = []
    for item in per_stock:
        hs = [h for h in item.get("holidays", []) if h.get("cross_ret") is not None]
        if not hs:
            continue
        cross = sorted(h["cross_ret"] for h in hs)
        best = max(hs, key=lambda h: h["cross_ret"])
        worst = min(hs, key=lambda h: h["cross_ret"])
        wins = sum(1 for x in cross if x > 0)
        mid = cross[len(cross) // 2] if len(cross) % 2 else (cross[len(cross) // 2 - 1] + cross[len(cross) // 2]) / 2
        out.append({
            "code": item["code"], "name": item["name"],
            "n": len(hs),
            "cross_avg": round(sum(cross) / len(cross), 2),
            "cross_med": round(mid, 2),
            "wins": wins,
            "win_rate": round(wins / len(cross) * 100, 1),
            "cross_sum": round(sum(cross), 2),
            "best": {"label": best["label"], "value": best["cross_ret"]},
            "worst": {"label": worst["label"], "value": worst["cross_ret"]},
        })
    out.sort(key=lambda r: -r["cross_avg"])
    return out
