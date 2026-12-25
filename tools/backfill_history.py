# -*- coding: utf-8 -*-
"""批量补历史：把 data/kline 里的缓存往前补到数据源能给的最早年份。

用法（在项目根目录）：
    .\.venv\Scripts\python.exe tools\backfill_history.py                 # 全部缓存
    .\.venv\Scripts\python.exe tools\backfill_history.py --codes 002123,600519
    .\.venv\Scripts\python.exe tools\backfill_history.py --limit 200     # 只跑前 200 只（试水）
    .\.venv\Scripts\python.exe tools\backfill_history.py --want-start 2005-01-01 --adjust qfq
    .\.venv\Scripts\python.exe tools\backfill_history.py --force         # 忽略"今天补过"的打点

说明：
- 一只票一次只往回要"缓存首根 + 8 年窗口"，所以脚本内部是多轮往前的（源自己限 8 年）。
- 前复权在很早年份会是负价（高分红股），这些行会被剔掉，历史起点就停在那儿；
  想同时看更早的价格可以切到 adjust=hfq 的缓存。
"""
from __future__ import annotations

import argparse
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ashare import datasource as ds  # noqa: E402


def cached_codes(adjust: str, kind: str) -> list[str]:
    suffix = f"_{adjust}.csv"
    prefix = "idx_" if kind == "index" else ""
    out = []
    for fn in os.listdir(ds.KLINE_DIR):
        if not fn.endswith(suffix):
            continue
        code = fn[: -len(suffix)]
        if prefix and not code.startswith(prefix):
            continue
        code = code[len(prefix):] if prefix else code
        if code.isdigit() and len(code) == 6:
            out.append(code)
    return sorted(set(out))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--codes", default="", help="逗号分隔的代码；不给就扫全部缓存")
    ap.add_argument("--limit", type=int, default=0, help="只处理前 N 只（0=不限）")
    ap.add_argument("--want-start", default="2015-01-01", help="目标最早日期")
    ap.add_argument("--adjust", default="qfq", choices=["qfq", "hfq", "none"])
    ap.add_argument("--kind", default="stock", choices=["stock", "index"])
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--sleep", type=float, default=0.4, help="每只之间歇多久（防限流）")
    args = ap.parse_args()

    codes = [c.strip() for c in args.codes.replace("，", ",").split(",") if c.strip()]
    if not codes:
        codes = cached_codes(args.adjust, args.kind)
    if args.limit:
        codes = codes[: args.limit]
    total = len(codes)
    print(f"[补历史] 目标 {total} 只，adjust={args.adjust}，want_start={args.want_start}", flush=True)

    ok = skip = fail = 0
    added_all = 0
    earliest = ""
    t0 = time.time()
    for i, c in enumerate(codes, 1):
        try:
            r = ds.backfill_head(c, want_start=args.want_start, adjust=args.adjust,
                                 kind=args.kind, force=args.force)
        except Exception as e:  # noqa: BLE001
            r = {"ok": False, "code": c, "note": f"{type(e).__name__}: {e}"}
        if r.get("ok") is False:
            fail += 1
            if fail <= 20:
                print(f"  ! {c} {r.get('note') or r.get('error')}", flush=True)
        else:
            add = int(r.get("added") or 0)
            added_all += add
            if add:
                ok += 1
                if i <= 60 or add >= 200:
                    print(f"  + {c} {r.get('before')} -> {r.get('after')} 新增 {add} 根", flush=True)
            else:
                skip += 1
            first = r.get("first_date") or ""
            if first and (not earliest or first < earliest):
                earliest = first
        if i % 200 == 0 or i == total:
            cost = time.time() - t0
            print(f"[进度] {i}/{total} 补到={ok} 无更早={skip} 失败={fail} "
                  f"新增K线={added_all} 最早={earliest} 用时={cost:.0f}s", flush=True)
        time.sleep(args.sleep)

    print(f"[完成] 补到 {ok} 只，无更早数据 {skip} 只，失败 {fail} 只；"
          f"共新增 {added_all} 根，最早日期 {earliest or '—'}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
