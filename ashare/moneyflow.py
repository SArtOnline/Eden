# -*- coding: utf-8 -*-
"""板块「历史年度 / 月度资金流」——纯本地聚合，不依赖任何在线接口。

数据源（全部本机已落盘，可复核）：
  data/kline/{code}_qfq.csv          个股前复权日线（date,open,close,high,low,volume,amount,turnover,name,source）
  data/cache/stock_industry_sina.json  代码 → 新浪行业（tools/fetch_industry_sina.py）
  data/cache/stock_industry.json       代码 → 东财二级行业（tools/fetch_industry.py，抓到则优先）

口径（前端与 README 必须一致，不得混称）：
  1) 方向性成交量 dvol（主指标，万手）：对每只股每个交易日取 volume × sign(当日涨跌)，
     涨为正、跌为负、平为 0，再按「月 × 行业」求和。含义是「上涨日成交量 − 下跌日成交量」，
     即放量上涨占优为正（资金偏流入），放量下跌占优为负（资金偏流出）。
     成交量不受复权影响，跨股跨期严格可比，所以用它做主线。
  2) 成交额 amt（亿元）：优先用 CSV 里的真实 amount（元）；缺失时用 前复权收盘价 × 成交量(手) × 100 估算。
     估算比例实时统计并在界面标出，只有真实 amount 占满的格子才等同于「真实成交额」。
  3) 涨跌幅 ret：行业成交额加权月涨跌（每只票月内首收到末收涨幅，按该票当月权重加权）。

  重要：dvol 不是东财「主力净额 / 超大单净额」，没有单笔金额拆分；东财板块日资金流历史接口
  只返回约 120 个交易日，做不了多年对比，所以这里用本地量价自建口径。
"""
from __future__ import annotations

import csv
import json
import os
import threading
import time

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KLINE_DIR = os.path.join(BASE, "data", "kline")
IND_FILE = os.path.join(BASE, "data", "cache", "stock_industry.json")
IND_SINA = os.path.join(BASE, "data", "cache", "stock_industry_sina.json")
MF_FILE = os.path.join(BASE, "data", "cache", "sector_mf.json")
SNAP_FILE = os.path.join(BASE, "data", "cache", "snapshot.json")

_LOCK = threading.Lock()

# ---------------------------------------------------------------- 行业映射


def industry_map(force: bool = False) -> dict[str, str]:
    """code -> 行业名。优先级：东财二级行业 → 新浪行业 → snapshot(100 只)。"""
    m: dict[str, str] = {}
    if os.path.exists(SNAP_FILE):
        try:
            d = json.load(open(SNAP_FILE, encoding="utf-8"))
            rows = d if isinstance(d, list) else (d.get("rows") or d.get("items") or [])
            if isinstance(rows, dict):
                rows = list(rows.values())
            for it in rows:
                if isinstance(it, dict) and it.get("code") and it.get("industry"):
                    m[str(it["code"])] = str(it["industry"]).strip()
        except Exception:  # noqa: BLE001
            pass
    for fp in (IND_SINA, IND_FILE):
        if os.path.exists(fp):
            try:
                d = json.load(open(fp, encoding="utf-8"))
                for code, v in (d.get("rows") or {}).items():
                    ind = (v.get("industry") or "").strip()
                    if ind and ind not in ("-", "—"):
                        m[code] = ind
            except Exception:  # noqa: BLE001
                pass
    return m


def industry_sources() -> dict:
    out: dict = {}
    for key, fp in (("sina", IND_SINA), ("em", IND_FILE)):
        item = {"file": fp if os.path.exists(fp) else None, "stocks": 0,
                "industries": 0, "saved": None}
        if item["file"]:
            try:
                d = json.load(open(fp, encoding="utf-8"))
                rows = d.get("rows") or {}
                item["stocks"] = d.get("n") or len(rows)
                item["industries"] = d.get("industries") or len(
                    {v.get("industry") for v in rows.values() if v.get("industry")})
                item["saved"] = d.get("saved")
            except Exception:  # noqa: BLE001
                pass
        out[key] = item
    final = industry_map()
    out["final"] = {"stocks": len(final), "industries": len(set(final.values())),
                    "prefer": "东财二级行业" if out["em"]["stocks"] else "新浪行业"}
    return out


def industry_source() -> dict:
    src = industry_sources()
    f = src["final"]
    return {"file": (src["em"]["file"] or src["sina"]["file"]), "stocks": f["stocks"],
            "industries": f["industries"], "prefer": f["prefer"],
            "ready": f["stocks"] >= 1000, "detail": src}


# ---------------------------------------------------------------- 构建

JOB = {"id": None, "state": "idle", "done": 0, "total": 0, "msg": "", "t0": None, "saved": None}


def status() -> dict:
    return dict(JOB)


def _new_cell() -> dict:
    return {"amt": 0.0, "amt_real": 0.0, "dvol": 0.0, "retw": 0.0, "w": 0.0, "n": 0}


def _flush(store: dict, ind: str, ym: str, cell_acc: dict,
           first: float | None, last: float | None) -> None:
    if cell_acc["n"] <= 0 or cell_acc["amt"] <= 0:
        return
    ret = (last / first - 1.0) * 100.0 if (first and last and first > 0) else None
    tgt = store.setdefault(ind, {}).setdefault(ym, _new_cell())
    tgt["amt"] += cell_acc["amt"]
    tgt["amt_real"] += cell_acc["amt_real"]
    tgt["dvol"] += cell_acc["dvol"]
    tgt["n"] += 1
    if ret is not None:
        tgt["retw"] += ret * cell_acc["amt"]
        tgt["w"] += cell_acc["amt"]


def build(progress=None) -> dict:
    inds = industry_map()
    files = [f for f in os.listdir(KLINE_DIR) if f.endswith("_qfq.csv")] if os.path.isdir(KLINE_DIR) else []
    files = sorted(f for f in files if not f.startswith("idx_"))
    total = len(files)
    with _LOCK:
        JOB.update({"state": "running", "done": 0, "total": total, "msg": "扫描个股日线…",
                    "t0": time.time(), "saved": None})
    store: dict[str, dict[str, dict]] = {}
    last_ref = [""]
    skipped = 0
    t0 = time.time()
    for i, fn in enumerate(files, 1):
        code = fn.split("_")[0]
        ind = inds.get(code)
        if not ind:
            skipped += 1
        else:
            try:
                _scan_one(os.path.join(KLINE_DIR, fn), ind, store, last_ref)
            except Exception:  # noqa: BLE001
                skipped += 1
        if progress and i % 200 == 0:
            progress(i, total)
        with _LOCK:
            JOB["done"] = i
            if i % 300 == 0:
                JOB["msg"] = f"{i}/{total} 只，用时 {time.time() - t0:.0f}s"

    out_ind: dict[str, dict] = {}
    for ind, months in store.items():
        rows = {}
        for ym, c in months.items():
            if c["amt"] <= 0:
                continue
            rows[ym] = {
                "amt": round(c["amt"] / 1e8, 2),
                "real": round(c["amt_real"] / c["amt"], 3) if c["amt"] > 0 else 0.0,
                "dvol": round(c["dvol"] / 1e4, 1),
                "ret": round(c["retw"] / c["w"], 3) if c["w"] > 0 else None,
                "n": c["n"],
            }
        if rows:
            out_ind[ind] = rows
    used = sorted({ym for v in out_ind.values() for ym in v})
    month_total: dict[str, float] = {}
    for v in out_ind.values():
        for ym, c in v.items():
            month_total[ym] = round(month_total.get(ym, 0.0) + c["amt"], 1)
    tot_amt = sum(c["amt"] for v in out_ind.values() for c in v.values())
    tot_real = sum(c["amt"] * c["real"] for v in out_ind.values() for c in v.values())
    payload = {
        "saved": time.strftime("%Y-%m-%d %H:%M"),
        "months": used,
        "month_total": month_total,
        "month_range": [used[0], used[-1]] if used else [],
        "last_kline_date": last_ref[0],
        "stocks_scanned": total - skipped,
        "stocks_skipped": skipped,
        "industries": out_ind,
        "calc_seconds": round(time.time() - t0, 1),
        "real_amount_pct": round(tot_real / tot_amt * 100, 1) if tot_amt > 0 else 0.0,
        "industry_prefer": industry_sources()["final"]["prefer"],
        "basis": "方向性成交量(volume×sign(日涨跌)) + 成交额(真实 amount 优先) + 成交额加权月涨跌；非主力净额",
    }
    os.makedirs(os.path.dirname(MF_FILE), exist_ok=True)
    tmp = MF_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False)
    os.replace(tmp, MF_FILE)
    with _LOCK:
        JOB.update({"state": "done", "done": total,
                    "msg": f"完成：{len(out_ind)} 个行业 / {len(used)} 个月", "saved": payload["saved"]})
    return {k: v for k, v in payload.items() if k != "industries"}


def _scan_one(fp: str, ind: str, store: dict, last_ref: list) -> None:
    rows: list[list[str]] = []
    with open(fp, encoding="utf-8-sig", newline="") as f:
        rd = csv.reader(f)
        head = next(rd, None)
        if not head or "date" not in (head[0] or ""):
            return
        for row in rd:
            if len(row) >= 7 and len(row[0]) >= 10:
                rows.append(row)
    if not rows:
        return
    # 成交量单位（手 / 股）判定——一个文件里可能混着两种口径（不同数据源重抓的区间）：
    #   1) 有真实 amount 的行：amount ÷ (close × vol) ≈100 → 手；≈1 → 股（精确锚点）
    #   2) 无 amount 的行：从后往前以最近已知单位为基准，成交量出现 20~5000 倍跳变即判为换口径
    #   3) 兜底：按「手」算出的日成交额 > 5000 亿（A 股单票单日从未接近）一律判为「股」
    n = len(rows)
    units: list[float | None] = [None] * n
    vraws: list[float] = [0.0] * n
    closes: list[float] = [0.0] * n
    for i, row in enumerate(rows):
        try:
            c = float(row[2])
            v = float(row[5] or 0.0)
        except (TypeError, ValueError):
            continue
        if c <= 0:
            continue
        closes[i] = c
        vraws[i] = v
        try:
            a = float(row[6] or 0)
        except (TypeError, ValueError):
            a = 0.0
        if a > 0 and v > 0:
            units[i] = 1.0 if (a / (c * v)) < 10 else 100.0
    cur = next((u for u in reversed(units) if u is not None), None)
    if cur is None:
        cur = 100.0
    for i in range(n - 1, -1, -1):
        if units[i] is not None:
            cur = units[i]
            continue
        v, vnext = vraws[i], (vraws[i + 1] if i + 1 < n else 0.0)
        if v > 0 and vnext > 0:
            r = v / vnext
            if 20.0 <= r <= 5000.0:
                cur = 1.0 if cur == 100.0 else 100.0
            elif 1 / 5000.0 <= r <= 1 / 20.0:
                cur = 1.0 if cur == 100.0 else 100.0
        units[i] = cur
    for i in range(n):
        if closes[i] > 0 and vraws[i] > 0:
            est = closes[i] * vraws[i] * 100.0
            if est > 5e11 and (units[i] or 100.0) == 100.0:
                units[i] = 1.0

    acc = {"amt": 0.0, "amt_real": 0.0, "dvol": 0.0, "n": 0}
    first = None
    last = None
    prev = None
    cur = None
    for i, row in enumerate(rows):
        d = row[0]
        ym = d[:7]
        c = closes[i]
        if c <= 0:
            continue
        vraw = vraws[i]
        amt_real = 0.0
        try:
            if row[6]:
                amt_real = float(row[6])       # 真实成交额，单位：元
        except (TypeError, ValueError):
            amt_real = 0.0
        unit = units[i] or 100.0
        amt = amt_real if amt_real > 0 else c * vraw * 100.0 * unit / 100.0
        vol = vraw * unit / 100.0              # 统一折算成「手」
        if ym != cur:
            if cur is not None:
                _flush(store, ind, cur, acc, first, last)
            cur = ym
            acc = {"amt": 0.0, "amt_real": 0.0, "dvol": 0.0, "n": 0}
            first = c
            last = c
        if prev is not None and prev > 0:
            if c > prev:
                acc["dvol"] += vol
            elif c < prev:
                acc["dvol"] -= vol
        acc["amt"] += amt
        acc["amt_real"] += amt_real
        acc["n"] += 1
        last = c
        prev = c
        if d > last_ref[0]:
            last_ref[0] = d
    if cur is not None:
        _flush(store, ind, cur, acc, first, last)


# ---------------------------------------------------------------- 读取 / 汇总


def load(force: bool = False) -> dict | None:
    if force or not os.path.exists(MF_FILE):
        return None
    try:
        return json.load(open(MF_FILE, encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None


def summary(meta: dict) -> dict:
    if not meta:
        return {}
    inds = []
    for name, months in meta["industries"].items():
        yms = sorted(months)
        inds.append({"name": name, "months": len(yms), "from": yms[0], "to": yms[-1],
                     "amt": round(sum(v["amt"] for v in months.values()), 1),
                     "dvol": round(sum(v["dvol"] for v in months.values()), 1)})
    inds.sort(key=lambda x: -x["amt"])
    return {"saved": meta["saved"], "month_range": meta["month_range"],
            "last_kline_date": meta["last_kline_date"], "stocks": meta["stocks_scanned"],
            "skipped": meta["stocks_skipped"], "industries": inds, "basis": meta["basis"],
            "real_amount_pct": meta.get("real_amount_pct"),
            "industry_prefer": meta.get("industry_prefer"),
            "calc_seconds": meta.get("calc_seconds")}


def _wavg(cells: list[dict]) -> float | None:
    w = sum(c["amt"] for c in cells if c["ret"] is not None)
    if w <= 0:
        return None
    return sum(c["ret"] * c["amt"] for c in cells if c["ret"] is not None) / w


def series(meta: dict, name: str, view: str = "year") -> dict:
    months = meta["industries"].get(name) or {}
    if not months:
        return {"name": name, "view": view, "rows": [], "empty": True}
    mt = meta.get("month_total") or {}
    yms = sorted(months)
    if view == "month":
        rows = []
        for ym in yms:
            c = months[ym]
            tot = mt.get(ym) or 0
            rows.append({"key": ym, "ym": ym, "amt": c["amt"], "dvol": c["dvol"],
                         "ret": c["ret"], "n": c["n"], "real": c["real"],
                         "share": round(c["amt"] / tot * 100, 2) if tot > 0 else None})
        return {"name": name, "view": "month", "rows": rows, "unit": "亿元/万手"}
    if view == "year":
        by_year: dict[str, list[str]] = {}
        for ym in yms:
            by_year.setdefault(ym[:4], []).append(ym)
        rows = []
        for y in sorted(by_year):
            ms = by_year[y]
            cells = [months[m] for m in ms]
            amt = sum(c["amt"] for c in cells)
            real = sum(c["amt"] * c["real"] for c in cells) / amt if amt > 0 else 0
            tot = sum(mt.get(m) or 0 for m in ms)
            ret = _wavg(cells)
            rows.append({"key": y, "year": y, "months": len(ms),
                         "amt": round(amt, 1),
                         "dvol": round(sum(c["dvol"] for c in cells), 1),
                         "ret": round(ret, 3) if ret is not None else None,
                         "pos_months": sum(1 for c in cells if c["dvol"] > 0),
                         "real": round(real, 3),
                         "share": round(amt / tot * 100, 2) if tot > 0 else None})
        return {"name": name, "view": "year", "rows": rows, "unit": "亿元/万手"}
    # cal：跨年同月
    rows = []
    for mth in range(1, 13):
        key = f"{mth:02d}"
        cells = [(ym, months[ym]) for ym in yms if ym[5:7] == key]
        if not cells:
            rows.append({"key": f"{mth}月", "month": mth, "years": 0})
            continue
        dvols = [c["dvol"] for _, c in cells]
        rets = [c["ret"] for _, c in cells if c["ret"] is not None]
        amts = [c["amt"] for _, c in cells]
        sd = sorted(dvols)
        med = sd[len(sd) // 2] if len(sd) % 2 else (sd[len(sd) // 2 - 1] + sd[len(sd) // 2]) / 2
        rows.append({
            "key": f"{mth}月", "month": mth, "years": len(cells),
            "dvol_avg": round(sum(dvols) / len(dvols), 1),
            "dvol_med": round(med, 1),
            "dvol_sum": round(sum(dvols), 1),
            "dvol_pos_years": sum(1 for d in dvols if d > 0),
            "dvol_max": round(max(dvols), 1), "dvol_min": round(min(dvols), 1),
            "ret_avg": round(sum(rets) / len(rets), 3) if rets else None,
            "ret_pos_years": sum(1 for r in rets if r > 0),
            "ret_med": round(sorted(rets)[len(rets) // 2], 3) if rets else None,
            "amt_avg": round(sum(amts) / len(amts), 1),
            "detail": [{"ym": ym, "dvol": c["dvol"], "ret": c["ret"]}
                       for ym, c in sorted(cells)],
        })
    return {"name": name, "view": "cal", "rows": rows, "unit": "万手/亿元"}


def rank(meta: dict, month: int | None = None, year: str | None = None,
         by: str = "dvol_avg", top: int = 30, order: str = "desc") -> dict:
    mt = meta.get("month_total") or {}
    items = []
    for name, months in meta["industries"].items():
        yms = [ym for ym in months if (not year or ym[:4] == year)
               and (month is None or int(ym[5:7]) == month)]
        if not yms:
            continue
        cells = [months[m] for m in yms]
        amt = sum(c["amt"] for c in cells)
        dvol = sum(c["dvol"] for c in cells)
        tot = sum(mt.get(m) or 0 for m in yms)
        ret = _wavg(cells)
        items.append({"name": name, "months": len(yms), "amt": round(amt, 1),
                      "dvol": round(dvol, 1),
                      "dvol_avg": round(dvol / len(yms), 1),
                      "share": round(amt / tot * 100, 2) if tot > 0 else None,
                      "ret": round(ret, 3) if ret is not None else None,
                      "pos_years": sum(1 for c in cells if c["dvol"] > 0)})
    key = {"dvol": "dvol", "amt": "amt", "ret": "ret", "dvol_avg": "dvol_avg",
           "share": "share"}.get(by, "dvol_avg")
    items.sort(key=lambda x: (x[key] is None,
                              -(x[key] or 0) if order == "desc" else (x[key] or 0)))
    return {"month": month, "year": year, "by": by, "total": len(items), "rows": items[:top]}


def month_matrix(meta: dict, name: str) -> dict:
    months = meta["industries"].get(name) or {}
    years: dict[str, dict] = {}
    for ym, c in months.items():
        y, m = ym[:4], int(ym[5:7])
        d = years.setdefault(y, {"year": y, "cells": [None] * 13, "amt": 0.0, "dvol": 0.0})
        d["cells"][m] = {"dvol": c["dvol"], "ret": c["ret"]}
        d["amt"] += c["amt"]
        d["dvol"] += c["dvol"]
    rows = []
    for y in sorted(years):
        d = years[y]
        rows.append({"year": y, "cells": d["cells"][1:],
                     "amt": round(d["amt"], 1), "dvol": round(d["dvol"], 1)})
    return {"name": name, "rows": rows, "unit": "万手"}


def start_build() -> dict:
    with _LOCK:
        if JOB["state"] == "running":
            return {"ok": False, "error": "正在构建中", "id": JOB["id"]}
        jid = os.urandom(4).hex()
        JOB.update({"id": jid, "state": "running", "done": 0, "total": 0,
                    "msg": "准备中…", "t0": time.time(), "saved": None})

    def _run():
        try:
            build()
        except Exception as e:  # noqa: BLE001
            with _LOCK:
                JOB.update({"state": "error", "msg": f"失败：{e}"})

    threading.Thread(target=_run, daemon=True).start()
    return {"ok": True, "id": jid}
