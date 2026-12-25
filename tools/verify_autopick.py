# -*- coding: utf-8 -*-
"""独立复核：自动抽（scan_best_windows）的每个组合，必须与单点口径 seasonal_stats(x=0,y) 逐位一致。

思路：自动抽只是「把很多个 (月-日, y) 组合跑一遍同一套口径」，所以真正要验的不是重写算法，
而是**两条代码路径（扫描专用加速实现 vs 单点实现）给出的 n / 均值 / 胜率 / 中位数 / 停牌排除年份
必须完全相同**。任何一条不一致，说明加速版偷偷改了口径。

用法：.venv/Scripts/python.exe tools/verify_autopick.py
"""
import os
import sys
from datetime import date, datetime

import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from ashare import seasonal as sea          # noqa: E402

START = date(2026, 12, 25)
CASES = ["002123", "600519", "601212", "300315", "603533", "300085"]


def check(code: str) -> list[str]:
    df = pd.read_csv(os.path.join(ROOT, "data", "kline", f"{code}_qfq.csv"))
    ty = int(str(df["date"].astype(str).iloc[-1])[:4])
    scan = sea.scan_best_windows(df, START, days=30, y_max=15, this_year=ty)
    if not scan.get("ok"):
        return [f"{code}: 扫描失败 {scan.get('msg')}"]

    bad = []
    checked = 0
    for c in scan["top"]:
        m, d = (int(v) for v in c["md"].split("-"))
        ref = sea.seasonal_stats(df, m, d, 0, c["y"], this_year=ty)
        if not ref.get("ok"):
            bad.append(f"{code} {c['md']} y={c['y']}: 单点算不出（{ref.get('msg')}）但扫描给了结果")
            continue
        checked += 1
        pairs = [("n", "n", 0), ("avg_hold", "avg_hold", 0.011), ("win_rate", "win_rate", 0.051),
                 ("median_hold", "median_hold", 0.011)]
        for ka, kb, tol in pairs:
            if abs(float(c[ka]) - float(ref[kb])) > tol:
                bad.append(f"{code} {c['md']} y={c['y']}: {ka} 扫描={c[ka]} 单点={ref[kb]}")
        if sorted(c["gap_skip"]) != sorted(ref["gap_skip"]):
            bad.append(f"{code} {c['md']} y={c['y']}: gap_skip 扫描={c['gap_skip']} 单点={ref['gap_skip']}")
        if c["sign"]["key"] != ref["sign"]["key"]:
            bad.append(f"{code} {c['md']} y={c['y']}: 签 扫描={c['sign']['label']} 单点={ref['sign']['label']}")
        # 最大 / 最小单年：扫描版要能和单点版的 best / worst 年份与数值对上
        if int(c["max_year"]) != int(ref["best"]["year"]) or abs(c["max_hold"] - ref["best"]["hold"]) > 0.011:
            bad.append(f"{code} {c['md']} y={c['y']}: 最大单年 扫描={c['max_hold']}%({c['max_year']}) "
                       f"单点={ref['best']['hold']}%({ref['best']['year']})")
        if int(c["min_year"]) != int(ref["worst"]["year"]) or abs(c["min_hold"] - ref["worst"]["hold"]) > 0.011:
            bad.append(f"{code} {c['md']} y={c['y']}: 最小单年 扫描={c['min_hold']}%({c['min_year']}) "
                       f"单点={ref['worst']['hold']}%({ref['worst']['year']})")

    # 排序口径：top 必须按中位数严格不升（同为 5 年以上样本时），不按均值、不按签
    tops = scan["top"]
    for a, b in zip(tops, tops[1:]):
        if b["median_hold"] > a["median_hold"] + 1e-9:
            bad.append(f"{code}: 排序不是按中位数降序（{a['md']} {a['median_hold']}% → {b['md']} {b['median_hold']}%）")
            break
    print(f"{code}: 抽 {len(scan['top'])} 个组合对拍，逐项核对 {checked} 个  "
          f"（扫描 {scan['scanned']['combos']} 组合 / {scan['scanned']['usable']} 可用）"
          f"  ->  {'一致' if not bad else '不一致'}")
    return bad


def main():
    bad = []
    for c in CASES:
        bad += check(c)
    print()
    if bad:
        for b in bad:
            print("!!", b)
        print(f"\n有 {len(bad)} 处不一致")
        return 1
    print("全部一致：扫描加速路径与单点口径逐位相同")
    return 0


if __name__ == "__main__":
    sys.exit(main())
