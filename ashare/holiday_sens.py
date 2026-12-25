"""节假日敏感度排行：同样一批跨节样本，换个问题问——**它到底有多容易被节假日拉动**。

口径与 `holidays.analyze` / `holiday_hits` 完全同源（同一个 `cross_ret`，不另算价格），
区别只在于排序的主指标：

* **敏感度 S = 平均 |跨节涨跌|%**：每过一次节，平均被拉动多少（不分方向）。
  这是主排序——一只票逢节必涨 5% 和逢节必跌 5%，敏感度一样都是 5，方向交给胜率。
* **首日敏感度 = 平均 |节后首日跳空|%**：假期消息一次性定价那一下有多狠，
  和 S 分开列：有的票节前就开始动，有的票只在复牌那天跳。
* **命中率（±x%/y%）**：样本里真正动过 `≥+x%` 或 `≤−y%` 的比例，回答"它到底动不动"。
* **节假日胜率**：跨节收益 > 0 的比例，回答"方向偏不偏"。
* **总市值**：来自全市场快照（元 → 亿元）；取不到就留空，不猜。

三条一起看才不会误判：敏感度高但胜率 50% ≈ 赌硬币，只是硬币抛得高；
命中率 90% 但敏感度 2% ≈ 每次都动，但动的那点钱不够付手续费。
"""
from __future__ import annotations

SORT_KEYS = {
    "sens": "敏感度（平均 |跨节|%）",
    "sens_gap": "首日敏感度（平均 |节后首日|%）",
    "win": "节假日胜率",
    "hit": "命中率（±x%/y%）",
    "avg": "平均跨节涨跌（带方向）",
    "mcap": "总市值",
    "max": "最强单节",
    "min": "最弱单节",
    "n": "参与节数",
}


def _round(v, nd: int = 2):
    return None if v is None else round(float(v), nd)


def _mean(vals: list[float]) -> float | None:
    return sum(vals) / len(vals) if vals else None


def summarize(per_stock: list[dict], up_pct: float, down_pct: float,
              sort: str = "sens", caps: dict | None = None,
              min_n: int = 5) -> list[dict]:
    """per_stock: [{code,name,holidays:[{label,cross_ret,gap_ret,kind}]}] → 敏感度排行。

    caps: {code: 总市值(元)}，来自全市场快照；缺失就留 None。
    min_n: 参与节数下限——2 个节的"平均绝对涨幅"能轻易排到第一，那是噪声不是敏感。
    """
    up_thr = float(up_pct)
    dn_thr = -abs(float(down_pct))
    caps = caps or {}
    rows: list[dict] = []
    for item in per_stock or []:
        code = item.get("code")
        if not code:
            continue
        hs = [h for h in item.get("holidays", []) if h.get("cross_ret") is not None]
        n = len(hs)
        if n == 0 or n < max(1, int(min_n)):
            continue
        cross = [float(h["cross_ret"]) for h in hs]
        gaps = [abs(float(h["gap_ret"])) for h in hs if h.get("gap_ret") is not None]
        up_hits = sum(1 for v in cross if v >= up_thr)
        dn_hits = sum(1 for v in cross if v <= dn_thr)
        wins = sum(1 for v in cross if v > 0)
        absv = [abs(v) for v in cross]
        best = max(hs, key=lambda h: h["cross_ret"])
        worst = min(hs, key=lambda h: h["cross_ret"])
        cap = caps.get(code)
        rows.append({
            "code": code, "name": item.get("name", ""), "n": n,
            "sens": _round(_mean(absv)),
            "sens_gap": _round(_mean(gaps)),
            "avg": _round(_mean(cross)),
            "win": _round(wins / n * 100, 1),
            "up_hits": up_hits, "up_freq": _round(up_hits / n * 100),
            "down_hits": dn_hits, "down_freq": _round(dn_hits / n * 100),
            "hit_freq": _round((up_hits + dn_hits) / n * 100),
            "max_ret": _round(best["cross_ret"]), "max_label": best.get("label", ""),
            "min_ret": _round(worst["cross_ret"]), "min_label": worst.get("label", ""),
            "up_dom": sum(1 for h, v in zip(hs, cross) if v >= up_thr and h.get("kind") != "foreign"),
            "up_fx": sum(1 for h, v in zip(hs, cross) if v >= up_thr and h.get("kind") == "foreign"),
            "down_dom": sum(1 for h, v in zip(hs, cross) if v <= dn_thr and h.get("kind") != "foreign"),
            "down_fx": sum(1 for h, v in zip(hs, cross) if v <= dn_thr and h.get("kind") == "foreign"),
            "mcap": _round(cap / 1e8) if cap else None,
        })
    return sort_rows(rows, sort)


def sort_rows(rows: list[dict], sort: str = "sens") -> list[dict]:
    key = sort if sort in SORT_KEYS else "sens"
    if key == "sens":
        rows.sort(key=lambda r: (-(r["sens"] or 0), -(r["n"] or 0)))
    elif key == "sens_gap":
        rows.sort(key=lambda r: (-(r["sens_gap"] or 0), -(r["n"] or 0)))
    elif key == "win":
        rows.sort(key=lambda r: (-(r["win"] or 0), -(r["sens"] or 0)))
    elif key == "hit":
        rows.sort(key=lambda r: (-(r["hit_freq"] or 0), -(r["sens"] or 0)))
    elif key == "avg":
        rows.sort(key=lambda r: -(r["avg"] or 0))
    elif key == "mcap":
        rows.sort(key=lambda r: -(r["mcap"] or 0))
    elif key == "max":
        rows.sort(key=lambda r: -(r["max_ret"] or 0))
    elif key == "min":
        rows.sort(key=lambda r: (r["min_ret"] or 0))
    elif key == "n":
        rows.sort(key=lambda r: (-(r["n"] or 0), -(r["sens"] or 0)))
    return rows


def overview(rows: list[dict]) -> dict:
    if not rows:
        return {"stocks": 0, "samples": 0, "up_hits": 0, "down_hits": 0,
                "med_sens": None, "med_win": None, "avg_sens": None, "mcap_sum": None}
    sens = sorted(r["sens"] for r in rows if r["sens"] is not None)
    win = sorted(r["win"] for r in rows if r["win"] is not None)
    caps = [r["mcap"] for r in rows if r.get("mcap")]
    mid = (lambda xs: xs[len(xs) // 2] if len(xs) % 2 else round((xs[len(xs) // 2 - 1] + xs[len(xs) // 2]) / 2, 2))
    return {
        "stocks": len(rows),
        "samples": sum(r["n"] for r in rows),
        "up_hits": sum(r["up_hits"] for r in rows),
        "down_hits": sum(r["down_hits"] for r in rows),
        "med_sens": mid(sens) if sens else None,
        "med_win": mid(win) if win else None,
        "avg_sens": _round(_mean([r["sens"] for r in rows if r["sens"] is not None])),
        "mcap_sum": _round(sum(caps)) if caps else None,
    }
