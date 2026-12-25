# -*- coding: utf-8 -*-
"""数据质量体检：正价格、无重复日、无异常跳空（>25% 视为数据断裂）。"""
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pandas as pd  # noqa: E402

from ashare import datasource as ds  # noqa: E402

CODES = ["600519", "601288", "000001", "600036", "300750", "601398", "000858", "002594"]
bad_total = 0
for code in CODES:
    try:
        df = ds.get_kline(code, "2022-01-01", None, adjust="qfq", refresh=True)
    except Exception as e:  # noqa: BLE001
        print("%-7s FAIL %s" % (code, str(e)[:90]))
        bad_total += 1
        continue
    r = df["close"].pct_change().dropna()
    src = df["source"].iloc[0]
    jmp = r[abs(r) > 0.25]
    ok = df["close"].min() > 0 and df["date"].is_unique and len(jmp) == 0
    print("%-7s bars=%4d %s->%s 价 %.2f~%.2f src=%-5s 最大单日=%+.1f%% 跳空=%d %s"
          % (code, len(df), df["date"].iloc[0], df["date"].iloc[-1],
             df["close"].min(), df["close"].max(), src,
             r.abs().max() * 100 if len(r) else 0, len(jmp), "OK" if ok else "!!"))
    if not ok:
        bad_total += 1
        if len(jmp):
            print("   ", jmp.head(3).to_string())

print("\n异常标的数:", bad_total)
