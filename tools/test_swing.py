# -*- coding: utf-8 -*-
"""涨跌频率排行（批量选股 › 涨跌频率排行）的口径校验。

不重复实现一遍算法，而是**用 /api/kline 的原始收盘价独立数一遍**，
再和 /api/swing 的统计结果逐只对齐，确保界面上那个数字能被外部复算。

检查项：
1. /api/swing 返回 ok，且每只股票的 上涨次数 / 下跌次数 与独立计算完全相等
2. 频率 = 次数 / 交易日，四舍五入到 2 位
3. 结果按选定维度降序
4. 阈值放宽（1% → 3%）后次数只增不减
5. 异常阈值/空股票池会给出明确错误
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.request

BASE = "http://127.0.0.1:8765"
OK, FAIL = [], []


def ck(cond, msg):
    (OK if cond else FAIL).append(msg)
    print(("  [OK]   " if cond else "  [FAIL] ") + msg)


def post(path, body):
    req = urllib.request.Request(BASE + path, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read().decode())


def get(path):
    with urllib.request.urlopen(BASE + path, timeout=60) as r:
        return json.loads(r.read().decode())


def run_swing(**kw):
    body = {"source": "manual", "codes": "600036,600519,000001",
            "start": "2025-01-01", "end": "2026-12-19", "up_pct": 3, "down_pct": 3,
            "sort": "total"}
    body.update(kw)
    j = post("/api/swing", body)
    if j.get("error"):
        return j
    for _ in range(120):
        s = get("/api/swing/status?id=" + j["job_id"])
        if s.get("status") == "done":
            return s
        time.sleep(0.5)
    return {"error": "超时"}


def count_days(code, up, down, start="2025-01-01", end="2026-12-19"):
    k = get(f"/api/kline?code={code}&period=daily&adjust=qfq&start={start}&end={end}")
    closes = [c[1] for c in k["candle"]]          # [open, close, low, high]
    pct = [(closes[i] / closes[i - 1] - 1) * 100 for i in range(1, len(closes))]
    return (len(pct),
            sum(1 for p in pct if p >= up - 1e-9),
            sum(1 for p in pct if p <= -down + 1e-9))


print("\n=== 1. 与独立复算对齐（2025-01-01 ~ 2026-12-19，涨3% / 跌3%）===")
s = run_swing()
ck("results" in s, f"任务完成，返回 {len(s.get('results', []))} 只")
for r in s.get("results", []):
    days, up, dn = count_days(r["code"], 3, 3)
    ck(r["days"] == days and r["up"] == up and r["down"] == dn,
       f"{r['code']} {r['name']}：涨 {r['up']} 次 / 跌 {r['down']} 次（独立算 {up}/{dn}，交易日 {days}）")
    ck(abs(r["up_freq"] - round(r["up"] / r["days"] * 100, 2)) < 1e-9
       and abs(r["total_freq"] - round((r["up"] + r["down"]) / r["days"] * 100, 2)) < 1e-9,
       f"{r['code']}：频率换算一致（涨 {r['up_freq']}% / 合计 {r['total_freq']}%）")

print("\n=== 2. 排序与阈值单调性 ===")
tots = [r["total"] for r in s["results"]]
ck(tots == sorted(tots, reverse=True), f"按合计次数降序：{tots}")

wide = run_swing(up_pct=1, down_pct=1)
m = {r["code"]: r for r in wide["results"]}
for r in s["results"]:
    ck(m[r["code"]]["up"] >= r["up"] and m[r["code"]]["down"] >= r["down"],
       f"{r['code']}：阈值放宽到 1% 后次数不减（涨 {r['up']}→{m[r['code']]['up']}，"
       f"跌 {r['down']}→{m[r['code']]['down']}）")

by_up = run_swing(sort="up")
ups = [r["up"] for r in by_up["results"]]
ck(ups == sorted(ups, reverse=True), f"按上涨次数排序生效：{ups}")

print("\n=== 3. 异常输入 ===")
bad = run_swing(up_pct=0)
ck("error" in bad, f"up_pct=0 被拒：{bad.get('error')}")
empty = run_swing(codes="")
ck("error" in empty, f"空股票池被拒：{empty.get('error')}")

print(f"\n结果：{len(OK)} 项通过，{len(FAIL)} 项失败")
for f in FAIL:
    print("  失败：" + f)
sys.exit(1 if FAIL else 0)
