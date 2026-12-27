"""校验 dive.analyze 与自己写的朴素循环完全一致（口径对账用，不是单测框架）。"""
import os
import sys

import pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from ashare import dive as dv  # noqa: E402


def naive(df, x, y, start=None, end=None):
    d = list(df["date"])
    c = [float(v) for v in df["close"]]
    holds, drops, sigs = [], [], []
    for i in range(x, len(c) - y):
        ok = all(c[k] < c[k - 1] for k in range(i - x + 1, i + 1))
        if not ok:
            continue
        if start and d[i] < start:
            continue
        if end and d[i] > end:
            continue
        holds.append((c[i + y] / c[i] - 1) * 100)
        drops.append((c[i] / c[i - x] - 1) * 100)
        sigs.append(d[i])
    return holds, drops, sigs


import numpy as np  # noqa: E402

base = os.path.join(ROOT, "data", "kline")
for code in ("600519", "600501", "300525"):
    path = os.path.join(base, f"{code}_qfq.csv")
    if not os.path.exists(path):
        print(code, "没有本地缓存，跳过")
        continue
    df = dv.read_close(path)
    for x, y in ((3, 3), (2, 5), (4, 1)):
        r = dv.analyze(df, x, y)
        h, dd, sigs = naive(df, x, y)
        if not r.get("ok"):
            print(code, x, y, "analyze 返回失败：", r.get("msg"), "朴素样本", len(h))
            continue
        diff = []
        if r["n"] != len(h):
            diff.append(f"样本数 {r['n']} vs {len(h)}")
        if abs(r["median_hold"] - round(float(np.median(h)), 2)) > 0.011:
            diff.append(f"中位 {r['median_hold']} vs {round(float(np.median(h)), 2)}")
        if abs(r["avg_hold"] - round(float(np.mean(h)), 2)) > 0.011:
            diff.append(f"平均 {r['avg_hold']} vs {round(float(np.mean(h)), 2)}")
        if abs(r["win_rate"] - round(float((np.array(h) > 0).mean() * 100), 2)) > 0.011:
            diff.append("胜率不符")
        print(f"{code} x={x} y={y} n={r['n']} 中位={r['median_hold']} 均={r['avg_hold']} "
              f"胜率={r['win_rate']} 连跌均={r['avg_drop']}% " +
              ("一致 ✓" if not diff else "不一致：" + "；".join(diff)))

# 区间限制 + 缺口过滤的额外检查
df = dv.read_close(os.path.join(base, "600519_qfq.csv"))
if df is not None:
    r1 = dv.analyze(df, 3, 3, "2024-01-01", "2025-12-31")
    h, _, sigs = naive(df, 3, 3, "2024-01-01", "2025-12-31")
    print(f"\n区间 2024-2025：analyze n={r1['n']} 朴素 n={len(h)}",
          "一致 ✓" if r1["n"] == len(h) else "不一致 ✗")
    r2 = dv.analyze(df, 3, 3)
    print(f"全历史：n={r2['n']}，缺口剔除 {r2['gap_skip']} 条，"
          f"信号区间 {r2['sig_from']} ~ {r2['sig_to']}，最近一次 {r2['last_date']} 之后 {r2['last_hold']}%")
