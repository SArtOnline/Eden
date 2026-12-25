# -*- coding: utf-8 -*-
"""复权口径体检 / 修复工具。

背景：东财 push2his、腾讯 fqkline、同花顺在 2026-12 前后同时失效（限流 / 501 反爬 / 403），
旧版补最新会退化到新浪（**只有不复权**）续写 *_qfq.csv，于是缓存里出现三种文件：

  pure_xxx   前段是 tx/em/ths 的原生前复权，尾部一段是新浪不复权
  all_sina   整个文件都是新浪不复权，却放在 *_qfq.csv 里
  ok         全程同一个复权源

用法（在项目根目录，venv 的 python）：

  python tools\fix_adjust.py --scan              # 体检，输出 data\adjust_report.csv 并打印汇总
  python tools\fix_adjust.py --heal              # 把 pure_xxx 文件尾部那段换算回前复权口径（不动历史）
  python tools\fix_adjust.py --rebuild-sina      # 把 all_sina 文件用「不复权 × 分红因子」重建（本地推导，会标注 rebuilt）
  python tools\fix_adjust.py --refetch --limit 50  # 用当前可用的真源重抓前复权（最准，最慢）

--heal / --rebuild-sina / --refetch 都可以加 --dry 先看会发生什么。
"""
from __future__ import annotations

import argparse
import csv
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pandas as pd  # noqa: E402

from ashare import datasource as ds  # noqa: E402


def _tail_meta(path: str) -> dict:
    """读文件头一行数据 + 尾部，判断这个 _qfq.csv 到底是什么口径。"""
    out = {"head_src": "", "tail_src": "", "bars": 0, "first": "", "last": ""}
    try:
        with open(path, encoding="utf-8") as f:
            hdr = f.readline().strip().split(",")
            first_line = f.readline().strip().split(",")
    except Exception:  # noqa: BLE001
        return out
    if "source" not in hdr:
        return out
    si = hdr.index("source")
    di = hdr.index("date")
    out["head_src"] = first_line[si] if len(first_line) > si else ""
    out["first"] = first_line[di] if len(first_line) > di else ""
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - 8000))
            chunk = f.read().decode("utf-8", "ignore")
        lines = [ln for ln in chunk.splitlines() if ln and ln[0].isdigit()]
        if lines:
            last = lines[-1].split(",")
            out["tail_src"] = last[si] if len(last) > si else ""
            out["last"] = last[di] if len(last) > di else ""
    except Exception:  # noqa: BLE001
        pass
    # 粗算行数：用平均行长推
    try:
        size = os.path.getsize(path)
        out["bars"] = max(0, int(size / 62))
    except Exception:  # noqa: BLE001
        pass
    return out


def scan(adjust: str = "qfq") -> list[dict]:
    root = ds.KLINE_DIR
    rows = []
    for fn in sorted(os.listdir(root)):
        if not fn.endswith("_%s.csv" % adjust):
            continue
        m = re.match(r"^(idx_)?(\d{6})_%s\.csv$" % adjust, fn)
        if not m:
            continue
        path = os.path.join(root, fn)
        meta = _tail_meta(path)
        hs, ts = meta["head_src"], meta["tail_src"]
        if hs == "sina" and ts == "sina":
            verdict = "all_sina"
        elif ts == "sina":
            verdict = "pure_tail_sina"
        elif hs == "sina":
            verdict = "head_sina"
        else:
            verdict = "ok"
        rows.append({"code": m.group(2), "kind": "index" if m.group(1) else "stock",
                     "file": fn, "verdict": verdict, "head_src": hs, "tail_src": ts,
                     "first": meta["first"], "last": meta["last"], "bars_approx": meta["bars"]})
    return rows


def summarize(rows: list[dict]) -> dict:
    s = {}
    for r in rows:
        s[r["verdict"]] = s.get(r["verdict"], 0) + 1
    return s


def do_heal(rows: list[dict], dry: bool) -> None:
    todo = [r for r in rows if r["verdict"] == "pure_tail_sina"]
    evs = ds.bonus_events_bulk([r["code"] for r in todo]) if todo else {}
    changed = 0
    for r in todo:
        try:
            res = ds.heal_qfq_tail(r["code"], kind=r["kind"], dry=dry, events=evs.get(r["code"], []))
        except Exception as e:  # noqa: BLE001
            print("  ERR", r["code"], str(e)[:80])
            continue
        if res.get("changed"):
            changed += 1
            print("  %s %s 段 %d 天，除权 %d 次，旧段整体 ×%s -> 最新 %s"
                  % (r["code"], res["seg_start"], res["changed"], res["events"],
                     res["old_seg_factor"], res["last_close"]))
    print("混合口径文件 %d 个，其中真正含除权、已换算 %d 个（其余口径本来就一致）" % (len(todo), changed))


def do_rebuild_sina(rows: list[dict], dry: bool, limit: int = 0) -> None:
    todo = [r for r in rows if r["verdict"] in ("all_sina", "head_sina") and r["kind"] == "stock"]
    if limit:
        todo = todo[:limit]
    evs = ds.bonus_events_bulk([r["code"] for r in todo]) if todo else {}
    ok = 0
    for i, r in enumerate(todo, 1):
        if dry:
            print("  [dry] %s" % r["code"])
            continue
        try:
            res = ds.rebuild_adjust_file(r["code"], "qfq", "stock", events=evs.get(r["code"], []))
        except Exception as e:  # noqa: BLE001
            print("  ERR", r["code"], str(e)[:80])
            continue
        if res.get("ok"):
            ok += 1
            if i % 50 == 0 or i == len(todo):
                print("  %d/%d 已重建，最近：%s %s~%s %d 根"
                      % (i, len(todo), r["code"], res["first"], res["last"], res["bars"]))
        else:
            print("  SKIP", r["code"], res.get("msg"))
    print("整段不复权 %d 个，重建完成 %d 个" % (len(todo), ok))


def _refetch_one(code: str, kind: str) -> tuple[bool, str]:
    """整段重抓真前复权：全抓到内存、校验通过才原子覆盖，抓不到就一根都不动。"""
    from datetime import datetime

    beg = "19900101"
    end = datetime.now().strftime("%Y%m%d")
    df = ds._fetch_kline_raw(code, beg, end, "qfq", kind)   # 源全挂时这里直接抛 RuntimeError
    if df is None or df.empty:
        return False, "源没有返回数据"
    df, _dropped = ds._sane_prices(df)
    if len(df) < 200:
        return False, "只拿到 %d 根，不敢覆盖" % len(df)
    df["date"] = df["date"].astype(str).str[:10]
    ds._atomic_write_csv(df, ds._cache_path(code, "qfq", kind))
    return True, "%d 根 %s~%s" % (len(df), df["date"].iloc[0], df["date"].iloc[-1])


def do_refetch(rows: list[dict], dry: bool, limit: int = 0) -> None:
    todo = [r for r in rows if r["verdict"] in ("all_sina", "pure_tail_sina", "head_sina")
            and r["kind"] == "stock"]
    if limit:
        todo = todo[:limit]
    ok = fail = 0
    streak = 0
    for i, r in enumerate(todo, 1):
        if dry:
            print("  [dry] %s" % r["code"])
            continue
        try:
            good, msg = _refetch_one(r["code"], "stock")
        except Exception as e:  # noqa: BLE001
            good, msg = False, str(e)[:90]
        if good:
            ok += 1
            streak = 0
        else:
            fail += 1
            streak += 1
        if i % 25 == 0 or i == len(todo):
            print("  %d/%d 重抓：成功 %d 失败 %d" % (i, len(todo), ok, fail))
        if streak >= 12:
            print("  连续 %d 只失败（最近：%s），先停：源大概又限流了，过会儿再跑一次会接着补" % (streak, msg))
            break
    print("重抓结束：成功 %d，失败 %d（失败的多半是源还在限流，重跑即可）" % (ok, fail))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--scan", action="store_true")
    ap.add_argument("--heal", action="store_true")
    ap.add_argument("--rebuild-sina", action="store_true")
    ap.add_argument("--refetch", action="store_true")
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--limit", type=int, default=0)
    a = ap.parse_args()

    rows = scan()
    if a.scan or not (a.heal or a.rebuild_sina or a.refetch):
        out = os.path.join(ds.BASE, "data", "adjust_report.csv")
        with open(out, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
            w.writeheader()
            w.writerows(rows)
        print("扫描 %d 个 qfq 文件" % len(rows))
        for k, v in sorted(summarize(rows).items(), key=lambda x: -x[1]):
            print("  %-16s %d" % (k, v))
        print("明细已写入 %s" % out)
        return

    if a.heal:
        do_heal(rows, a.dry)
    if a.rebuild_sina:
        do_rebuild_sina(rows, a.dry, a.limit)
    if a.refetch:
        do_refetch(rows, a.dry, a.limit)


if __name__ == "__main__":
    main()
