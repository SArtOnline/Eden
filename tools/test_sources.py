# -*- coding: utf-8 -*-
"""数据源降级链自检：个股走 EM->TX->THS->SINA，指数走 EM->TX->SINA。"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ashare import datasource as ds  # noqa: E402

CASES = [
    ("600036", "stock", "2022-01-01", "qfq"),
    ("000651", "stock", "2023-01-01", "qfq"),
    ("300750", "stock", "2024-01-01", "qfq"),
    ("000300", "index", "2023-01-01", "none"),
    ("399001", "index", "2024-01-01", "none"),
]

ok = 0
for code, kind, start, adj in CASES:
    t0 = time.time()
    try:
        df = ds.get_kline(code, start, None, adjust=adj, kind=kind, refresh=True)
        src = df["source"].iloc[0] if "source" in df.columns else "?"
        print("%-8s %-6s %-11s bars=%4d %s->%s close=%.3f src=%-5s %.2fs"
              % (code, kind, start, len(df), df["date"].iloc[0], df["date"].iloc[-1],
                 float(df["close"].iloc[-1]), src, time.time() - t0))
        # 完整性检查
        assert len(df) > 200, "bar 太少"
        assert df["close"].min() > 0, "存在非正价格"
        assert df["date"].is_monotonic_increasing, "日期未排序"
        ok += 1
    except Exception as e:  # noqa: BLE001
        print("%-8s %-6s FAIL %s: %s" % (code, kind, type(e).__name__, str(e)[:160]))

print("\n通过 %d/%d" % (ok, len(CASES)))
print("熔断状态:", ds.sources_status())
