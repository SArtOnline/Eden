# -*- coding: utf-8 -*-
"""独立复核（v3）：加停牌/缺口过滤后重新对拍。"""
import json, urllib.request
from datetime import date
import pandas as pd

K = r"data/kline"
THIS_YEAR = 2026
MAXGAP = 12

def manual(code, month, day, x, tol=7):
    df = pd.read_csv(rf"{K}\{code}_qfq.csv", dtype={"date": str}).sort_values("date").reset_index(drop=True)
    idx = pd.to_datetime(df["date"])
    close = df["close"].astype(float).tolist()
    dts = [d.date() for d in idx]
    rows, skipped = [], []
    for y in sorted(set(idx.dt.year)):
        if y == THIS_YEAR:
            continue
        target = pd.Timestamp(year=y, month=month, day=day)
        pos = [i for i in range(len(dts)) if dts[i].year == y]
        if not pos:
            continue
        i = min(pos, key=lambda k: abs((dts[k] - target.date()).days))
        if abs((dts[i] - target.date()).days) > tol:
            continue
        if i - x < 0 or i + x >= len(close):
            skipped.append((y, "short"))
            continue
        seg = dts[i - x:i + x + 1]
        if max((seg[k + 1] - seg[k]).days for k in range(len(seg) - 1)) > MAXGAP:
            skipped.append((y, "gap"))
            continue
        c0, c1, c2 = close[i - x], close[i], close[i + x]
        rows.append({"year": y, "anchor": df["date"][i],
                     "pre": round((c1 / c0 - 1) * 100, 2),
                     "post": round((c2 / c1 - 1) * 100, 2)})
    n = len(rows)
    if not n:
        return None
    return {"n": n,
            "avg_post": round(sum(r["post"] for r in rows) / n, 2),
            "avg_pre": round(sum(r["pre"] for r in rows) / n, 2),
            "win_rate": round(sum(1 for r in rows if r["post"] > 0) / n * 100, 1),
            "rows": rows, "skipped": skipped}

def fetch(url):
    with urllib.request.urlopen(url, timeout=180) as r:
        return json.loads(r.read().decode())

cases = [("600519", (10, 1), 3), ("600519", (12, 25), 3), ("002123", (12, 25), 3),
         ("300315", (12, 25), 5), ("603533", (1, 5), 4), ("002291", (6, 1), 2),
         ("300085", (12, 25), 3), ("002425", (12, 25), 3)]
allok = True
for code, md, x in cases:
    m = manual(code, md[0], md[1], x)
    api = fetch(f"http://127.0.0.1:8765/api/seasonal?codes={code}&x={x}&md={md[0]:02d}-{md[1]:02d}")["items"][0]
    mism = []
    amap = {r["year"]: r for r in api.get("rows", [])}
    for r in m["rows"]:
        a = amap.get(r["year"])
        if (not a) or a["anchor"] != r["anchor"] or abs(a["post"] - r["post"]) > 0.011 or abs(a["pre"] - r["pre"]) > 0.011:
            mism.append((r, a))
    gs = sorted(y for y, why in m["skipped"] if why == "gap")
    same = (m["n"] == api["n"] and abs(m["avg_post"] - api["avg_post"]) <= 0.011
            and abs(m["avg_pre"] - api["avg_pre"]) <= 0.011
            and abs(m["win_rate"] - api["win_rate"]) <= 0.051 and not mism
            and gs == sorted(api.get("gap_skip") or []))
    allok &= same
    print(f"{code} {md[0]:02d}-{md[1]:02d} x={x}: 手工 n={m['n']} 后={m['avg_post']}% wr={m['win_rate']}% 停牌排除={gs}"
          f" | 接口 n={api['n']} 后={api['avg_post']}% wr={api['win_rate']}% 签={api['sign']['label']} 排除={api.get('gap_skip')}"
          f" | {'✓' if same else '✗ 不一致'} 逐年不符={len(mism)}")
    for r, a in mism[:3]:
        print("    ", r, "<->", a)
print("\n全部一致 ✓" if allok else "\n存在不一致")
