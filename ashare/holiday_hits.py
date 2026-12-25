"""节假日涨跌幅命中排行：每只票在「所有节假日事件」里，跨节涨跌超过 ±x% 的次数与频率。

为什么单独一个口径：节假日涨跌那张表回答的是"每个节怎么样"（按节横向看），
这里回答的是"每只票在节假日这件事上到底动不动"（按票纵向数）——同一只票 15 个节
里 12 个都在 ±3% 以上，和只动了 2 个的票，是完全两种性格。

口径（与 holidays.analyze 的 cross_ret 完全一致，不另算一套）：

* 一个「节假日事件」= 一个节（国内按真实休市缺口，外盘按日历规则）在一只票上的那一段；
* **上涨命中**：该事件 `cross_ret >= up_pct`；
* **下跌命中**：该事件 `cross_ret <= -down_pct`（注意入参 down_pct 是正数，比较时取负）；
* 频率 = 命中次数 ÷ 该票参与的有效节数（没算出收益的节不计入分母，也不补 0）；
* 平均跨节 = 所有有效节的 cross_ret 简单平均（不是净值，节与节窗口可能重叠）。

不预测、不补值：样本不足（<2 个有效节）的票照样输出，但 `n` 会写明参与节数，
排序时用户自己看得见它是"1 中 1"。这一点比好看重要。
"""
from __future__ import annotations

SORT_KEYS = {
    "up": "上涨命中次数",
    "up_freq": "上涨命中频率",
    "down": "下跌命中次数",
    "down_freq": "下跌命中频率",
    "total": "命中合计次数（涨+跌）",
    "total_freq": "命中合计频率",
    "avg": "平均跨节涨跌",
    "max": "最强单节",
    "min": "最弱单节",
}


def _freq(hit: int, n: int) -> float:
    return round(hit / n * 100, 2) if n else 0.0


def summarize(per_stock: list[dict], up_pct: float, down_pct: float,
              sort: str = "up") -> list[dict]:
    """per_stock: [{code,name,holidays:[{label,cross_ret,kind,closed,...}]}] → 排行行。"""
    up_thr = float(up_pct)
    down_thr = -abs(float(down_pct))
    rows: list[dict] = []
    for item in per_stock:
        hs = [h for h in item.get("holidays", []) if h.get("cross_ret") is not None]
        if not hs:
            continue
        n = len(hs)
        ups = [h for h in hs if h["cross_ret"] >= up_thr]
        dns = [h for h in hs if h["cross_ret"] <= down_thr]
        best = max(hs, key=lambda h: h["cross_ret"])
        worst = min(hs, key=lambda h: h["cross_ret"])
        avg = round(sum(h["cross_ret"] for h in hs) / n, 2)
        rows.append({
            "code": item["code"], "name": item.get("name", ""),
            "n": n,
            "up_hits": len(ups), "up_freq": _freq(len(ups), n),
            "down_hits": len(dns), "down_freq": _freq(len(dns), n),
            "total_hits": len(ups) + len(dns),
            "total_freq": _freq(len(ups) + len(dns), n),
            "cross_avg": avg,
            "max_ret": best["cross_ret"], "max_label": best.get("label", ""),
            "min_ret": worst["cross_ret"], "min_label": worst.get("label", ""),
            # 国内节 / 外盘假 各命中几次：同一只票对两套日历的敏感度经常差很远
            "up_dom": sum(1 for h in ups if h.get("kind", "domestic") == "domestic"),
            "up_fx": sum(1 for h in ups if h.get("kind") == "foreign"),
            "down_dom": sum(1 for h in dns if h.get("kind", "domestic") == "domestic"),
            "down_fx": sum(1 for h in dns if h.get("kind") == "foreign"),
            "up_labels": [h.get("label", "") for h in sorted(ups, key=lambda h: -h["cross_ret"])][:6],
            "down_labels": [h.get("label", "") for h in sorted(dns, key=lambda h: h["cross_ret"])][:6],
        })
    return sort_rows(rows, sort)


def sort_rows(rows: list[dict], sort: str = "up") -> list[dict]:
    """默认按命中次数排——次数比频率更稳：只参与 2 个节的票，频率能到 100%。"""
    key = sort if sort in SORT_KEYS else "up"
    if key == "up":
        rows.sort(key=lambda r: (-r["up_hits"], -r["up_freq"], -r["cross_avg"]))
    elif key == "up_freq":
        rows.sort(key=lambda r: (-r["up_freq"], -r["up_hits"], -r["cross_avg"]))
    elif key == "down":
        rows.sort(key=lambda r: (-r["down_hits"], -r["down_freq"], r["cross_avg"]))
    elif key == "down_freq":
        rows.sort(key=lambda r: (-r["down_freq"], -r["down_hits"], r["cross_avg"]))
    elif key == "total":
        rows.sort(key=lambda r: (-r["total_hits"], -r["total_freq"], -r["cross_avg"]))
    elif key == "total_freq":
        rows.sort(key=lambda r: (-r["total_freq"], -r["total_hits"], -r["cross_avg"]))
    elif key == "avg":
        rows.sort(key=lambda r: -r["cross_avg"])
    elif key == "max":
        rows.sort(key=lambda r: -r["max_ret"])
    elif key == "min":
        rows.sort(key=lambda r: r["min_ret"])
    return rows


def overview(rows: list[dict], up_pct: float, down_pct: float) -> dict:
    """榜单级别的总览：一共多少票、多少次事件、命中率中位数。"""
    if not rows:
        return {"stocks": 0, "events": 0, "up_hits": 0, "down_hits": 0,
                "up_pct": up_pct, "down_pct": down_pct, "med_freq": 0.0}
    events = sum(r["n"] for r in rows)
    freqs = sorted(r["total_freq"] for r in rows)
    mid = freqs[len(freqs) // 2]
    return {
        "stocks": len(rows), "events": events,
        "up_hits": sum(r["up_hits"] for r in rows),
        "down_hits": sum(r["down_hits"] for r in rows),
        "up_pct": up_pct, "down_pct": down_pct,
        "med_freq": mid,
    }
