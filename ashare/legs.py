"""波段腿（legs）：把走势切成「一次涨」「一次跌」，再只留够大的那几段。

回答的问题和「涨跌频率排行」不同：那个数的是**单日**涨跌天数（一天算一次），
这里数的是**一整段**——从上一个拐点到这一个拐点累计走了多少，一天涨 1% 连着涨 10 天
算一段 +10%，不算 10 次。

分段规则（ZigZag，直接复用 `ashare/extremes.zigzag`，只用收盘价）：
1. 上涨段里，收盘价从段内最高点**回落够 z%** 才算这段结束、那个最高点成为拐点；
2. 下跌段里，收盘价从段内最低点**反弹够 z%** 才算这段结束；
3. 死抠这句话：「某个小区间跌/涨幅不超过 z% 就并入上一段」。
   例如区间起点 0、随后三天走到 +5%、+4%、+6%：从 +5% 回到 +4% 只回落了约 0.95%（相对 105），
   不到 z%，所以那 1 个点的回抽**不算一段下跌**，整段合并成「一次涨到 +6%」。
   —— 合并的判据是**相对上一个拐点的百分比**，不是百分点差，这样对任何价位的票都成立。
4. 区间末端还没反转够 z% 的那一段不确认，单独记成「当前段（未完成）」，不进次数统计。

达标判定：
- 上涨段幅度 ≥ x% → 记一次「达标涨」
- 下跌段幅度 ≥ y%（即跌幅 ≤ −y%）→ 记一次「达标跌」

披露（必须说清，否则就是隐性未来函数）：拐点要等反转 z% 之后才能确认，`lag` 就是
「事后几天才知道这是拐点」的平均天数。这个模块是**描述统计**（这段走势走过几次大波段），
不是能实时下单的信号；要可执行的版本看「波段收益排行」里的「确认交易」口径。
"""
from __future__ import annotations

from ashare import extremes as ext

TRADING_DAYS_PER_YEAR = 244


def _avg(vals):
    vals = [v for v in vals if v is not None]
    return round(sum(vals) / len(vals), 2) if vals else None


def legs_of(close: list[float], dates: list[str], z: float) -> list[dict]:
    """切成一段段「腿」，每段给方向、幅度、起止日与天数。"""
    peaks, troughs = ext.zigzag(close, z)
    pts = [{"idx": 0, "price": float(close[0]), "kind": "start"}]
    for e in sorted(peaks + troughs, key=lambda x: x["idx"]):
        if int(e["idx"]) == pts[-1]["idx"]:       # 起点本身就是极值，别重复成一个零长度段
            pts[-1] = {"idx": int(e["idx"]), "price": float(e["price"]),
                       "kind": "start" if len(pts) == 1 else e["kind"],
                       "confirm_idx": int(e["confirm_idx"])}
            continue
        pts.append({"idx": int(e["idx"]), "price": float(e["price"]), "kind": e["kind"],
                    "confirm_idx": int(e["confirm_idx"])})
    legs: list[dict] = []
    for a, b in zip(pts, pts[1:]):
        legs.append({
            "from_idx": a["idx"], "to_idx": b["idx"],
            "from_date": dates[a["idx"]], "to_date": dates[b["idx"]],
            "from_px": float(a["price"]), "to_px": float(b["price"]),
            "ret": (float(b["price"]) / float(a["price"]) - 1) * 100 if a["price"] else 0.0,
            "days": b["idx"] - a["idx"],
            "lag": int(b.get("confirm_idx", b["idx"])) - b["idx"],
        })
    return legs, pts


def analyze(df, x: float = 5.0, y: float = 5.0, z: float = 3.0, min_days: int = 30) -> dict:
    """df 需含 date / close；x=达标涨幅、y=达标跌幅、z=合并（反转确认）阈值，单位 %。"""
    dates = [str(v) for v in df["date"].tolist()]
    close = [float(v) for v in df["close"].tolist()]
    n = len(close)
    if n < max(2, min_days):
        raise ValueError(f"样本不足 {min_days} 个交易日（只有 {n} 天）")

    legs, pts = legs_of(close, dates, z)
    up = [l for l in legs if l["ret"] > 0]
    dn = [l for l in legs if l["ret"] < 0]
    hit_up = [l for l in up if l["ret"] >= x - 1e-9]
    hit_dn = [l for l in dn if l["ret"] <= -y + 1e-9]

    # 当前段：最后一个拐点 → 区间末收盘（还没反转够 z%，所以未确认）
    last = pts[-1]
    cur_ret = (close[-1] / last["price"] - 1) * 100 if last["price"] else 0.0
    cur = {"from_date": dates[last["idx"]], "from_px": round(last["price"], 2),
           "ret": round(cur_ret, 2), "days": n - 1 - last["idx"],
           "dir": "涨" if cur_ret > 0 else ("跌" if cur_ret < 0 else "平")}

    top_up = sorted(hit_up, key=lambda l: -l["ret"])[:3]
    top_dn = sorted(hit_dn, key=lambda l: l["ret"])[:3]
    years = n / TRADING_DAYS_PER_YEAR

    return {
        "days": n,
        "x": x, "y": y, "z": z,
        "legs": len(legs),
        "up_legs": len(up), "down_legs": len(dn),
        "up_hit": len(hit_up), "down_hit": len(hit_dn),
        "hit_total": len(hit_up) + len(hit_dn),
        "up_hit_year": round(len(hit_up) / years, 2) if years else 0.0,
        "down_hit_year": round(len(hit_dn) / years, 2) if years else 0.0,
        "avg_up": _avg([l["ret"] for l in up]),
        "avg_down": _avg([l["ret"] for l in dn]),
        "avg_hit_up": _avg([l["ret"] for l in hit_up]),
        "avg_hit_down": _avg([l["ret"] for l in hit_dn]),
        "max_up": round(max((l["ret"] for l in hit_up), default=0.0), 2),
        "max_down": round(min((l["ret"] for l in hit_dn), default=0.0), 2),
        "sum_up": round(sum(l["ret"] for l in up), 2),
        "sum_down": round(sum(l["ret"] for l in dn), 2),
        "avg_up_days": _avg([l["days"] for l in up]),
        "avg_down_days": _avg([l["days"] for l in dn]),
        "avg_lag": _avg([l["lag"] for l in legs]),
        "up_share": round(len(hit_up) / len(hit_up + hit_dn) * 100, 1) if (hit_up or hit_dn) else None,
        "range_ret": round((close[-1] / close[0] - 1) * 100, 2),
        # 已确认各段覆盖到的位置（最后一个拐点）相对起点；再叠上当前段才等于 range_ret
        "covered_ret": round((last["price"] / close[0] - 1) * 100, 2) if close[0] else 0.0,
        "cur": cur,
        "top_up": [{"from": l["from_date"], "to": l["to_date"], "ret": round(l["ret"], 2),
                    "days": l["days"]} for l in top_up],
        "top_down": [{"from": l["from_date"], "to": l["to_date"], "ret": round(l["ret"], 2),
                      "days": l["days"]} for l in top_dn],
        "last": round(close[-1], 2),
        "start": dates[0], "end": dates[-1],
        "series": legs,
    }


SORTS = ("hit_total", "up_hit", "down_hit", "max_up", "max_down",
         "avg_hit_up", "avg_hit_down", "range_ret", "legs")


def passes(r: dict, min_hits: int) -> bool:
    return int(r.get("hit_total") or 0) >= int(min_hits or 0)
