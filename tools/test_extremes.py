# -*- coding: utf-8 -*-
"""峰谷极值频率排行（批量选股 › 峰谷极值频率排行）的口径校验。

分两部分：
A. 合成数据（不联网、不依赖服务）：验证 ZigZag 检测本身的语义
B. HTTP 端到端：用 /api/kline 的收盘价独立复算，与 /api/extremes 逐只对齐

检查项：
1. 已知形态（10→20→11→21）能找出 1 峰 1 谷，价格与日期正确
2. 单调上涨/单调下跌：0 峰 0 谷（区间起点不算一次反转）
3. 振幅不足 p% 的震荡：0 峰 0 谷
4. 无未来函数：确认日一定晚于极值日，且极值价格 = 该段内真实极值
5. 阈值加大后极值次数只减不增
6. /api/kline?extreme=p 的标记与 analyze 一致
7. /api/extremes 的峰/谷次数与本地独立复算完全相等
8. 排序生效、异常参数被拒
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

BASE = "http://127.0.0.1:8765"
OK, FAIL = [], []


def ck(cond, msg):
    (OK if cond else FAIL).append(msg)
    print(("  [OK]   " if cond else "  [FAIL] ") + msg)


def post(path, body):
    req = urllib.request.Request(BASE + path, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=90) as r:
        return json.loads(r.read().decode())


def get(path):
    with urllib.request.urlopen(BASE + path, timeout=90) as r:
        return json.loads(r.read().decode())


def frames(closes, start="2025-01-01"):
    import pandas as pd
    dates = pd.bdate_range(start, periods=len(closes)).strftime("%Y-%m-%d").tolist()
    return pd.DataFrame({"date": dates, "close": [float(c) for c in closes]})


# --------------------------------------------------------------- A. 合成数据
from ashare import extremes as ex  # noqa: E402

print("\n=== 1. 合成形态：10 → 20 → 11 → 21（p=5%）===")
# 每段都走 5 个交易日，反转幅度远超阈值
seg = [[]]
for a, b in ((10, 20), (20, 11), (11, 21)):
    for k in range(1, 6):
        seg[-1].append(a + (b - a) * k / 5)
closes = [10] + [x for s in seg for x in s]
r = ex.analyze(frames(closes), 5)
ck(r["peaks"] == 1 and r["troughs"] == 1,
   f"1 峰 1 谷（实际峰 {r['peaks']} / 谷 {r['troughs']}）")
pk = [x for x in r["series"] if x["kind"] == "peak" and not x.get("open")]
tr = [x for x in r["series"] if x["kind"] == "trough" and not x.get("open")]
ck(pk and abs(pk[0]["price"] - 20) < 1e-9, f"峰价 = {pk[0]['price'] if pk else None}（应为 20）")
ck(tr and abs(tr[0]["price"] - 11) < 1e-9, f"谷价 = {tr[0]['price'] if tr else None}（应为 11）")
ck(pk and abs(pk[0]["amp"] - 100.0) < 1e-9, f"峰振幅 = {pk[0]['amp'] if pk else None}%（应 100%，相对前谷 10）")
ck(tr and abs(tr[0]["amp"] - 45.0) < 1e-9, f"谷振幅 = {tr[0]['amp'] if tr else None}%（应 45%，相对前峰 20）")

print("\n=== 2. 单调行情：不该有极值 ===")
up = ex.analyze(frames([10 + i * 0.1 for i in range(60)]), 5)
ck(up["peaks"] == 0 and up["troughs"] == 0,
   f"单调上涨 0 峰 0 谷（实际 {up['peaks']}/{up['troughs']}），起点={up['open_extreme']['date']}")
dn = ex.analyze(frames([30 - i * 0.1 for i in range(60)]), 5)
ck(dn["peaks"] == 0 and dn["troughs"] == 0,
   f"单调下跌 0 峰 0 谷（实际 {dn['peaks']}/{dn['troughs']}）")

print("\n=== 3. 小幅震荡（±2%）在 p=5% 下不算一段 ===")
wig = [10 + 0.2 * (1 if i % 2 else -1) for i in range(80)]
w = ex.analyze(frames(wig), 5)
ck(w["peaks"] == 0 and w["troughs"] == 0,
   f"振幅不足 → 0 峰 0 谷（实际 {w['peaks']}/{w['troughs']}）")

print("\n=== 4. 无未来函数：确认日 ≥ 极值日，极值确实是段内真实极值 ===")
df = frames(closes)
full = ex.analyze(df, 5)
cs = df["close"].tolist()
bad_lag = [x for x in full["series"] if x["confirm_idx"] < x["idx"]]
ck(not bad_lag, f"所有极值的确认日都不早于极值日（异常 {len(bad_lag)} 个）")
# 逐个用收盘价验证：峰价 = 上一极值到确认日之间的最高收盘价
seq = [x for x in full["series"]]
prev_idx = 0
real_ok = True
for x in seq:
    segv = cs[prev_idx:x["confirm_idx"] + 1]
    want = max(segv) if x["kind"] == "peak" else min(segv)
    if abs(want - x["price"]) > 1e-6:
        real_ok = False
        print(f"     {x['date']} {x['kind']} 价格 {x['price']} ≠ 段内真实极值 {want}")
    prev_idx = x["idx"]
ck(real_ok, "每个峰/谷都落在对应区间内真实最高/最低收盘价上")

print("\n=== 5. 阈值单调性（合成数据 p=2/5/10）===")
mid = [10 + 3 * __import__("math").sin(i / 4.0) for i in range(400)]
counts = [(p, ex.analyze(frames(mid), p)["total"]) for p in (2, 5, 10)]
ck(counts[0][1] >= counts[1][1] >= counts[2][1], f"p 变大次数不增：{counts}")

# --------------------------------------------------------------- B. HTTP
print("\n=== 6. /api/kline?extreme=p 与本地 analyze 一致 ===")
k = get("/api/kline?code=600036&adjust=qfq&start=2024-12-20&end=2026-12-19&extreme=5")
import pandas as pd  # noqa: E402
from ashare import datasource as ds  # noqa: E402

d2 = ds.get_kline("600036", "2024-12-20", "2026-12-19", adjust="qfq")
loc = ex.analyze(d2, 5)
ck(k.get("extremes") is not None and k["extremes"]["pct"] == 5, "接口返回 extremes 块")
ck(len(k["extremes"]["peaks"]) == loc["peaks"],
   f"峰数一致：接口 {len(k['extremes']['peaks'])} / 本地 {loc['peaks']}")
ck(len(k["extremes"]["troughs"]) == loc["troughs"],
   f"谷数一致：接口 {len(k['extremes']['troughs'])} / 本地 {loc['troughs']}")
dates = k["dates"]
ck(all(dates[p["i"]] == p["date"] and p["i"] is not None for p in k["extremes"]["peaks"]),
   "标记索引 i 与 dates 对得上")
k2 = get("/api/kline?code=600036&adjust=qfq&start=2024-12-20&end=2026-12-19")
ck(k2.get("extremes") is None, "不传 extreme 时不返回 extremes（不额外算）")


def run_ext(**kw):
    body = {"source": "manual", "codes": "600036,600519,000001",
            "start": "2024-12-20", "end": "2026-12-19", "swing_pct": 5, "sort": "total"}
    body.update(kw)
    j = post("/api/extremes", body)
    if j.get("error"):
        return j
    for _ in range(160):
        s = get("/api/extremes/status?id=" + j["job_id"])
        if s.get("status") == "done":
            return s
        time.sleep(0.5)
    return {"error": "超时"}


print("\n=== 7. /api/extremes 与本地复算逐只对齐（p=5%）===")
s = run_ext()
ck("results" in s, f"任务完成，返回 {len(s.get('results', []))} 只")
for r in s.get("results", []):
    d = ds.get_kline(r["code"], "2024-12-20", "2026-12-19", adjust="qfq")
    a = ex.analyze(d, 5)
    ck((r["peaks"], r["troughs"], r["total"]) == (a["peaks"], a["troughs"], a["total"]),
       f"{r['code']} {r['name']}：峰 {r['peaks']} 谷 {r['troughs']} 合计 {r['total']}"
       f"（本地 {a['peaks']}/{a['troughs']}/{a['total']}）")
    ck(abs(r["per_year"] - a["per_year"]) < 1e-9 and r["days"] == a["days"],
       f"{r['code']}：次/年 {r['per_year']}、交易日 {r['days']} 一致")

print("\n=== 8. 排序与阈值单调 ===")
tots = [r["total"] for r in s["results"]]
ck(tots == sorted(tots, reverse=True), f"按合计降序：{tots}")
byp = run_ext(sort="peaks")
pks = [r["peaks"] for r in byp["results"]]
ck(pks == sorted(pks, reverse=True), f"按峰次数排序生效：{pks}")
loose = run_ext(swing_pct=2)
m = {r["code"]: r for r in loose["results"]}
ck(all(m[r["code"]]["total"] >= r["total"] for r in s["results"]),
   "阈值放宽到 2% 后极值数不减：" + "，".join(
       f"{r['code']} {r['total']}→{m[r['code']]['total']}" for r in s["results"] if r["code"] in m))

print("\n=== 9. 异常输入 ===")
bad = run_ext(swing_pct=0)
ck("error" in bad, f"swing_pct=0 被拒：{bad.get('error')}")
huge = run_ext(swing_pct=80)
ck("error" in huge, f"swing_pct=80 被拒：{huge.get('error')}")
empty = run_ext(codes="")
ck("error" in empty, f"空股票池被拒：{empty.get('error')}")

print(f"\n结果：{len(OK)} 项通过，{len(FAIL)} 项失败")
for f in FAIL:
    print("  失败：" + f)
sys.exit(1 if FAIL else 0)
