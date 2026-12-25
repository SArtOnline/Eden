"""节假日涨跌：给定一只股票的日线，算出它在每个节假日窗口上的涨跌幅。

口径（前复权收盘价，T 为节前最后一个交易日，T+1 为节后第一个交易日）：

1. **节前 pre_n 日**：T−pre_n → T 的累计涨跌（节前那段是在"抢筹"还是在"出逃"）。
2. **节后首日**：T → T+1 的涨跌。这一段含假期里的所有消息，是"节后跳空"的真实值，
   不是模拟——它等于节后首日收盘 ÷ 节前最后收盘 − 1。
3. **节后 post_n 日**：T+1 → T+post_n 的累计涨跌（节后情绪能延续几天）。
4. **跨节合计**：T−pre_n → T+post_n 一整段（这才是"过节持仓"实际能拿到的收益）。

节假日从**市场日历**识别：相邻两个市场交易日之间的日历缺口里只要有工作日缺失，就说明休市了，
再按缺口所在月份/日期判定是哪个节（元旦/春节/清明/劳动节/端午/中秋/国庆）。这样不依赖写死的
放假安排表，2026 这类"记不准"的年份也不会错。

**日历必须来自指数（如 000300），不能来自个股**：个股停牌会在它自己的序列里造出假期一样的缺口，
用它找节就会把"停牌 10 天"误认成"元旦放了 10 天假"。所以 analyze() 接受外部 calendar；
没市场日历时才退回用个股自己的序列（此时停牌会被误判，note 里会提示）。

停牌影响怎么办：节前/节后用「个股自身在缺口两侧的行」，如果个股复牌晚于市场开市日，
就在 note 里标注"复牌滞后 N 个交易日（停牌）"，此时首日涨跌里混着停牌期间的累积变动，不能当跳空看。
"""
from __future__ import annotations

from bisect import bisect_left, bisect_right
from datetime import date, timedelta

HOLIDAY_NAMES = ("元旦", "春节", "清明", "劳动节", "端午", "中秋", "国庆")


def _d(s: str) -> date:
    return date(int(s[0:4]), int(s[5:7]), int(s[8:10]))


def _intersects(a: date, b: date, m1: int, d1: int, m2: int, d2: int) -> bool:
    """缺口区间 [a,b] 是否与 (m1-d1)~(m2-d2) 这段时间相交（按年内月日比较）。"""
    cur = a
    while cur <= b:
        if (cur.month, cur.day) >= (m1, d1) and (cur.month, cur.day) <= (m2, d2):
            return True
        cur += timedelta(days=1)
    return False


def _weekdays_between(a: date, b: date) -> int:
    """(a, b) 开区间内的工作日个数——大于 0 说明真的休市了，而不是单纯过周末。"""
    n, cur = 0, a + timedelta(days=1)
    while cur < b:
        if cur.weekday() < 5:
            n += 1
        cur += timedelta(days=1)
    return n


def label_gap(a: date, b: date) -> str:
    """给休市缺口起名字。a/b 为缺口两侧的交易日（不含）。"""
    if _intersects(a, b, 10, 1, 10, 8):
        return "国庆"
    if _intersects(a, b, 1, 1, 1, 3):
        return "元旦"
    if _intersects(a, b, 5, 1, 5, 5):
        return "劳动节"
    if _intersects(a, b, 4, 1, 4, 9):
        return "清明"
    if _intersects(a, b, 1, 15, 2, 25):
        return "春节"
    if _intersects(a, b, 5, 25, 6, 25):
        return "端午"
    if _intersects(a, b, 9, 1, 9, 30):
        return "中秋"
    return "其它休市"


def find_holidays(dates: list[str]) -> list[dict]:
    """从交易日序列（市场日历）里找出所有节假日缺口。

    返回 [{name, year, label, closed_start, closed_end, pre_open, next_open, i}]
    其中 pre_open / next_open 是缺口两侧的真实交易日，i 为 next_open 的下标。
    """
    out: list[dict] = []
    for i in range(1, len(dates)):
        a, b = _d(dates[i - 1]), _d(dates[i])
        if (b - a).days <= 1:
            continue
        if _weekdays_between(a, b) == 0:
            continue  # 只是过周末
        name = label_gap(a, b)
        year = b.year if name == "元旦" else a.year
        if name == "元旦":
            year = b.year
        out.append({
            "name": name,
            "year": year,
            "label": f"{year} {name}",
            "closed_start": str(a + timedelta(days=1)),
            "closed_end": str(b - timedelta(days=1)),
            "pre_open": dates[i - 1],
            "next_open": dates[i],
            "i": i,
        })
    return out


def _ret(c: list[float], i: int, j: int) -> float | None:
    if i < 0 or j >= len(c) or i >= j or c[i] <= 0:
        return None
    return round((c[j] / c[i] - 1) * 100, 2)


def analyze(df, pre_n: int = 5, post_n: int = 5, calendar: list[str] | None = None) -> dict:
    """df 需含 date / close。calendar 为市场交易日序列（强烈建议传指数日历）。"""
    dates = [str(x) for x in df["date"].tolist()]
    close = [float(x) for x in df["close"].tolist()]
    if len(close) < 30:
        raise ValueError("样本不足 30 个交易日")

    cal = [str(x) for x in calendar] if calendar else dates
    own_cal = not calendar
    holidays = find_holidays(cal)
    rows: list[dict] = []
    missing: list[str] = []
    for h in holidays:
        # 个股自身的节前最后交易日 / 节后首个交易日（停牌时会更靠外）
        pre_end = bisect_left(dates, h["closed_start"]) - 1
        post_i = bisect_right(dates, h["closed_end"])
        pre_start = pre_end - pre_n
        post_end = post_i + post_n - 1
        if pre_end < 0 or post_i >= len(close):
            missing.append(f"{h['label']}（该股区间外）")
            continue
        if pre_start < 0 or post_end >= len(close):
            need = []
            if pre_start < 0:
                need.append(f"节前缺 {pre_n - pre_end} 天")
            if post_end >= len(close):
                need.append(f"节后缺 {post_end - (len(close) - 1)} 天")
            missing.append(f"{h['label']}（{'，'.join(need)}）")
            continue

        note = ""
        if dates[pre_end] != h["pre_open"]:
            note = f"节前停牌（最后交易日 {dates[pre_end]}，市场 {h['pre_open']}）"
        if dates[post_i] != h["next_open"]:
            lag = bisect_right(cal, dates[post_i]) - bisect_right(cal, h["next_open"])
            note = (note + "；" if note else "") + f"复牌滞后 {lag} 个交易日（停牌）"

        rows.append({
            "label": h["label"], "name": h["name"], "year": h["year"],
            "closed": f"{h['closed_start']}~{h['closed_end']}",
            "pre_date": dates[pre_end], "post_date": dates[post_i],
            "pre_ret": _ret(close, pre_start, pre_end),
            "gap_ret": _ret(close, pre_end, post_i),          # 节后首日（含假期跳空）
            "post_ret": _ret(close, post_i, post_end),        # 节后 post_n 日
            "cross_ret": _ret(close, pre_start, post_end),    # 跨节合计
            "suspended": bool(note),
            "note": note,
        })
    return {"holidays": rows, "missing": missing,
            "pre_n": pre_n, "post_n": post_n, "own_calendar": own_cal,
            "bars": len(close), "start": dates[0], "end": dates[-1]}


def aggregate(per_stock: list[dict], pre_n: int, post_n: int) -> list[dict]:
    """把多只票的结果按节假日汇总：均涨跌、上涨占比、最好/最差。"""
    buckets: dict[str, list[dict]] = {}
    for item in per_stock:
        for h in item.get("holidays", []):
            # 顺序很重要：h 里有 name（节名），放前面，别把股票名覆盖掉
            buckets.setdefault(h["label"], []).append({**h, "code": item["code"], "name": item["name"]})

    out: list[dict] = []
    for label, rows in buckets.items():
        def avg(k):
            v = [r[k] for r in rows if r.get(k) is not None]
            return round(sum(v) / len(v), 2) if v else None

        def up_ratio(k):
            v = [r[k] for r in rows if r.get(k) is not None]
            return round(sum(1 for x in v if x > 0) / len(v) * 100, 1) if v else None

        def pick(k, best=True):
            v = [(r[k], r["name"]) for r in rows if r.get(k) is not None]
            if not v:
                return None
            v.sort(key=lambda x: x[0], reverse=best)
            return {"value": v[0][0], "name": v[0][1]}

        first = rows[0]
        ranked = sorted(
            [{k: r.get(k) for k in ("code", "name", "pre_ret", "gap_ret", "post_ret",
                                    "cross_ret", "suspended", "note")} for r in rows],
            key=lambda x: (x["cross_ret"] is None, -(x["cross_ret"] or 0)),
        )
        out.append({
            "label": label, "name": first["name"], "year": first["year"],
            "closed": first["closed"], "pre_date": first["pre_date"], "post_date": first["post_date"],
            "stocks": len(rows),
            "suspended": sum(1 for r in rows if r.get("suspended")),
            "pre_avg": avg("pre_ret"), "gap_avg": avg("gap_ret"),
            "post_avg": avg("post_ret"), "cross_avg": avg("cross_ret"),
            "gap_up": up_ratio("gap_ret"), "cross_up": up_ratio("cross_ret"),
            "gap_best": pick("gap_ret", True), "gap_worst": pick("gap_ret", False),
            "cross_best": pick("cross_ret", True), "cross_worst": pick("cross_ret", False),
            "rank": ranked,          # 该节全部股票，按跨节收益从高到低
        })

    order = {n: i for i, n in enumerate(HOLIDAY_NAMES)}
    out.sort(key=lambda r: (r["year"], order.get(r["name"], 99)))
    return out


def overall_rank(per_stock: list[dict]) -> list[dict]:
    """全部节假日合计的个股排行：谁是「过节涨最好」、谁是「过节跌最惨」。

    口径写清楚，避免误读：
    * 跨节均值 / 中位数：只在**参与了且有数**的节上平均，没数的节不计入也不补 0；
    * 胜率：跨节收益 > 0 的节数 / 参与节数；
    * 累计(简单相加)：各节 cross_ret 直接相加（节与节窗口可能有重叠，所以**不是复利、不是净值**，
      只用来排序看谁在节假日里更能赚钱）；
    * 最好 / 最惨：单节极值，带节名，便于回查；best3 / worst3 给前三个，看的是「稳不稳」——
      只有一节暴赚、其余全亏的票，均值会被那一节撑起来。
    """
    out: list[dict] = []
    for item in per_stock:
        hs = [h for h in item.get("holidays", []) if h.get("cross_ret") is not None]
        if not hs:
            continue
        cross = [h["cross_ret"] for h in hs]
        gaps = [h["gap_ret"] for h in hs if h.get("gap_ret") is not None]
        by_val = sorted(hs, key=lambda h: h["cross_ret"], reverse=True)
        best, worst = by_val[0], by_val[-1]
        wins = sum(1 for x in cross if x > 0)
        out.append({
            "code": item["code"], "name": item["name"],
            "n": len(hs),
            "cross_avg": round(sum(cross) / len(cross), 2),
            "cross_med": round(sorted(cross)[len(cross) // 2] if len(cross) % 2
                               else (sorted(cross)[len(cross) // 2 - 1] + sorted(cross)[len(cross) // 2]) / 2, 2),
            "gap_avg": round(sum(gaps) / len(gaps), 2) if gaps else None,
            "wins": wins,
            "win_rate": round(wins / len(cross) * 100, 1),
            "cross_sum": round(sum(cross), 2),
            "best": {"label": best["label"], "value": best["cross_ret"]},
            "worst": {"label": worst["label"], "value": worst["cross_ret"]},
            "best3": [{"label": h["label"], "value": h["cross_ret"],
                       "kind": h.get("kind", "domestic")} for h in by_val[:3]],
            "worst3": [{"label": h["label"], "value": h["cross_ret"],
                        "kind": h.get("kind", "domestic")} for h in by_val[::-1][:3]],
        })
    out.sort(key=lambda r: -r["cross_avg"])
    return out


KIND_CN = {"domestic": "国内休市", "foreign": "外盘休市"}


def merge_foreign(per_stock: list[dict], fx_stocks: list[dict]) -> list[dict]:
    """把外盘假日的结果并进同一份 per_stock（**不新增模式、不新增表**，只多一个 kind）。

    * 国内节：kind="domestic"，来自 find_holidays（真实休市缺口）；
    * 外盘节：kind="foreign"，外盘休市但 A 股照常开门，多一列「缺位期」收益；
    * 同一年同一个名字国内/外盘都有（如 2025 劳动节 美股 9 月 / A 股 5 月都叫劳动节），
      外盘那条加「（外盘）」后缀，否则汇总和排行会被并成一件事。
    """
    fx_by_code = {x["code"]: x for x in fx_stocks if "error" not in x}
    dom_labels = {h["label"] for item in per_stock for h in item.get("holidays", [])}
    # 外盘自己也同名不同日：2025 劳动节 = 5/1 德法休 + 9/1 美休，不加日期会被当成一件事
    fx_spans: dict[str, set] = {}
    for x in fx_stocks:
        for h in x.get("holidays", []):
            fx_spans.setdefault(h["label"], set()).add(h["closed"])
    for item in per_stock:
        dom = item.get("holidays", [])
        for h in dom:
            h["kind"] = "domestic"
        fx_rows = []
        for h in fx_by_code.get(item["code"], {}).get("holidays", []):
            row = dict(h)
            row["kind"] = "foreign"
            if row["label"] in dom_labels or len(fx_spans.get(row["label"], ())) > 1:
                mmdd = str(row.get("closed", ""))[5:10].replace("-", "/")
                row["label"] = f"{row['label']}·{mmdd}"
            fx_rows.append(row)
        item["holidays"] = sorted(dom + fx_rows, key=lambda h: (h["pre_date"], h["kind"]))
        item["holiday_count"] = len(item["holidays"])
        item["fx_count"] = len(fx_rows)
    return per_stock


def aggregate_all(per_stock: list[dict], pre_n: int, post_n: int) -> list[dict]:
    """国内节 + 外盘节合并后按事件汇总（kind 区分），一次跑完一张表。"""
    buckets: dict[tuple, list[dict]] = {}
    for item in per_stock:
        for h in item.get("holidays", []):
            key = (h["label"], h.get("closed", ""), h.get("kind", "domestic"))
            # 行里的 name 会被股票名覆盖（排行要用股票名），节名单独存 hname
            buckets.setdefault(key, []).append({**h, "code": item["code"],
                                                "name": item["name"], "hname": h.get("name")})

    out: list[dict] = []
    for (label, closed, kind), rows in buckets.items():
        def avg(k):
            v = [r[k] for r in rows if r.get(k) is not None]
            return round(sum(v) / len(v), 2) if v else None

        def up_ratio(k):
            v = [r[k] for r in rows if r.get(k) is not None]
            return round(sum(1 for x in v if x > 0) / len(v) * 100, 1) if v else None

        def pick(k, best=True):
            v = [(r[k], r["name"]) for r in rows if r.get(k) is not None]
            if not v:
                return None
            v.sort(key=lambda x: x[0], reverse=best)
            return {"value": v[0][0], "name": v[0][1]}

        first = rows[0]
        ranked = sorted(
            [{k: r.get(k) for k in ("code", "name", "pre_ret", "off_ret", "gap_ret",
                                    "post_ret", "cross_ret", "suspended", "note")} for r in rows],
            key=lambda x: (x["cross_ret"] is None, -(x["cross_ret"] or 0)),
        )
        out.append({
            "label": label, "kind": kind, "kind_cn": KIND_CN.get(kind, kind),
            "hname": first.get("hname"),
            "year": first.get("year"), "closed": closed,
            "markets": first.get("markets"), "days": first.get("days"),
            "pre_date": first.get("pre_date"), "post_date": first.get("post_date"),
            "stocks": len(rows),
            "suspended": sum(1 for r in rows if r.get("suspended")),
            "shared": bool(first.get("shared_closed")),
            "weekend": bool(first.get("weekend_only")),
            "pre_avg": avg("pre_ret"), "gap_avg": avg("gap_ret"),
            "off_avg": avg("off_ret") if kind == "foreign" else None,
            "post_avg": avg("post_ret"), "cross_avg": avg("cross_ret"),
            "gap_up": up_ratio("gap_ret"), "cross_up": up_ratio("cross_ret"),
            "gap_best": pick("gap_ret", True), "gap_worst": pick("gap_ret", False),
            "cross_best": pick("cross_ret", True), "cross_worst": pick("cross_ret", False),
            "rank": ranked,          # 该事件全部股票，按跨节收益从高到低
        })
    out.sort(key=lambda r: (str(r["pre_date"]), 0 if r["kind"] == "domestic" else 1))
    return out
