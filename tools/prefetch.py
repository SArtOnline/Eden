# -*- coding: utf-8 -*-
"""低频率预热：把常用股票的日线先落到本地缓存，之后打开页面/批量扫描全部走本地文件。

用法（在项目根目录执行）：
    .venv\\Scripts\\python.exe tools\\prefetch.py            # 默认前 120 只（按市值），4 年
    .venv\\Scripts\\python.exe tools\\prefetch.py --n 300 --years 5
    .venv\\Scripts\\python.exe tools\\prefetch.py --codes 600519,000858,601318

为什么要这个脚本：批量扫描会在短时间内对同一接口发起几十次请求，容易触发数据源的
IP 级限流（东财会直接断开连接、腾讯返回 501）。这里用 1.5 秒/只的节奏慢慢先灌一遍，
白天在看盘界面点来点去就几乎不再发网络请求。
"""
from __future__ import annotations

import argparse
import os
import sys
import time
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ashare import datasource as ds  # noqa: E402

SRC_LABEL = {"em": "东财", "tx": "腾讯", "ths": "同花顺", "sina": "新浪(不复权)"}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=120, help="按市值取前 N 只")
    ap.add_argument("--years", type=int, default=4, help="回看年数")
    ap.add_argument("--codes", type=str, default="", help="指定代码，逗号分隔")
    ap.add_argument("--gap", type=float, default=1.5, help="每只之间的间隔秒数")
    ap.add_argument("--board", type=str, default="all", choices=["all", "main", "gem", "star"])
    args = ap.parse_args()

    start = (datetime.now() - timedelta(days=365 * args.years)).strftime("%Y-%m-%d")
    if args.codes:
        targets = [{"code": c.strip(), "name": ""} for c in args.codes.replace("，", ",").split(",") if c.strip()]
    else:
        targets = [{"code": r["code"], "name": r["name"]} for r in ds.market_pool(n=args.n, board=args.board)]

    print(f"预热 {len(targets)} 只，区间 {start} ~ 今天，间隔 {args.gap}s")
    ok = skip = fail = 0
    t_all = time.time()
    for i, it in enumerate(targets, 1):
        code = it["code"]
        path = ds._cache_path(code, "qfq", "stock")
        if os.path.exists(path) and time.time() - os.path.getmtime(path) < 6 * 3600:
            skip += 1
            print(f"[{i:>3}/{len(targets)}] {code} {it['name'][:6]:<7} 已在缓存，跳过")
            continue
        t0 = time.time()
        try:
            df = ds.get_kline(code, start, None, adjust="qfq")
            src = SRC_LABEL.get(str(df["source"].iloc[0]), "缓存") if len(df) else "-"
            print(f"[{i:>3}/{len(targets)}] {code} {it['name'][:6]:<7} {len(df):>5} 根  {src:<9} {time.time()-t0:.1f}s")
            ok += 1
        except Exception as e:  # noqa: BLE001
            print(f"[{i:>3}/{len(targets)}] {code} {it['name'][:6]:<7} 失败 {str(e)[:90]}")
            fail += 1
        time.sleep(args.gap)

    print(f"\n完成：成功 {ok}，跳过 {skip}，失败 {fail}，总耗时 {time.time()-t_all:.0f}s")
    print("缓存目录：data/kline/")
    return 0 if fail == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
