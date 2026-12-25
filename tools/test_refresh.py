# -*- coding: utf-8 -*-
"""一键补最新 / 实时报价 的自检。

覆盖：
1. 新浪实时报价可用，价格与昨收能推出涨跌幅
2. refresh_tail 把缓存补到最新交易日，且不丢历史行
3. 幂等：连续补两次，第二次新增=0、覆盖=0
4. 盘中覆盖：把缓存最后一根收盘价改成 1.0（模拟早盘写坏/半根K线），补最新后必须被真实价覆盖
5. 非法代码抛错
"""
from __future__ import annotations

import os
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pandas as pd

from ashare import datasource as ds

OK, FAIL = [], []


def ck(cond, msg):
    (OK if cond else FAIL).append(msg)
    print(("  [OK]   " if cond else "  [FAIL] ") + msg)


CODE = "600036"
path = ds._cache_path(CODE, "qfq", "stock")
bak = path + ".selftest.bak"

print("\n=== 1. 新浪实时报价 ===")
rt = ds.realtime_quotes([CODE, "000001"])
ck(CODE in rt, f"取到 {CODE} 实时快照")
if CODE in rt:
    q = rt[CODE]
    ck(q["price"] > 0 and q["prev_close"] > 0, f"现价 {q['price']} / 昨收 {q['prev_close']}")
    ck(abs(q["pct"] - (q["price"] / q["prev_close"] - 1) * 100) < 0.02, f"涨跌幅自洽 {q['pct']}%")
    ck(len(q["date"]) == 10 and q["date"][:2] == "20", f"行情日期 {q['date']} {q['time']}")

print("\n=== 2. 补最新：补到最新交易日且不丢行 ===")
before = pd.read_csv(path, dtype={"date": str}) if os.path.exists(path) else pd.DataFrame()
shutil.copyfile(path, bak) if os.path.exists(path) else None
try:
    info = ds.refresh_tail(CODE, adjust="qfq")
    ck(info.get("ok") is True, f"返回 ok，最新一根 {info.get('last_date')} 收盘 {info.get('last_close')}")
    ck(info["last_date"] >= (before["date"].iloc[-1] if len(before) else ""), "最新日期不早于原缓存")
    ck(len(before) == 0 or info["bars"] >= len(before), f"行数没有减少（{len(before)} → {info['bars']}）")
    ck(info["source"] in ("em", "tx", "ths", "sina", "cache"), f"来源标记 {info['source']}")

    print("\n=== 3. 幂等：再补一次不应产生变化 ===")
    again = ds.refresh_tail(CODE, adjust="qfq")
    ck(again["added"] == 0 and again["updated"] == 0,
       f"第二次 added={again['added']} updated={again['updated']}")

    print("\n=== 4. 盘中覆盖：最后一根被写坏后必须被纠正 ===")
    df = pd.read_csv(path, dtype={"date": str})
    good_close = float(df["close"].iloc[-1])
    df.loc[df.index[-1], "close"] = 1.0
    df.to_csv(path, index=False)
    fixed = ds.refresh_tail(CODE, adjust="qfq")
    after = pd.read_csv(path, dtype={"date": str})
    ck(fixed["updated"] >= 1, f"覆盖了 {fixed['updated']} 根")
    ck(abs(float(after["close"].iloc[-1]) - good_close) < 1e-6,
       f"收盘价已还原 {after['close'].iloc[-1]}（原 {good_close}）")
    ck(float(after["close"].min()) > 0, f"文件无非正价格（最低 {after['close'].min():.2f}）")

    print("\n=== 5. 非法代码 ===")
    try:
        ds.refresh_tail("abc")
        ck(False, "非法代码应抛错")
    except ValueError:
        ck(True, "非法代码抛 ValueError")
finally:
    if os.path.exists(bak):
        shutil.copyfile(bak, path)
        os.remove(bak)

print(f"\n结果：{len(OK)} 项通过，{len(FAIL)} 项失败")
for f in FAIL:
    print("  失败：" + f)
sys.exit(1 if FAIL else 0)
